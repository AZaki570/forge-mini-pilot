import type { DatasetInsightBundle } from "./datasetInsights";
import { fmtNum } from "./stats";

export type FindingTone = "attention" | "note";

export interface Finding {
  id: string;
  tone: FindingTone;
  text: string;
  /** Section id on the Insights page that shows the evidence. */
  section: "quality" | "relationships" | "distributions" | "categories" | "groups" | "structure" | "unusual";
}

const pct = (n: number, digits = 0) => `${fmtNum(n, digits)}%`;
const list = (items: string[]) =>
  items.length <= 1
    ? (items[0] ?? "")
    : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
const readable = (v: string) => v.replace(/_/g, " ");

/**
 * Plain-language observations computed from the profile. Deterministic: every
 * sentence is a threshold check on numbers already shown in the charts, so
 * nothing here is generated or inferred beyond what the data says.
 */
export function buildFindings(insights: DatasetInsightBundle): Finding[] {
  const out: Finding[] = [];
  const { overview } = insights;

  if (overview.rowCount > 0 && overview.rowCount < 30) {
    out.push({
      id: "small-n",
      tone: "attention",
      section: "quality",
      text: `Only ${overview.rowCount} records. Averages and correlations from a cohort this small can shift a lot with one patient.`,
    });
  }

  const heavy = insights.missingness.filter((m) => m.missingPct >= 25);
  if (heavy.length > 0) {
    out.push({
      id: "heavy-missing",
      tone: "attention",
      section: "quality",
      text: `${heavy.length} ${heavy.length === 1 ? "variable is" : "variables are"} missing 25% or more of values: ${list(
        heavy.slice(0, 3).map((m) => `${readable(m.variable)} (${pct(m.missingPct)})`),
      )}${heavy.length > 3 ? ` and ${heavy.length - 3} more` : ""}. Results that use them cover fewer patients.`,
    });
  } else if (overview.completenessPct >= 99) {
    out.push({
      id: "complete",
      tone: "note",
      section: "quality",
      text: `The data is almost fully filled in (${pct(overview.completenessPct, 1)} of cells have a value).`,
    });
  }

  const strongest = insights.topCorrelations[0];
  if (strongest && Math.abs(strongest.r) >= 0.5) {
    const together = strongest.r > 0;
    out.push({
      id: "top-correlation",
      tone: "note",
      section: "relationships",
      text: `${readable(strongest.varA)} and ${readable(strongest.varB)} ${
        together ? "rise and fall together" : "move in opposite directions"
      } (r = ${fmtNum(strongest.r, 2)}). That shows a link, not a cause.`,
    });
  }

  const skewed = insights.continuousSummaries.filter(
    (c) =>
      c.n >= 30 &&
      c.sd > 0 &&
      !(c.min === 0 && c.max === 1) && // yes/no flags have no meaningful skew
      Math.abs(c.mean - c.median) / c.sd > 0.5,
  );
  if (skewed.length > 0) {
    const first = skewed[0]!;
    out.push({
      id: "skew",
      tone: "note",
      section: "distributions",
      text: `${readable(first.variable)} is lopsided: a few ${
        first.mean > first.median ? "high" : "low"
      } values pull the mean (${fmtNum(first.mean, 1)}) away from the median (${fmtNum(first.median, 1)}). Prefer the median when summarizing it.${
        skewed.length > 1 ? ` ${skewed.length - 1} other variable${skewed.length > 2 ? "s show" : " shows"} the same pattern.` : ""
      }`,
    });
  }

  const dominated = insights.categoricalBreakdowns.find(
    (c) => (c.categories[0]?.pct ?? 0) >= 80 && c.categories.length > 1,
  );
  if (dominated) {
    const top = dominated.categories[0]!;
    out.push({
      id: "dominant-category",
      tone: "attention",
      section: "categories",
      text: `${readable(dominated.variable)} is ${pct(top.pct)} "${top.value}". Comparisons across its other groups rest on very few patients.`,
    });
  }

  // Attention items first, then notes; cap so the list stays scannable.
  return [...out.filter((f) => f.tone === "attention"), ...out.filter((f) => f.tone === "note")].slice(0, 5);
}
