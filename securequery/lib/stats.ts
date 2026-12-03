export function calcMean(values: number[]): number {
  if (values.length === 0) return NaN;
  return values.reduce((a, b) => a + b, 0) / values.length;
}

export function calcStdDev(values: number[], sample = true): number {
  if (values.length < 2) return 0;
  const mean = calcMean(values);
  const variance =
    values.reduce((acc, v) => acc + (v - mean) ** 2, 0) /
    (sample ? values.length - 1 : values.length);
  return Math.sqrt(variance);
}

export function calcMedian(values: number[]): number {
  if (values.length === 0) return NaN;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[mid - 1]! + sorted[mid]!) / 2
    : sorted[mid]!;
}

export function calcPercentile(values: number[], p: number): number {
  if (values.length === 0) return NaN;
  const sorted = [...values].sort((a, b) => a - b);
  const idx = (p / 100) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo]!;
  const w = idx - lo;
  return sorted[lo]! * (1 - w) + sorted[hi]! * w;
}

export function calcSkewness(values: number[]): number {
  const n = values.length;
  if (n < 3) return 0;
  const mean = calcMean(values);
  const sd = calcStdDev(values, true);
  if (sd === 0) return 0;
  const m3 =
    values.reduce((acc, v) => acc + ((v - mean) / sd) ** 3, 0) / n;
  return m3;
}

export function calcCI95(values: number[]): [number, number] {
  const mean = calcMean(values);
  const se = calcStdDev(values, true) / Math.sqrt(values.length || 1);
  const margin = 1.96 * se;
  return [mean - margin, mean + margin];
}

export function fmtNum(n: number, digits = 2): string {
  if (!Number.isFinite(n)) return "—";
  return n.toFixed(digits);
}
