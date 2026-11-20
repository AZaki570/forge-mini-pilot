import { findIdColumn } from "./patientLookup";
import type { CategoricalBreakdown, ContinuousSummary, DatasetInsightBundle } from "./datasetInsights";
import type { Finding } from "./insightFindings";
import { fmtNum } from "./stats";
import type { InsightExtras } from "./insightExtras";
import type { Dataset } from "./types";

/** What one row of this dataset represents, worked out from its id column. */
export interface Grain {
  rows: number;
  idColumn: string | null;
  entities: number | null;
  rowsPerEntity: number | null;
  /** Several rows share one id (daily or visit-level data). */
  repeated: boolean;
  entityPlural: string;
  /** Word to use for "one row" in chart copy. */
  unit: string;
  sentence: string;
}

const readable = (v: string) => v.replace(/_/g, " ");

function pluralEntity(idColumn: string): string {
  const stem = idColumn.replace(/(^|_)(id|mrn|uuid)$/i, "").replace(/_+$/, "");
  if (!stem) return "IDs";
  const word = readable(stem);
  return /s$/i.test(word) ? word : `${word}s`;
}

export function describeGrain(dataset: Dataset): Grain {
  const rows = dataset.rows.length;
  const idColumn = findIdColumn(dataset);
  if (!idColumn || rows === 0) {
    return {
      rows,
      idColumn: null,
      entities: null,
      rowsPerEntity: null,
      repeated: false,
      entityPlural: "records",
      unit: "records",
      sentence: `${rows.toLocaleString("en-US")} records and ${dataset.columns.length} variables.`,
    };
  }
  const ids = new Set<string>();
  for (const r of dataset.rows) ids.add(String(r[idColumn]));
  const entities = ids.size;
  const rowsPerEntity = rows / Math.max(entities, 1);
  const repeated = rowsPerEntity >= 1.5;
  const entityPlural = pluralEntity(idColumn);
  return {
    rows,
    idColumn,
    entities,
    rowsPerEntity,
    repeated,
    entityPlural,
    unit: repeated ? "ICU days" : entityPlural,
    sentence: repeated
      ? `${rows.toLocaleString("en-US")} rows for ${entities.toLocaleString("en-US")} ${entityPlural}, about ${fmtNum(rowsPerEntity, 1)} days each. Each row is one day in the ICU for one ${entityPlural.replace(/s$/, "")}, not one ${entityPlural.replace(/s$/, "")}, so a ${entityPlural.replace(/s$/, "")} appears on several rows. Patient-level variables such as age or sex are counted once per ${entityPlural.replace(/s$/, "")}; daily measurements are counted per ICU day.`
      : `${rows.toLocaleString("en-US")} ${entityPlural}, one row each, and ${dataset.columns.length} variables.`,
  };
}

export interface FlagRate {
  basis?: "patients" | "days";
  variable: string;
  label: string;
  /** Share of non-missing rows where the flag is yes / 1, 0-100. */
  ratePct: number;
  n: number;
}

const YES = new Set(["yes", "y", "true", "1"]);
const NO = new Set(["no", "n", "false", "0"]);

const isFlagSummary = (c: ContinuousSummary) =>
  c.n > 0 && c.min === 0 && c.max === 1 && c.histogram.filter((b) => b.count > 0).length <= 2;

/** Yes/no variables, whether stored as 0/1 numbers or as text. */
export function flagRates(insights: DatasetInsightBundle): FlagRate[] {
  const out: FlagRate[] = [];
  for (const c of insights.continuousSummaries) {
    if (isFlagSummary(c)) out.push({ variable: c.variable, label: c.label, ratePct: c.mean * 100, n: c.n, basis: c.basis });
  }
  for (const cat of insights.categoricalBreakdowns) {
    const real = cat.categories.filter((c) => c.value !== "Other");
    const keys = real.map((c) => c.value.toLowerCase());
    if (real.length === 2 && keys.every((k) => YES.has(k) || NO.has(k)) && keys.some((k) => YES.has(k))) {
      const yes = real.find((c) => YES.has(c.value.toLowerCase()))!;
      out.push({ variable: cat.variable, label: cat.label, ratePct: yes.pct, n: cat.total, basis: cat.basis });
    }
  }
  return out.sort((a, b) => b.ratePct - a.ratePct);
}

/** Skew, gaps and spread make a histogram worth showing; flat columns and yes/no flags go elsewhere. */
function distributionScore(c: ContinuousSummary): number {
  if (c.sd <= 0) return -1;
  const skew = Math.min(2, Math.abs(c.mean - c.median) / c.sd);
  return skew + c.missingPct / 100 + Math.min(1, c.n / Math.max(c.n, 1));
}

export function rankDistributions(summaries: ContinuousSummary[]): ContinuousSummary[] {
  return summaries
    .filter((c) => !isFlagSummary(c) && c.sd > 0)
    .map((c) => ({ c, score: distributionScore(c) }))
    .sort((a, b) => b.score - a.score)
    .map((x) => x.c);
}

function evenness(cat: CategoricalBreakdown): number {
  const total = cat.categories.reduce((n, c) => n + c.count, 0);
  if (total === 0 || cat.categories.length < 2) return 0;
  let h = 0;
  for (const c of cat.categories) {
    const p = c.count / total;
    if (p > 0) h -= p * Math.log(p);
  }
  return h / Math.log(cat.categories.length);
}

/** Groups that split the data into several sizeable parts come first; yes/no flags are charted separately. */
export function rankCategories(breakdowns: CategoricalBreakdown[], flagNames: Set<string>): CategoricalBreakdown[] {
  return breakdowns
    .filter((c) => c.categories.length >= 2 && !flagNames.has(c.variable))
    .map((c) => ({ c, score: evenness(c) * Math.log2(c.categories.length + 1) }))
    .sort((a, b) => b.score - a.score)
    .map((x) => x.c);
}

/** Columns with one value on every row. They carry no information for comparisons. */
export function constantColumns(insights: DatasetInsightBundle): string[] {
  const out = insights.continuousSummaries.filter((c) => c.n > 0 && c.sd === 0).map((c) => c.variable);
  for (const cat of insights.categoricalBreakdowns) {
    if (cat.categories.length === 1) out.push(cat.variable);
  }
  return out;
}

export type SectionId =
  | "quality"
  | "checks"
  | "relationships"
  | "patterns"
  | "groups"
  | "flags"
  | "structure"
  | "unusual"
  | "distributions"
  | "categories"
  | "profile"
  | "summary-table";

export interface InsightPlan {
  grain: Grain;
  flags: FlagRate[];
  distributions: ContinuousSummary[];
  categories: CategoricalBreakdown[];
  constants: string[];
  /** Page sections in the order they are most useful for this dataset. */
  sections: SectionId[];
  /** Data quality problems come first when there are any; otherwise the patterns do. */
  leadWithQuality: boolean;
  headline: string;
}

export function buildInsightPlan(dataset: Dataset, insights: DatasetInsightBundle, hasPatterns: boolean): InsightPlan {
  const grain = describeGrain(dataset);
  const flags = flagRates(insights);
  const flagNames = new Set(flags.map((f) => f.variable));
  const distributions = rankDistributions(insights.continuousSummaries);
  const categories = rankCategories(insights.categoricalBreakdowns, flagNames);
  const constants = constantColumns(insights);
  const heavyGaps = insights.missingness.some((m) => m.missingPct >= 25);
  const leadWithQuality = heavyGaps || insights.overview.completenessPct < 90 || grain.rows < 30;

  const mix: string[] = [];
  if (insights.overview.continuousCount) mix.push(`${insights.overview.continuousCount} numeric`);
  if (insights.overview.categoricalCount) mix.push(`${insights.overview.categoricalCount} categorical`);
  const plan: InsightPlan = {
    grain,
    flags,
    distributions,
    categories,
    constants,
    sections: [],
    leadWithQuality,
    headline: `${grain.sentence} ${mix.length ? `Variables: ${mix.join(", ")}.` : ""}`.trim(),
  };
  plan.sections = orderSections(plan, insights, null, hasPatterns);
  return plan;
}

/** Which page sections exist for this dataset, most useful first. Extras add the deeper sections. */
export function orderSections(
  plan: InsightPlan,
  insights: DatasetInsightBundle,
  extras: InsightExtras | null,
  hasPatterns: boolean,
): SectionId[] {
  const present: SectionId[] = [];
  if (insights.topCorrelations.length > 0) present.push("relationships");
  if (hasPatterns) present.push("patterns");
  if (extras && (extras.groupEffects.length > 0 || extras.associations.length > 0)) present.push("groups");
  if (plan.flags.length >= 2) present.push("flags");
  if (extras && extras.entityRows) present.push("structure");
  if (extras && (extras.outliers.length > 0 || extras.skewed.length > 0)) present.push("unusual");
  if (plan.distributions.length > 0) present.push("distributions");
  if (plan.categories.length > 0) present.push("categories");
  const quality: SectionId[] = extras && extras.checks.length > 0 ? ["quality", "checks"] : ["quality"];
  const early: SectionId[] = ["patterns", "groups", "flags", "structure"];
  const order: SectionId[] = plan.leadWithQuality
    ? [...quality, ...present]
    : [...present.filter((s) => early.includes(s)), ...quality, ...present.filter((s) => !early.includes(s))];
  if (extras) order.push("profile");
  if (insights.continuousSummaries.length > 0) order.push("summary-table");
  return order;
}

/** Findings that depend on how the data is laid out; merged with the generic ones. */
export function planFindings(plan: InsightPlan, insights: DatasetInsightBundle): Finding[] {
  const out: Finding[] = [];
  const { grain } = plan;
  if (grain.repeated && grain.entities && grain.entities > 1) {
    out.push({
      id: "repeated-rows",
      tone: "note",
      section: "quality",
      text: `Rows repeat per ${grain.entityPlural.replace(/s$/, "")}: ${grain.entities.toLocaleString("en-US")} ${grain.entityPlural} share ${grain.rows.toLocaleString("en-US")} rows. Counts of rows are not counts of ${grain.entityPlural}.`,
    });
  }
  if (plan.constants.length > 0) {
    out.push({
      id: "constant-columns",
      tone: "note",
      section: "quality",
      text: `${plan.constants.length} ${plan.constants.length === 1 ? "variable has" : "variables have"} the same value on every row (${plan.constants
        .slice(0, 3)
        .map(readable)
        .join(", ")}${plan.constants.length > 3 ? ", …" : ""}), so ${plan.constants.length === 1 ? "it" : "they"} can't separate groups.`,
    });
  }
  const rare = plan.flags.filter((f) => f.n >= 100 && f.ratePct > 0 && f.ratePct < 2);
  if (rare.length > 0) {
    const f = rare[0]!;
    out.push({
      id: "rare-flag",
      tone: "attention",
      section: "quality",
      text: `${readable(f.variable)} is "yes" for only ${fmtNum(f.ratePct, 2)}% of ${grain.unit}. Group comparisons on it rest on few cases.`,
    });
  }
  const spread = insights.continuousSummaries.find(
    (c) => c.n >= 30 && c.sd > 0 && (c.max - c.mean) / c.sd > 8 && !isFlagSummary(c),
  );
  if (spread) {
    out.push({
      id: "extreme-value",
      tone: "attention",
      section: "distributions",
      text: `${readable(spread.variable)} has a maximum of ${fmtNum(spread.max, 1)}, far above its typical range (mean ${fmtNum(spread.mean, 1)}, SD ${fmtNum(spread.sd, 1)}). Check for a data-entry error.`,
    });
  }
  return out;
}

/** Findings drawn from the deeper analyses: group differences, associations and data checks. */
export function extrasFindings(extras: InsightExtras, plan: InsightPlan): Finding[] {
  const out: Finding[] = [];
  const top = extras.groupEffects[0];
  if (top && top.eta2 >= 0.05) {
    const hi = [...top.levels].sort((a, b) => b.mean - a.mean);
    out.push({
      id: "group-effect",
      tone: "note",
      section: "groups",
      text: `${readable(top.measure)} differs most by ${readable(top.group)}: ${hi[0]!.level} averages ${fmtNum(hi[0]!.mean, 1)} and ${hi[hi.length - 1]!.level} ${fmtNum(hi[hi.length - 1]!.mean, 1)} (the group explains ${fmtNum(top.eta2 * 100, 0)}% of the variation).`,
    });
  }
  const assoc = extras.associations[0];
  if (assoc && assoc.v >= 0.3) {
    out.push({
      id: "association",
      tone: "note",
      section: "groups",
      text: `${readable(assoc.a)} and ${readable(assoc.b)} are closely linked (strength ${fmtNum(assoc.v, 2)} out of 1). Knowing one tells you a lot about the other.`,
    });
  }
  const dup = extras.checks.find((c) => c.id === "duplicates");
  if (dup) out.push({ id: "duplicates", tone: dup.severity, section: "quality", text: `${dup.title}. ${dup.detail}` });
  const labels = extras.checks.find((c) => c.id === "labels");
  if (labels) out.push({ id: "labels", tone: "attention", section: "quality", text: `${labels.title}: ${labels.columns.slice(0, 3).map(readable).join(", ")}. ${labels.detail}` });
  const heavy = extras.outliers.find((o) => o.pct >= 5);
  if (heavy) out.push({ id: "outlier-heavy", tone: "attention", section: "unusual", text: `${readable(heavy.variable)} has ${fmtNum(heavy.pct, 1)}% unusual values (outside ${fmtNum(heavy.low, 1)} to ${fmtNum(heavy.high, 1)}).` });
  if (plan.grain.repeated && extras.entityRows) {
    const e = extras.entityRows;
    if (e.max > e.median * 5 && e.max >= 10) {
      out.push({ id: "uneven-rows", tone: "note", section: "structure", text: `${plan.grain.entityPlural} contribute very different numbers of rows: median ${fmtNum(e.median, 0)}, up to ${fmtNum(e.max, 0)}. A few long-running ${plan.grain.entityPlural} can dominate row-level averages.` });
    }
  }
  return out;
}
