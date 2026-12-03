import type { Dataset } from "./types";

export interface BinaryShape {
  shape: "binary";
  /** Larger group first. */
  groups: { label: string; raw: string; count: number; pct: number }[];
  n: number;
  missing: number;
}

export interface DateShape {
  shape: "date";
  n: number;
  missing: number;
  min: number;
  max: number;
  spanDays: number;
  distinctDays: number;
  unit: "day" | "week" | "month";
  bins: { label: string; count: number }[];
}

export type VariableShape = BinaryShape | DateShape;

const ISO = /^(\d{4})-(\d{2})-(\d{2})(?:[T ]|$)/;
const US = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/;
const DAY = 86_400_000;

function parseDate(raw: unknown): number | null {
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  let y: number, m: number, d: number;
  const iso = ISO.exec(s);
  if (iso) {
    [y, m, d] = [+iso[1]!, +iso[2]!, +iso[3]!];
  } else {
    const us = US.exec(s);
    if (!us) return null;
    [m, d, y] = [+us[1]!, +us[2]!, +us[3]!];
  }
  if (m < 1 || m > 12 || d < 1 || d > 31) return null;
  return Date.UTC(y, m - 1, d);
}

const isBlank = (v: unknown) => v === "" || v === null || v === undefined;

function friendlyLabel(raw: string): string {
  const k = raw.trim().toLowerCase();
  if (k === "1" || k === "true" || k === "yes" || k === "y") return raw === "1" ? "Yes (1)" : raw;
  if (k === "0" || k === "false" || k === "no" || k === "n") return raw === "0" ? "No (0)" : raw;
  return raw;
}

export function formatShapeDate(t: number): string {
  return new Date(t).toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** Detects columns that deserve a dedicated view: dates and two-value (binary) fields. */
export function detectVariableShape(dataset: Dataset, variable: string): VariableShape | null {
  const raw = dataset.rows.map((r) => r[variable]);
  const present = raw.filter((v) => !isBlank(v));
  const missing = raw.length - present.length;
  if (present.length === 0) return null;

  // Dates: nearly every value parses as a calendar date.
  const stamps = present.map(parseDate).filter((t): t is number => t !== null);
  if (stamps.length >= 3 && stamps.length / present.length >= 0.9) {
    const min = Math.min(...stamps);
    const max = Math.max(...stamps);
    const spanDays = Math.round((max - min) / DAY);
    const unit: DateShape["unit"] = spanDays <= 45 ? "day" : spanDays <= 400 ? "week" : "month";
    const key = (t: number) => {
      const d = new Date(t);
      if (unit === "day") return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
      if (unit === "week") return t - ((d.getUTCDay() + 6) % 7) * DAY;
      return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
    };
    const counts = new Map<number, number>();
    for (const t of stamps) counts.set(key(t), (counts.get(key(t)) ?? 0) + 1);
    // Fill gaps so quiet periods show as zero rather than disappearing.
    const first = key(min);
    const last = key(max);
    const bins: DateShape["bins"] = [];
    for (let t = first; t <= last; ) {
      const d = new Date(t);
      bins.push({
        label:
          unit === "month"
            ? d.toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" })
            : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }),
        count: counts.get(t) ?? 0,
      });
      t =
        unit === "day"
          ? t + DAY
          : unit === "week"
            ? t + 7 * DAY
            : Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
      if (bins.length > 400) break;
    }
    return {
      shape: "date",
      n: stamps.length,
      missing,
      min,
      max,
      spanDays,
      distinctDays: new Set(stamps).size,
      unit,
      bins,
    };
  }

  // Binary: exactly two distinct non-missing values.
  const counts = new Map<string, number>();
  for (const v of present) {
    const k = String(v).trim();
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  if (counts.size === 2) {
    const total = present.length;
    const groups = [...counts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([rawValue, count]) => ({
        raw: rawValue,
        label: friendlyLabel(rawValue),
        count,
        pct: (count / total) * 100,
      }));
    return { shape: "binary", groups, n: total, missing };
  }
  return null;
}
