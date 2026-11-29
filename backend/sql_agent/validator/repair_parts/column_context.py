"""Query-source context used to detect and restore missing columns."""
from __future__ import annotations

from sqlglot import exp

from ...tools.database import TABLE_NAME, read_data
from .helpers import _column_facts, _day_level

_STAR = (exp.Star,)

class _Ctx:
    """What the repair needs to know about one query: its steps (WITH steps and derived tables) and the data's columns."""

    def __init__(self, tree: exp.Expression):
        self.tree = tree
        self.raw = {str(name) for name in read_data().columns}
        self.steps: dict[str, exp.Select] = {}
        self.keys: dict[int, str] = {}
        for cte in tree.find_all(exp.CTE):
            if isinstance(cte.this, exp.Select):
                self.steps[cte.alias_or_name] = cte.this
        for n, sub in enumerate(tree.find_all(exp.Subquery)):
            if isinstance(sub.this, exp.Select) and isinstance(sub.parent, (exp.From, exp.Join)):
                key = f"@derived{n}"
                self.steps[key] = sub.this
                self.keys[id(sub)] = key

    def sources(self, select: exp.Select) -> list[dict]:
        """The FROM/JOIN sources of a SELECT that are the data table or a step: alias, kind ("raw"/"step") and step key."""
        from_ = select.args.get("from") or select.args.get("from_")
        nodes = ([from_.this] if from_ is not None else []) + [join.this for join in select.args.get("joins") or []]
        found = []
        for node in nodes:
            if isinstance(node, exp.Table) and node.name in self.steps and not node.args.get("db"):
                found.append({"alias": node.alias_or_name, "kind": "step", "key": node.name, "bare": False})
            elif isinstance(node, exp.Table) and node.name == TABLE_NAME:
                found.append({"alias": node.alias_or_name, "kind": "raw", "key": TABLE_NAME, "bare": False})
            elif isinstance(node, exp.Subquery) and id(node) in self.keys:
                found.append({"alias": node.alias or self.keys[id(node)], "kind": "step", "key": self.keys[id(node)],
                              "bare": not node.alias})
        return found

    def outputs(self, body: exp.Select, depth: int = 0) -> set[str] | None:
        """Names a step outputs (a `*` is expanded through its source); None when that cannot be known."""
        names: set[str] = set()
        for item in body.expressions:
            if isinstance(item, exp.Star) or (isinstance(item, exp.Column) and isinstance(item.this, exp.Star)):
                if depth > 5:
                    return None
                for src in self.sources(body):
                    inner = self.raw if src["kind"] == "raw" else self.outputs(self.steps[src["key"]], depth + 1)
                    if inner is None:
                        return None
                    names |= set(inner)
            else:
                names.add(item.alias_or_name)
        return names

    def provides(self, src: dict, column: str) -> bool | None:
        if src["kind"] == "raw":
            return column in self.raw
        known = self.outputs(self.steps[src["key"]])
        return None if known is None else column in known

def _own_columns(select: exp.Select, column: str) -> list[exp.Column]:
    return [c for c in select.find_all(exp.Column) if c.name == column and c.find_ancestor(exp.Select) is select]

def _join_equates(select: exp.Select, column: str) -> bool:
    """True when a JOIN condition of this SELECT says the column is equal on both sides (so which alias is read is moot)."""
    for join in select.args.get("joins") or []:
        on = join.args.get("on")
        if on is None:
            continue
        for eq in on.find_all(exp.EQ):
            left, right = eq.left, eq.right
            if isinstance(left, exp.Column) and isinstance(right, exp.Column) and left.name == column == right.name:
                return True
    return False

def _binary_day_flag(column: str) -> bool:
    levels, kinds = _column_facts()
    return bool(levels) and kinds.get(column) == "binary" and _day_level(column, levels)
