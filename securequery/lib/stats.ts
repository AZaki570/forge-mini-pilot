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

/** Standard normal CDF approximation (Abramowitz & Stegun). */
export function normalCdf(x: number): number {
  const t = 1 / (1 + 0.2316419 * Math.abs(x));
  const d = 0.3989423 * Math.exp((-x * x) / 2);
  const prob =
    d *
    t *
    (0.3193815 +
      t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return x > 0 ? 1 - prob : prob;
}

export function twoTailedPFromZ(z: number): number {
  return 2 * (1 - normalCdf(Math.abs(z)));
}

export interface WelchTTestResult {
  tStat: number;
  df: number;
  pValue: number;
  meanA: number;
  meanB: number;
  nA: number;
  nB: number;
}

export function welchTTest(groupA: number[], groupB: number[]): WelchTTestResult {
  const nA = groupA.length;
  const nB = groupB.length;
  const meanA = calcMean(groupA);
  const meanB = calcMean(groupB);
  const vA = calcStdDev(groupA, true) ** 2;
  const vB = calcStdDev(groupB, true) ** 2;
  const se = Math.sqrt(vA / nA + vB / nB);
  const tStat = se === 0 ? 0 : (meanA - meanB) / se;
  const num = vA / nA + vB / nB;
  const df =
    num === 0
      ? nA + nB - 2
      : num ** 2 /
        ((vA / nA) ** 2 / (nA - 1 || 1) + (vB / nB) ** 2 / (nB - 1 || 1));
  const pValue = twoTailedPFromZ(tStat);
  return { tStat, df, pValue, meanA, meanB, nA, nB };
}

export interface PearsonResult {
  r: number;
  pValue: number;
  n: number;
}

export function pearsonCorrelation(xArr: number[], yArr: number[]): PearsonResult {
  const n = Math.min(xArr.length, yArr.length);
  if (n < 3) return { r: 0, pValue: 1, n };
  const xs = xArr.slice(0, n);
  const ys = yArr.slice(0, n);
  const mx = calcMean(xs);
  const my = calcMean(ys);
  let num = 0;
  let dx = 0;
  let dy = 0;
  for (let i = 0; i < n; i++) {
    const a = xs[i]! - mx;
    const b = ys[i]! - my;
    num += a * b;
    dx += a * a;
    dy += b * b;
  }
  const denom = Math.sqrt(dx * dy);
  const r = denom === 0 ? 0 : num / denom;
  const t = Math.abs(r) < 1 ? (r * Math.sqrt(n - 2)) / Math.sqrt(1 - r * r) : 0;
  const pValue = twoTailedPFromZ(t);
  return { r, pValue, n };
}

export interface AnovaResult {
  fStat: number;
  dfBetween: number;
  dfWithin: number;
  pValue: number;
  groupMeans: { group: string; mean: number; n: number }[];
}

export function oneWayAnova(groups: { label: string; values: number[] }[]): AnovaResult {
  const k = groups.length;
  const all = groups.flatMap((g) => g.values);
  const grandMean = calcMean(all);
  const nTotal = all.length;
  let ssBetween = 0;
  let ssWithin = 0;
  const groupMeans: { group: string; mean: number; n: number }[] = [];

  for (const g of groups) {
    const mean = calcMean(g.values);
    groupMeans.push({ group: g.label, mean, n: g.values.length });
    ssBetween += g.values.length * (mean - grandMean) ** 2;
    for (const v of g.values) {
      ssWithin += (v - mean) ** 2;
    }
  }

  const dfBetween = Math.max(k - 1, 1);
  const dfWithin = Math.max(nTotal - k, 1);
  const msBetween = ssBetween / dfBetween;
  const msWithin = ssWithin / dfWithin;
  const fStat = msWithin === 0 ? 0 : msBetween / msWithin;
  const pValue = twoTailedPFromZ(Math.sqrt(fStat));
  return { fStat, dfBetween, dfWithin, pValue, groupMeans };
}

export interface OddsRatioResult {
  or: number;
  a: number;
  b: number;
  c: number;
  d: number;
  pValue: number;
}

/** 2×2 table: rows exposure ±, cols outcome ±. */
export function oddsRatio2x2(
  a: number,
  b: number,
  c: number,
  d: number,
): OddsRatioResult {
  const or = b === 0 || c === 0 ? NaN : (a * d) / (b * c);
  const n = a + b + c + d;
  const expected =
    n === 0
      ? 0
      : ((a + b) * (a + c)) / n;
  const chi2 =
    expected === 0
      ? 0
      : ((Math.abs(a - expected) - 0.5) ** 2) / expected;
  const pValue = 1 - normalCdf(Math.sqrt(chi2));
  return { or, a, b, c, d, pValue };
}

export function fmtNum(n: number, digits = 2): string {
  if (!Number.isFinite(n)) return "—";
  return n.toFixed(digits);
}

export function fmtP(p: number): string {
  if (!Number.isFinite(p)) return "—";
  if (p < 0.001) return "<0.001";
  return p.toFixed(3);
}
