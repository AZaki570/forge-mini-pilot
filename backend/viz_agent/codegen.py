"""Deterministic Python (Plotly) source for a validated chart.

The script is generated from the final, validated ``Presentation`` rather than written
by the model, so it always draws exactly the chart the app shows, can't be malformed by
a small model, and has no way to smuggle in code: every column name, label and cell
value goes through ``repr()`` and the finished script is parsed before it is returned.

Each chart gets two scripts, Plotly and seaborn. They load the user's cohort CSV with
pandas and re-run the verified SQL with DuckDB, so the user can reproduce and tweak the
result. When the SQL or file name is unknown they fall back to the embedded result rows.

The scripts are shown and copied by the user. The "Run" button executes only a *run variant*
generated here (``run_output`` set): same plotting code, but it uses embedded result rows
and writes a PNG instead of opening a window. See ``runner.py`` for how it is isolated.
"""
from __future__ import annotations

import ast
import math
from typing import Any

from sql_agent.state import Presentation, QueryData

SENTINELS = (999, -999, 9999, -9999, 99999)  # keep in step with forge.prep.SENTINELS

COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#6250d6", "#9b9a94", "#4e2a84"]
INK, MUTED, GRID = "#1c1a22", "#6b6875", "#eeebf3"

LIBRARIES = ("plotly", "seaborn")

SUPPORTED = frozenset(
    {
        "bar", "horizontal_bar", "stacked_bar", "line", "area", "pie",
        "scatter", "heatmap", "sankey", "histogram", "kaplan_meier", "forest",
    }
)


def _clean(value: Any) -> Any:
    """Reduce a cell to a plain Python literal."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _frame_literal(data: QueryData) -> str:
    keys = [c.key for c in data.columns]
    rows = [{k: _clean(r.get(k)) for k in keys} for r in data.rows]
    text = "[\n" + "".join(f"    {row!r},\n" for row in rows) + "]"
    ast.literal_eval(text)  # raises unless it is pure literals
    return text


def _pretty(column: str | None) -> str:
    if not column:
        return ""
    text = column.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _body(p: Presentation) -> list[str] | None:
    """Chart-specific lines. They use `df` plus the variables defined in `_script`."""
    t = p.type
    series = p.color_series
    L: list[str] = []

    if t == "histogram":
        if series:
            return None
        # bins keep the order the query returned them in; the app also marks Q1, median and Q3
        L += [
            "fig.add_bar(x=df[X].astype(str), y=df[Y], name=Y, marker_color=COLORS[0],",
            '            marker_line=dict(color="#ffffff", width=1))',
            "fig.update_layout(bargap=0)",
            'fig.update_xaxes(type="category")',
        ]
    elif t in {"bar", "horizontal_bar", "stacked_bar"}:
        horiz = t == "horizontal_bar"
        xa, ya = ("Y", "X") if horiz else ("X", "Y")
        orient = ', orientation="h"' if horiz else ""
        L += [
            "for i, (name, part) in enumerate(groups):",
            f"    fig.add_bar(x=part[{xa}], y=part[{ya}], name=str(name) or Y{orient},",
            "                marker_color=COLORS[i % len(COLORS)])",
            f'fig.update_layout(barmode={"stack" if t == "stacked_bar" else "group"!r}, bargap=0.35)',
        ]
        # Categories stay categories (years, "2024-01"), as in the app.
        L.append('fig.update_yaxes(type="category", autorange="reversed")' if horiz else 'fig.update_xaxes(type="category")')
    elif t in {"line", "area"}:
        fill = ', fill="tozeroy"' if t == "area" else ""
        mode = "lines" if t == "area" else "lines+markers"
        L += [
            "for i, (name, part) in enumerate(groups):",
            "    color = COLORS[i % len(COLORS)]",
            f"    fig.add_scatter(x=part[X], y=part[Y], name=str(name) or Y, mode={mode!r}{fill},",
            '                    line=dict(color=color, width=3, shape="spline", smoothing=0.6),',
            "                    marker=dict(color=color, size=8))",
            'fig.update_xaxes(type="category")',
        ]
    elif t == "scatter":
        L += [
            "for i, (name, part) in enumerate(groups):",
            '    fig.add_scatter(x=part[X], y=part[Y], name=str(name) or Y, mode="markers",',
            "                    marker=dict(color=COLORS[i % len(COLORS)], size=8))",
        ]
    elif t == "pie":
        if series:
            return None  # the app draws a bar instead; the code must match
        L += [
            "fig.add_pie(labels=df[X].astype(str), values=df[Y], textinfo='label+percent',",
            '             marker=dict(colors=COLORS, line=dict(color="#ffffff", width=2)))',
        ]
    elif t == "heatmap":
        if not series:
            return None
        L += [
            'grid = df.pivot_table(index=S, columns=X, values=Y, aggfunc="first")',
            "fig.add_heatmap(z=grid.values, x=grid.columns.astype(str), y=grid.index.astype(str),",
            '                colorscale=[[0, "#eaf2fc"], [0.5, "#86b6ef"], [1, "#1f4f8f"]], xgap=2, ygap=2)',
            'fig.update_xaxes(type="category")',
            'fig.update_yaxes(type="category")',
        ]
    elif t == "sankey":
        if not series:
            return None
        # source and target are separate sets of nodes, so a value on both sides never makes a loop
        L += [
            "sources = list(dict.fromkeys(df[X].astype(str)))",
            "targets = list(dict.fromkeys(df[S].astype(str)))",
            "fig.add_sankey(",
            "    node=dict(label=sources + targets, color=COLORS[0], pad=16, thickness=16),",
            "    link=dict(source=[sources.index(v) for v in df[X].astype(str)],",
            "              target=[len(sources) + targets.index(v) for v in df[S].astype(str)],",
            "              value=df[Y], color='rgba(42,120,214,0.25)'))",
        ]
    elif t == "kaplan_meier":
        band = bool(p.lower_bound and p.upper_bound)
        L += [
            "for i, (name, part) in enumerate(groups):",
            "    part = part.sort_values(X)",
            "    color = COLORS[i % len(COLORS)]",
        ]
        if band:
            L += [
                "    fig.add_scatter(x=part[X], y=part[LOWER], mode='lines', showlegend=False,",
                '                    line=dict(width=0, shape="hv"), hoverinfo="skip")',
                "    fig.add_scatter(x=part[X], y=part[UPPER], mode='lines', showlegend=False,",
                '                    line=dict(width=0, shape="hv"), fill="tonexty",',
                '                    fillcolor=color + "22", hoverinfo="skip")',
            ]
        L += [
            "    fig.add_scatter(x=part[X], y=part[Y], name=str(name) or Y, mode='lines',",
            '                    line=dict(color=color, width=3, shape="hv"))',
            'fig.update_yaxes(range=[0, 1], tickformat=".0%")',
        ]
    elif t == "forest":
        if not (p.lower_bound and p.upper_bound):
            return None
        L += [
            "rows = df.dropna(subset=[X, Y, LOWER, UPPER])",
            "for i, (name, part) in enumerate(groups_of(rows)):",
            "    color = COLORS[i % len(COLORS)]",
            "    labels = part[Y].astype(str) + ('' if not S else ' · ' + part[S].astype(str))",
            "    fig.add_scatter(x=part[X], y=labels, name=str(name) or X, mode='markers',",
            "                    marker=dict(color=color, size=9, line=dict(color='#ffffff', width=1)),",
            "                    error_x=dict(type='data', symmetric=False, color=color, thickness=1.5, width=4,",
            "                                 array=part[UPPER] - part[X], arrayminus=part[X] - part[LOWER]))",
            'fig.update_yaxes(type="category", autorange="reversed")',
        ]
        if p.reference_value is not None:
            L.append(
                f'fig.add_vline(x={float(p.reference_value)!r}, line_dash="dash", line_color=MUTED, line_width=1)'
            )
        if p.log_scale:
            L.append('fig.update_xaxes(type="log")')
    else:
        return None
    return L


def _sql_literal(sql: str) -> str:
    """A Python string literal for the SQL: readable triple quotes when that is provably safe."""
    body = sql.strip("\n")
    if '"""' in body or "\\" in body or body.endswith('"') or "\r" in body:
        return repr(body)
    return '"""\n' + body + '\n"""'


def _safe_file_name(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return base or "cohort.csv"


def _fix_lines(steps: list[dict]) -> list[str]:
    """pandas code repeating the data fixes the user approved on import (mirrors forge.prep.apply_fixes)."""
    if not steps:
        return []
    out = [f"# {len(steps)} data fix(es) you approved on import, applied in the same way:"]
    uses_sentinels = any("outside" in (st.get("detail") or {}) for st in steps)
    if uses_sentinels:
        out.append(f"SENTINELS = {list(SENTINELS)!r}")
    for st in steps:
        col, detail = st["column"], st.get("detail") or {}
        if st["action"] == "rename":
            out.append(
                f"patients.loc[patients[{col!r}].astype(str) == {str(detail['from'])!r}, {col!r}] = {detail['to']!r}"
            )
        elif "outside" in detail:
            low, high = detail["outside"]
            out += [
                f"_num = pd.to_numeric(patients[{col!r}], errors='coerce')",
                f"patients.loc[_num.notna() & ~_num.isin(SENTINELS) & ((_num < {float(low)!r}) | (_num > {float(high)!r})), {col!r}] = float('nan')",
            ]
        else:
            values = list(detail.get("values", []))
            out.append(
                f"patients.loc[patients[{col!r}].isin({values!r}) | pd.to_numeric(patients[{col!r}], errors='coerce').isin({values!r}), {col!r}] = float('nan')"
            )
    return out


def _data_block(
    data: QueryData, *, sql: str | None, cohort_file: str | None, fix_steps: list[dict], lib: str,
    after_load: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """(import lines, loading lines). Query mode reads the CSV; fallback embeds the result rows."""
    imports = ["import pandas as pd"]
    if sql and cohort_file:
        imports.insert(0, "import duckdb")
        lines = [
            f"COHORT_PATH = {_safe_file_name(cohort_file)!r}  # path to the cohort CSV you imported",
            "patients = pd.read_csv(COHORT_PATH)",
            "# The app trims header whitespace and any byte-order mark.",
            'patients.columns = [str(c).strip().lstrip("\\ufeff") for c in patients.columns]',
            *_fix_lines(fix_steps),
            "",
            f"SQL = {_sql_literal(sql)}",
            "",
            "con = duckdb.connect()",
            'con.register("patients", patients)',
            "df = con.execute(SQL).df()",
            *([ "", "# Reshape the one-row result to one row per measure, as charted.", *after_load] if after_load else []),
        ]
        return imports, lines
    return imports, [
        "# The query could not be reproduced from the cohort file, so the result rows are embedded.",
        f"df = pd.DataFrame({_frame_literal(data)})",
    ]


def _validate_columns(p: Presentation, data: QueryData) -> bool:
    keys = {c.key for c in data.columns}
    for col in (p.x_axis, p.y_axis, p.color_series, p.lower_bound, p.upper_bound):
        if col is not None and col not in keys:
            return False
    return bool(p.x_axis and p.y_axis)


def _vars(p: Presentation) -> list[str]:
    out = [f"X = {p.x_axis!r}", f"Y = {p.y_axis!r}", f"S = {p.color_series!r}  # series column, or None"]
    if p.lower_bound and p.upper_bound:
        out += [f"LOWER = {p.lower_bound!r}", f"UPPER = {p.upper_bound!r}"]
    return out


def _groups_helper() -> list[str]:
    return [
        "def groups_of(frame):",
        "    if S is None:",
        '        return [("", frame)]',
        '    return list(frame.assign(**{S: frame[S].fillna("Unspecified").astype(str)}).groupby(S, sort=False))',
        "",
        "groups = groups_of(df)",
    ]


def _labels(p: Presentation) -> tuple[str, str, str]:
    horizontal = p.type == "horizontal_bar"
    xt = _pretty(p.x_label or p.x_axis)
    yt = _pretty(p.y_label or p.y_axis)
    if horizontal:
        xt, yt = yt, xt
    return p.title or "", xt, yt


def _plotly_script(p: Presentation, data: QueryData, *, run_output: str | None = None, **load) -> str | None:
    body = _body(p)
    if body is None:
        return None
    series = p.color_series
    title, xt, yt = _labels(p)
    if run_output:
        load = {**load, "sql": None}  # run variant uses the already-validated rows
    imports, loading = _data_block(data, lib="plotly", **load)
    out = [
        "# Generated by SecureQuery (Plotly). Requires: pip install plotly pandas duckdb kaleido",
        *imports,
        "import plotly.graph_objects as go",
        "",
        f"COLORS = {COLORS!r}",
        f"INK, MUTED, GRID = {INK!r}, {MUTED!r}, {GRID!r}",
        "",
        *loading,
        "",
        *_vars(p),
        "",
        *_groups_helper(),
        "fig = go.Figure()",
        *body,
        "",
        "fig.update_layout(",
        f"    title=dict(text={title!r}, x=0, xanchor='left', font=dict(size=15, color=INK)),",
        '    paper_bgcolor="#ffffff", plot_bgcolor="#ffffff", colorway=COLORS,',
        "    font=dict(size=12, color=MUTED),",
        f"    showlegend={p.type not in {'heatmap', 'sankey'} and (series is not None or p.type == 'pie')},",
        '    legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center"),',
        ")",
    ]
    if p.type not in {"pie", "heatmap", "sankey"}:
        out += [
            f"fig.update_xaxes(title_text={xt!r}, gridcolor=GRID, zeroline=False)",
            f"fig.update_yaxes(title_text={yt!r}, gridcolor=GRID, zeroline=False)",
        ]
    if run_output:
        out += ["", f"OUT = {run_output!r}", "fig.write_image(OUT, width=900, height=520, scale=2)", ""]
    else:
        out += ["", "fig.show()", ""]
    return "\n".join(out)


def _seaborn_body(p: Presentation) -> list[str] | None:
    t = p.type
    hue = "hue=S, " if p.color_series else ""
    color = "" if p.color_series else "color=COLORS[0], "
    pal = "palette=COLORS[: df[S].nunique()], " if p.color_series else ""
    L: list[str] = []
    if t == "bar":
        L.append(f"sns.barplot(data=df, x=X, y=Y, {hue}{color}{pal}errorbar=None, ax=ax)")
    elif t == "horizontal_bar":
        L.append(f'sns.barplot(data=df, x=Y, y=X, {hue}{color}{pal}orient="h", errorbar=None, ax=ax)')
    elif t == "stacked_bar":
        if not p.color_series:
            L.append("df.plot.bar(x=X, y=Y, stacked=True, color=COLORS[0], ax=ax, legend=False)")
        else:
            L += [
                'grid = df.pivot_table(index=X, columns=S, values=Y, aggfunc="sum", sort=False)',
                "grid.plot.bar(stacked=True, color=COLORS[: len(grid.columns)], ax=ax)",
                "ax.legend(title=S)",
            ]
    elif t == "line":
        L.append(
            f'sns.lineplot(data=df, x=X, y=Y, {hue}{color}{pal}marker="o", sort=False, errorbar=None, ax=ax)'
        )
    elif t == "area":
        L += [
            "for i, (name, part) in enumerate(groups):",
            "    ax.fill_between(part[X].astype(str), part[Y], alpha=0.25, color=COLORS[i % len(COLORS)])",
            "    ax.plot(part[X].astype(str), part[Y], marker='o', label=str(name) or Y, color=COLORS[i % len(COLORS)])",
        ]
    elif t == "scatter":
        L.append(f"sns.scatterplot(data=df, x=X, y=Y, {hue}{color}{pal}s=60, ax=ax)")
    elif t == "pie":
        if p.color_series:
            return None
        L += [
            "ax.pie(df[Y], labels=df[X].astype(str), colors=COLORS, autopct='%1.0f%%',",
            "       wedgeprops=dict(edgecolor='white', linewidth=2))",
            "ax.set_ylabel('')",
        ]
    elif t == "heatmap":
        if not p.color_series:
            return None
        L += [
            'grid = df.pivot_table(index=S, columns=X, values=Y, aggfunc="first")',
            'ramp = LinearSegmentedColormap.from_list("ramp", ["#eaf2fc", "#86b6ef", "#1f4f8f"])',
            "sns.heatmap(grid, cmap=ramp, linewidths=2, linecolor='white', annot=True, fmt='g', ax=ax)",
        ]
    elif t == "kaplan_meier":
        L += [
            "for i, (name, part) in enumerate(groups):",
            "    part = part.sort_values(X)",
            "    color = COLORS[i % len(COLORS)]",
        ]
        if p.lower_bound and p.upper_bound:
            L.append("    ax.fill_between(part[X], part[LOWER], part[UPPER], step='post', alpha=0.15, color=color)")
        L += [
            "    ax.step(part[X], part[Y], where='post', linewidth=2.5, color=color, label=str(name) or Y)",
            "ax.set_ylim(0, 1)",
            "ax.yaxis.set_major_formatter(PercentFormatter(1.0))",
        ]
    elif t == "forest":
        if not (p.lower_bound and p.upper_bound):
            return None
        L += [
            "rows = df.dropna(subset=[X, Y, LOWER, UPPER]).reset_index(drop=True)",
            "labels = rows[Y].astype(str) + ('' if not S else ' · ' + rows[S].astype(str))",
            "ypos = list(range(len(rows)))",
            "ax.errorbar(rows[X], ypos, xerr=[rows[X] - rows[LOWER], rows[UPPER] - rows[X]], fmt='o',",
            "            color=COLORS[0], ecolor=COLORS[0], capsize=4, markersize=8)",
            "ax.set_yticks(ypos, labels)",
            "ax.invert_yaxis()",
        ]
        if p.reference_value is not None:
            L.append(f"ax.axvline({float(p.reference_value)!r}, color=MUTED, linestyle='--', linewidth=1)")
        if p.log_scale:
            L.append("ax.set_xscale('log')")
    else:
        return None
    return L


def _seaborn_script(p: Presentation, data: QueryData, *, run_output: str | None = None, **load) -> str | None:
    body = _seaborn_body(p)
    if body is None:
        return None
    title, xt, yt = _labels(p)
    if run_output:
        load = {**load, "sql": None}
    imports, loading = _data_block(data, lib="seaborn", **load)
    extra = []
    if p.type == "heatmap":
        extra.append("from matplotlib.colors import LinearSegmentedColormap")
    if p.type == "kaplan_meier":
        extra.append("from matplotlib.ticker import PercentFormatter")
    out = [
        "# Generated by SecureQuery (seaborn). Requires: pip install seaborn matplotlib pandas duckdb",
        *imports,
        *(["import matplotlib", 'matplotlib.use("Agg")'] if run_output else []),
        "import matplotlib.pyplot as plt",
        "import seaborn as sns",
        *extra,
        "",
        f"COLORS = {COLORS!r}",
        f"INK, MUTED, GRID = {INK!r}, {MUTED!r}, {GRID!r}",
        'sns.set_theme(style="whitegrid", rc={"grid.color": GRID, "axes.edgecolor": "#d1d5db", "text.color": MUTED})',
        "",
        *loading,
        "",
        *_vars(p),
        "",
        *_groups_helper(),
        "fig, ax = plt.subplots(figsize=(9, 5))",
        *body,
        "",
        f"ax.set_title({title!r}, loc='left', fontsize=13, color=INK)",
    ]
    if p.type not in {"pie", "heatmap"}:
        out += [f"ax.set_xlabel({xt!r})", f"ax.set_ylabel({yt!r})"]
    if p.type in {"bar", "stacked_bar", "line", "area"}:
        out += ["if df[X].nunique() > 6:", "    plt.setp(ax.get_xticklabels(), rotation=45, ha='right')"]  # generated code, not meaning
    if p.type in {"bar", "horizontal_bar", "stacked_bar", "line", "area", "scatter", "kaplan_meier"} and (
        p.color_series or p.type in {"area", "kaplan_meier"}
    ):
        out.append("if ax.get_legend_handles_labels()[0]:")
        out.append('    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=4, frameon=False)')
    out.append("fig.tight_layout()")
    if run_output:
        out += [f"OUT = {run_output!r}", "fig.savefig(OUT, dpi=160, bbox_inches='tight')", ""]
    else:
        out += ["plt.show()", ""]
    return "\n".join(out)


def build_scripts(
    p: Presentation,
    data: QueryData,
    *,
    sql: str | None = None,
    cohort_file: str | None = None,
    fix_steps: list[dict] | None = None,
    run_output: str | None = None,
    after_load: list[str] | None = None,
) -> dict[str, str | None]:
    """Plotly and seaborn scripts for a validated chart. A library maps to ``None`` when unavailable."""
    empty: dict[str, str | None] = {lib: None for lib in LIBRARIES}
    if p.type not in SUPPORTED or data.truncated or not data.rows or not _validate_columns(p, data):
        return empty
    load = {"sql": sql, "cohort_file": cohort_file, "fix_steps": list(fix_steps or []), "after_load": list(after_load or [])}
    makers = {"plotly": _plotly_script, "seaborn": _seaborn_script}
    result = dict(empty)
    for lib, make in makers.items():
        try:
            script = make(p, data, run_output=run_output, **load)
            if script is not None:
                ast.parse(script)
            result[lib] = script
        except Exception:  # code is a convenience; it must never break a chart
            result[lib] = None
    return result
