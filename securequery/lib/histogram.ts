import { toNumber } from "./chartTheme";

type Row = Record<string, string | number | null>;

/** A bin's position on the number line: the number itself, or the middle of a range like "20-30" / "20 to 30". */
export function binPosition(value: string | number | null | undefined): number | null {
  const direct = toNumber(value);
  if (direct !== null) return direct;
  const range = /^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)\s*$/.exec(String(value ?? ""));
  return range ? (Number(range[1]) + Number(range[2])) / 2 : null;
}

/** Whether the rows are a frequency table: five or more bins, each with a number position and a non-negative count. */
export function isFrequencyTable(rows: Row[], xKey: string, yKey: string): boolean {
  if (rows.length < 5) return false;
  return rows.every((r) => binPosition(r[xKey]) !== null && (toNumber(r[yKey]) ?? -1) >= 0);
}

/** The rows ordered along the number line. */
export function sortedBins(rows: Row[], xKey: string): Row[] {
  return [...rows].sort((a, b) => (binPosition(a[xKey]) ?? 0) - (binPosition(b[xKey]) ?? 0));
}

export interface QuartileMark {
  name: "Q1" | "Median" | "Q3";
  /** Index of the bin that holds this quantile (a bar position on the category axis). */
  index: number;
  /** The bin's label, so a range bin is reported as the range, not as a made-up exact value. */
  at: string;
}

/** Q1, median and Q3 of a frequency table: the bin where the running count first reaches 25%, 50% and 75% of the total. */
export function quartileMarks(sorted: Row[], xKey: string, yKey: string): QuartileMark[] {
  const counts = sorted.map((r) => toNumber(r[yKey]) ?? 0);
  const total = counts.reduce((a, b) => a + b, 0);
  if (total <= 0) return [];
  const marks: QuartileMark[] = [];
  for (const [name, share] of [["Q1", 0.25], ["Median", 0.5], ["Q3", 0.75]] as const) {
    let running = 0;
    const index = counts.findIndex((c) => (running += c) >= share * total);
    if (index >= 0) marks.push({ name, index, at: String(sorted[index]![xKey] ?? "") });
  }
  return marks;
}

const MARK_COLORS: Record<QuartileMark["name"], string> = { Q1: "#9b9a94", Median: "#4e2a84", Q3: "#9b9a94" };
export const markColor = (name: QuartileMark["name"]) => MARK_COLORS[name];

/** Text for a bar: the count and its share of the total, such as "420 (60%)". */
export function shareText(value: number | null, total: number): string {
  if (value === null) return "";
  const share = total > 0 ? (value / total) * 100 : 0;
  const shown = share >= 10 || Number.isInteger(share) ? Math.round(share) : Math.round(share * 10) / 10;
  return `${Number.isInteger(value) ? value.toLocaleString("en-US") : String(+value.toFixed(2))} (${shown}%)`;
}
