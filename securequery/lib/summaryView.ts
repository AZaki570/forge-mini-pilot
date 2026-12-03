import { formatValue, prettyLabel } from "./formatValue";

type Cell = string | number | null | undefined;
type Row = Record<string, Cell>;

/** More rows than this are cut: the table holds them all. */
export const SUMMARY_MAX_ROWS = 12;
/** From this many numeric measures a heat-table reads better than one bar list per measure. */
const HEAT_FROM_MEASURES = 4;

export interface Tile {
  label: string;
  value: string;
}
export interface BarRow {
  label: string;
  value: string;
  /** 0 to 1 against the measure's largest value; undefined when bars would mislead. */
  share?: number;
}
export interface BarMeasure {
  label: string;
  rows: BarRow[];
}
export interface HeatRow {
  label: string;
  cells: { value: string; tint: number }[];
}

export type SummaryView =
  | { kind: "tiles"; tiles: Tile[] }
  | { kind: "bars"; labelHeader: string; measures: BarMeasure[]; shown: number; total: number }
  | { kind: "heat"; labelHeader: string; headers: string[]; rows: HeatRow[]; shown: number; total: number };

const isNumber = (v: Cell): v is number => typeof v === "number" && Number.isFinite(v);

/**
 * A zero-token visual built from the answer's table, for answers whose model-chosen charts were all dropped.
 * It is honest by construction: bars start at zero, a measure whose values are all equal gets no bars, and colour
 * only ever backs up printed numbers. Text-only or empty tables get none (null).
 */
export function chooseSummaryView(columns: string[], rows: Row[]): SummaryView | null {
  if (rows.length === 0 || columns.length === 0) return null;
  const numeric = columns.filter((c) => rows.every((r) => r[c] === null || r[c] === undefined || r[c] === "" || isNumber(r[c])) && rows.some((r) => isNumber(r[c])));
  if (numeric.length === 0) return null;

  if (rows.length === 1) {
    if (columns.length < 2) return null; // one value: the answer card already shows it large
    return {
      kind: "tiles",
      tiles: columns.map((c) => ({ label: prettyLabel(c), value: formatValue(rows[0][c]) })),
    };
  }

  const text = columns.find((c) => !numeric.includes(c));
  // No text column: a first column of distinct whole numbers (a day, a rank) can label the rows.
  const first = columns[0];
  const labelColumn =
    text ??
    (numeric.length > 1 && new Set(rows.map((r) => r[first])).size === rows.length && rows.every((r) => Number.isInteger(r[first]))
      ? first
      : null);
  if (labelColumn === null) return null;
  const measures = numeric.filter((c) => c !== labelColumn);
  if (measures.length === 0) return null;

  const shownRows = rows.slice(0, SUMMARY_MAX_ROWS);
  const label = (r: Row) => String(r[labelColumn] ?? "—");
  const base = { labelHeader: prettyLabel(labelColumn), shown: shownRows.length, total: rows.length };

  if (measures.length >= HEAT_FROM_MEASURES) {
    const ranges = measures.map((m) => {
      const vs = rows.map((r) => r[m]).filter(isNumber);
      return { min: Math.min(...vs), max: Math.max(...vs) };
    });
    return {
      kind: "heat",
      ...base,
      headers: measures.map(prettyLabel),
      rows: shownRows.map((r) => ({
        label: label(r),
        cells: measures.map((m, i) => {
          const v = r[m];
          const { min, max } = ranges[i];
          return { value: formatValue(v), tint: isNumber(v) && max > min ? (v - min) / (max - min) : 0 };
        }),
      })),
    };
  }

  return {
    kind: "bars",
    ...base,
    measures: measures.map((m) => {
      const vs = rows.map((r) => r[m]).filter(isNumber);
      const max = Math.max(...vs.map(Math.abs));
      const barsHonest = vs.every((v) => v >= 0) && new Set(vs).size > 1 && max > 0;
      return {
        label: prettyLabel(m),
        rows: shownRows.map((r) => {
          const v = r[m];
          return { label: label(r), value: formatValue(v), share: barsHonest && isNumber(v) ? v / max : undefined };
        }),
      };
    }),
  };
}
