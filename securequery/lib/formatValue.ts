/** Numbers for people: whole numbers with thousands separators, decimals trimmed to what is meaningful. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : null;
  if (n === null) return String(value);
  if (Number.isNaN(n)) return "—";
  if (!Number.isFinite(n)) return n > 0 ? "∞" : "-∞";
  if (Object.is(n, -0)) return "0";
  if (Number.isInteger(n)) return n.toLocaleString("en-US");
  const abs = Math.abs(n);
  if (abs !== 0 && abs < 0.001) return n.toPrecision(2);
  return n.toLocaleString("en-US", { maximumFractionDigits: abs < 1 ? 4 : 2 });
}

/** A column name shown as a label: "avg_age_years" -> "Avg age years"; expressions such as "corr(a, b)" are kept. */
export function prettyLabel(name: string): string {
  if (/[()]/.test(name)) return name;
  const spaced = name.replace(/_/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
