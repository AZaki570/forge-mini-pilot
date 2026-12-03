/**
 * Turns an uploaded data dictionary into what the model is given: for each variable, the columns the person chose.
 * One column marks the variable names; every other column the person ticks is passed on, so the model sees exactly
 * what they selected and nothing else. Columns are suggested from their HEADER NAMES only (never from what the
 * cells contain); when nothing is recognised, nothing is guessed and the person chooses or writes descriptions.
 * Rules only: no network, no model.
 */
import type { ParsedTable } from "./tableParse";
import type { CodebookEntry, ColumnKind } from "./types";

export const norm = (text: string) => text.toLowerCase().replace(/[^a-z0-9]/g, "");

// Header names that mean "the variable's name", best first.
const VARIABLE_HEADERS = [
  "variable", "variablename", "varname", "field", "fieldname", "columnname", "column", "name", "item", "parameter",
  "feature", "attribute", "variableid", "code", "key",
];
// Header names that mean "a description", best first; label-like names are the weaker second choice.
const DESCRIPTION_HEADERS = ["description", "definition", "meaning", "details", "explanation", "desc", "comments", "comment", "notes", "note"];
const LABEL_HEADERS = ["label", "displayname", "title", "shortname", "varlabel", "variablelabel", "prettyname"];

export function findVariableColumn(headers: string[]): string | null {
  const normed = headers.map(norm);
  for (const name of VARIABLE_HEADERS) {
    const i = normed.indexOf(name);
    if (i >= 0) return headers[i]!;
  }
  return null;
}

export function findDescriptionColumn(headers: string[], variableColumn: string | null): string | null {
  const candidates = headers.map((h, i) => ({ h, n: norm(h), i })).filter((c) => c.h !== variableColumn);
  for (const names of [DESCRIPTION_HEADERS, LABEL_HEADERS]) {
    for (const name of names) {
      const exact = candidates.find((c) => c.n === name);
      if (exact) return exact.h;
    }
    const partial = candidates.find((c) => c.n.length >= 4 && names.some((n) => c.n.includes(n)));
    if (partial) return partial.h;
  }
  return null;
}

/**
 * A one-column dictionary used as free text: every line that starts with a cohort column's name (any case or
 * punctuation) is attached to that variable as its description; other lines are reported, not guessed at.
 */
function fromLines(
  table: ParsedTable,
  header: string,
  cohortHeaders: string[],
  cohortKinds: Record<string, ColumnKind>,
): DictionaryProposal {
  const names = cohortHeaders.map((h) => ({ h, n: norm(h) })).filter((c) => c.n);
  const byVariable = new Map<string, string[]>();
  let unmatched = 0;
  for (const row of table.rows) {
    const text = clean(row[0]);
    if (!text) continue;
    const t = norm(text);
    const best = names.filter((c) => t.startsWith(c.n)).sort((a, b) => b.n.length - a.n.length)[0];
    if (best) byVariable.set(best.h, [...(byVariable.get(best.h) ?? []), text]);
    else unmatched += 1;
  }
  const entries: CodebookEntry[] = [...byVariable.entries()].map(([variable, lines]) => ({
    variable, label: variable, cdiscDomain: "DM", terminology: "—", unit: "—", referenceRange: "—",
    collectionMethod: "—", validationRule: "—", kind: cohortKinds[variable] ?? "categorical", description: lines.join(" "),
  }));
  const documented = new Set(entries.map((e) => e.variable));
  const undocumented = cohortHeaders.filter((h) => !documented.has(h));
  const warnings: string[] = [];
  if (unmatched) warnings.push(`${unmatched} line(s) do not start with a variable name, so they were not used.`);
  if (entries.length === 0) warnings.push("No line starts with a cohort column name, so nothing could be attached to a variable.");
  return {
    headers: table.headers,
    noColumns: false,
    variableColumn: null,
    suggestedColumn: null,
    includedColumns: [header],
    entries,
    matched: documented.size,
    unmatchedVariables: [],
    undocumented,
    extraColumns: false,
    warnings,
  };
}

/** The dictionary as the model will receive it: per variable, the text of the columns the person included. */
export interface DictionaryProposal {
  headers: string[];
  /** True when the file has no columns at all, so writing the descriptions is the only way. */
  noColumns: boolean;
  /** Header that holds variable names, or null when no header says so (the person must click one). */
  variableColumn: string | null;
  /** The column suggested from its header name as the description, or null when no header says so. */
  suggestedColumn: string | null;
  /** The columns whose text is given to the model for each variable (never includes the variable-name column). */
  includedColumns: string[];
  entries: CodebookEntry[];
  /** Cohort columns the dictionary describes. */
  matched: number;
  /** Dictionary variables that are not in the cohort. */
  unmatchedVariables: string[];
  /** Cohort columns the dictionary does not describe. */
  undocumented: string[];
  /** True when some columns are not included, so the model will not see them. */
  extraColumns: boolean;
  warnings: string[];
}

const clean = (v: string | undefined) => (v ?? "").trim();

/**
 * The text the model sees for one variable. One included column: its text as written. Several: each value is
 * named by its column ("Units: years · Type: integer") so the model can tell them apart. Blank cells are left out.
 */
export function composeText(headers: string[], row: string[], indexes: number[]): string {
  const cells = indexes.map((i) => ({ header: headers[i]!, value: clean(row[i]) })).filter((c) => c.value);
  if (indexes.length === 1) return cells[0]?.value ?? "";
  return cells.map((c) => `${c.header}: ${c.value}`).join(" · ");
}

export function proposeDictionary(
  table: ParsedTable | null,
  cohortHeaders: string[],
  cohortKinds: Record<string, ColumnKind>,
  /** `includeColumns` undefined = use the suggested column; an array (possibly empty) = exactly the person's choice. */
  options: { variableColumn?: string; includeColumns?: string[] } = {},
): DictionaryProposal {
  const empty: DictionaryProposal = {
    headers: table?.headers ?? [],
    noColumns: !table || table.headers.length === 0,
    variableColumn: null,
    suggestedColumn: null,
    includedColumns: [],
    entries: [],
    matched: 0,
    unmatchedVariables: [],
    undocumented: [...cohortHeaders],
    extraColumns: false,
    warnings: [],
  };
  if (!table) return { ...empty, warnings: ["No data dictionary could be read."] };
  if (empty.noColumns) return { ...empty, warnings: ["The dictionary has no columns. Write the descriptions yourself."] };

  const variableHeader =
    options.variableColumn && table.headers.includes(options.variableColumn)
      ? options.variableColumn
      : findVariableColumn(table.headers);
  if (!variableHeader) {
    const only = table.headers.length === 1 ? table.headers[0]! : null;
    if (only && options.includeColumns?.includes(only)) return fromLines(table, only, cohortHeaders, cohortKinds);
    return {
      ...empty,
      warnings: [
        only
          ? "This file has one column. Click Names if it lists the variables, or tick Include if it holds the descriptions."
          : "No column is named like a variable name. Click the one that is.",
      ],
    };
  }

  const suggested = findDescriptionColumn(table.headers, variableHeader);
  const included =
    options.includeColumns === undefined
      ? suggested ? [suggested] : []
      : options.includeColumns.filter((h) => h !== variableHeader && table.headers.includes(h));
  const variableIndex = table.headers.indexOf(variableHeader);
  const includedIndexes = included.map((h) => table.headers.indexOf(h));

  const cohortNorms = new Map(cohortHeaders.map((h) => [norm(h), h]));
  const entries: CodebookEntry[] = [];
  const seen = new Set<string>();
  const unmatched: string[] = [];
  const warnings: string[] = [];
  const repeats = new Map<string, number>();
  const repeatNames = new Map<string, string>();
  for (const row of table.rows) {
    const raw = clean(row[variableIndex]);
    if (!raw) continue;
    // Variable names in the dictionary are matched to cohort columns ignoring case, spaces and punctuation.
    const actual = cohortNorms.get(norm(raw)) ?? null;
    const variable = actual ?? raw;
    if (seen.has(variable.toLowerCase())) {
      // One warning per variable, however many extra rows it has.
      const key = variable.toLowerCase();
      repeats.set(key, (repeats.get(key) ?? 0) + 1);
      if (!repeatNames.has(key)) repeatNames.set(key, raw);
      continue;
    }
    seen.add(variable.toLowerCase());
    if (!actual) unmatched.push(raw);
    const description = composeText(table.headers, row, includedIndexes);
    entries.push({
      variable,
      label: variable,
      cdiscDomain: "DM",
      terminology: "—",
      unit: "—",
      referenceRange: "—",
      collectionMethod: "—",
      validationRule: "—",
      kind: cohortKinds[variable] ?? "categorical",
      description: description || undefined,
    });
  }
  const matchedNames = new Set(entries.map((e) => e.variable.toLowerCase()));
  const undocumented = cohortHeaders.filter((h) => !matchedNames.has(h.toLowerCase()));
  for (const [key, extra] of repeats) {
    const name = repeatNames.get(key)!;
    warnings.push(
      extra === 1
        ? `"${name}" is listed more than once; the first entry was kept.`
        : `"${name}" is listed ${extra + 1} times; the first entry was kept.`,
    );
  }
  if (entries.length === 0) warnings.push("The dictionary has no usable variable rows.");
  if (included.length === 0 && entries.length > 0) warnings.push("No dictionary columns are included, so the model gets variable names only.");
  if (unmatched.length) warnings.push(`${unmatched.length} dictionary variable(s) are not in the cohort: ${unmatched.slice(0, 5).join(", ")}${unmatched.length > 5 ? "…" : ""}.`);
  if (undocumented.length) warnings.push(`${undocumented.length} cohort column(s) are not in the dictionary: ${undocumented.slice(0, 5).join(", ")}${undocumented.length > 5 ? "…" : ""}.`);
  return {
    headers: table.headers,
    noColumns: false,
    variableColumn: variableHeader,
    suggestedColumn: suggested,
    includedColumns: included,
    entries,
    matched: cohortHeaders.length - undocumented.length,
    unmatchedVariables: unmatched,
    undocumented,
    extraColumns: table.headers.length > included.length + 1,
    warnings,
  };
}

export type DictionaryMode = "columns" | "write";

/**
 * How the dictionary will be supplied: from columns of the uploaded file, or described by the person themselves.
 * The person's own choice wins. Otherwise columns are used when the headers make the choice obvious (a variable-name
 * column and a column to include), writing is the only option for a file with fewer than two columns, and anything
 * else leaves the choice to the person (null).
 */
export function dictionaryMode(proposal: DictionaryProposal | null, chosen: DictionaryMode | null): DictionaryMode | null {
  if (proposal?.noColumns) return "write";
  if (chosen) return chosen;
  if (!proposal) return null;
  return proposal.variableColumn && proposal.includedColumns.length > 0 ? "columns" : null;
}

/** True while the person still has to decide something before the dictionary can be used. */
export function dictionaryNeedsChoice(
  proposal: DictionaryProposal | null,
  mode: DictionaryMode | null,
  state: { skipped: boolean; includeChosen: boolean },
): boolean {
  if (!proposal || state.skipped || mode === "write") return false;
  if (mode === null) return true;
  // A one-column file can be used as free text without a separate variable-name column.
  const freeText = proposal.headers.length === 1 && proposal.includedColumns.length > 0;
  return (!proposal.variableColumn && !freeText) || (proposal.includedColumns.length === 0 && !state.includeChosen);
}

/**
 * Adds descriptions the user wrote themselves. Only cohort columns can be described; a variable the dictionary did
 * not list gets a new entry. Blank text changes nothing, and a written description replaces any detected one.
 */
export function applyDescriptions(
  entries: CodebookEntry[],
  written: Record<string, string>,
  cohortKinds: Record<string, ColumnKind>,
): CodebookEntry[] {
  const out = entries.map((e) => ({ ...e }));
  const byName = new Map(out.map((e) => [e.variable.toLowerCase(), e]));
  for (const [variable, text] of Object.entries(written)) {
    const description = text.trim();
    if (!description || !(variable in cohortKinds)) continue;
    const found = byName.get(variable.toLowerCase());
    if (found) {
      found.description = description;
    } else {
      const entry: CodebookEntry = {
        variable, label: variable, cdiscDomain: "DM", terminology: "—", unit: "—", referenceRange: "—",
        collectionMethod: "—", validationRule: "—", kind: cohortKinds[variable] ?? "categorical", description,
      };
      out.push(entry);
      byName.set(variable.toLowerCase(), entry);
    }
  }
  return out;
}

/** The standard two-column dictionary (variable,description) as CSV, for saving the cleaned-up version. */
export function toStandardCsv(entries: CodebookEntry[]): string {
  const cell = (v: string) => (/[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
  return ["variable,description", ...entries.map((e) => `${cell(e.variable)},${cell(e.description ?? "")}`)].join("\n") + "\n";
}
