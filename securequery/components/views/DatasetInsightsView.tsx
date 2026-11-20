"use client";

import { useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { HeavyGate } from "@/components/HeavyGate";
import { InsightChart } from "@/components/InsightChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { scatterSample } from "@/lib/datasetInsights";
import {
  categoryOption,
  correlationBarsOption,
  correlationHeatmapOption,
  histogramOption,
  prevalenceOption,
  rankedBarsOption,
  scatterOption,
  typeMixOption,
} from "@/lib/insightsCharts";
import { getInsightPage } from "@/lib/insightBundle";
import type { SectionId } from "@/lib/insightPlan";
import type { Finding } from "@/lib/insightFindings";
import type { Dataset } from "@/lib/types";
import { fmtNum } from "@/lib/stats";
import { shortName } from "@/lib/axisLabel";
import { basisLabel } from "@/lib/patientLevel";

function fileStem(name: string): string {
  return name.replace(/\.csv$/i, "").replace(/\s*\(\d+\)$/, "");
}

const SECTION_LABELS: Record<SectionId, string> = {
  quality: "Data quality",
  checks: "Data checks",
  groups: "Group differences",
  structure: "Row structure",
  unusual: "Unusual values",
  profile: "Column profile",
  relationships: "Relationships",
  patterns: "Patterns",
  flags: "Yes / no rates",
  distributions: "Distributions",
  categories: "Categories",
  "summary-table": "Summary table",
};

const prepareInsights = (d: Dataset) => {
  getInsightPage(d);
};

/** Keyed by dataset id so per-dataset UI state (selected pair, expanded lists) resets on switch. */
export function DatasetInsightsView() {
  const { activeDataset } = useDataset();
  if (!activeDataset) {
    return <NoDatasetPlaceholder title="Mount a cohort to view dataset insights" />;
  }
  return (
    <HeavyGate
      key={activeDataset.id}
      name="insight-page"
      dataset={activeDataset}
      prepare={prepareInsights}
      title="Building dataset insights"
    >
      <InsightsBody dataset={activeDataset} />
    </HeavyGate>
  );
}

function InsightsBody({ dataset: activeDataset }: { dataset: Dataset }) {
  const [scatterPairIdx, setScatterPairIdx] = useState(0);
  const [showAllHistograms, setShowAllHistograms] = useState(false);
  const [showAllAuto, setShowAllAuto] = useState(false);
  const [moreHeat, setMoreHeat] = useState(false);
  const [morePairs, setMorePairs] = useState(false);
  const [showAllGaps, setShowAllGaps] = useState(false);
  const [effectIdx, setEffectIdx] = useState(0);
  const [profileQuery, setProfileQuery] = useState("");
  const [showAllProfile, setShowAllProfile] = useState(false);

  const { insights, autoCharts, matrix, matrixMore, findings, plan, extras } = getInsightPage(activeDataset);
  const { overview } = insights;
  const unit = plan.grain.unit;
  const per = (basis: "patients" | "days" | undefined) => basisLabel(basis, plan.grain);
  const patientsTotal = plan.grain.entities ?? overview.rowCount;
  const pairList = morePairs && insights.moreCorrelations ? insights.moreCorrelations : insights.topCorrelations;
  const canShowMorePairs = (insights.moreCorrelations?.length ?? 0) > insights.topCorrelations.length;
  const heat = moreHeat && matrixMore ? matrixMore : matrix;
  const pair = pairList[scatterPairIdx] ?? pairList[0];
  const scatterData = pair ? scatterSample(activeDataset, pair.varA, pair.varB) : [];
  const missingRows = insights.missingness.filter((r) => r.missingPct > 0);
  const jump = (id: string) =>
    document.getElementById(`insight-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const histograms = showAllHistograms ? plan.distributions : plan.distributions.slice(0, 6);

  const effect = extras.groupEffects[Math.min(effectIdx, Math.max(extras.groupEffects.length - 1, 0))];
  const profileRows = extras.profile.filter((p) => p.name.toLowerCase().includes(profileQuery.trim().toLowerCase()));
  const pct = (v: number) => `${fmtNum(v, 1)}%`;

  const sections: Record<SectionId, ReactNode> = {
    quality: (
      <>
        <div id="insight-quality" className="scroll-mt-14" />
        <SectionTitle title="Data quality" />
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-3">
          <div className="lg:col-span-2">
            <ChartCard
              title={missingRows.length > 0 ? `${missingRows.length} of ${overview.columnCount} variables ${missingRows.length === 1 ? "has" : "have"} gaps` : "No missing values"}
              subtitle={
                missingRows.length > 0
                  ? plan.grain.repeated
                    ? `Share with no recorded value, biggest gaps first. Patient-level variables are counted per ${plan.grain.entityPlural.replace(/s$/, "")}, daily ones per ICU day.`
                    : `Share of ${unit} with no recorded value, biggest gaps first.`
                  : undefined
              }
            >
              {missingRows.length === 0 ? (
                <p className="flex min-h-[160px] items-center text-[14px] text-[#3d3a45]">
                  No blank cells in any of the {overview.columnCount} variables.
                </p>
              ) : (
                <GapList
                  rows={missingRows}
                  total={(basis) => (basis === "patients" ? patientsTotal : overview.rowCount)}
                  unitOf={per}
                  expanded={showAllGaps}
                  onToggle={() => setShowAllGaps((v) => !v)}
                />
              )}
            </ChartCard>
          </div>
          <ChartCard title="What kinds of variables" subtitle="Numeric variables hold measurements. Categorical ones hold groups like sex or race.">
            <InsightChart
              option={typeMixOption(insights.typeMix)}
              height={220}
              label="Donut chart of continuous versus categorical variables"
            />
          </ChartCard>
        </div>
      </>
    ),
    relationships: (
      <>
        <div id="insight-relationships" className="scroll-mt-14" />
        <SectionTitle title="Relationships" />
        <div className="insight-in mb-4 grid gap-4 lg:grid-cols-2">
          <ChartCard
            title="Which measurements move together?"
            subtitle="Each square compares two variables. Dark purple: they rise together. Blue: one rises as the other falls. White: no clear link."
          >
            <InsightChart option={correlationHeatmapOption(heat)} height={heat.variables.length > 8 ? 460 : 340} label="Heatmap of pairwise correlations" />
            {matrixMore && (
              <button
                type="button"
                onClick={() => setMoreHeat((v) => !v)}
                className="mt-2 text-[13px] font-semibold text-[#4e2a84] hover:underline"
              >
                {moreHeat ? "Show fewer variables" : `Show more variables (${matrixMore.variables.length})`}
              </button>
            )}
          </ChartCard>
          <ChartCard
            title="The strongest links"
            subtitle="Bars show correlation (r) from -1 to +1. Further from zero means a tighter link. A link does not mean one causes the other."
          >
            <InsightChart option={correlationBarsOption(insights.topCorrelations)} height={340} label="Bar chart of the strongest correlations" />
          </ChartCard>
        </div>
        <div className="mb-8">
          <ChartCard
            title="See one link up close"
            subtitle={
              pair
                ? `Each dot is one row${activeDataset.rows.length > 200 ? " (a spread-out sample of 200)" : ""}. The dashed line is the overall trend between ${pair.varA} and ${pair.varB} (r = ${fmtNum(pair.r, 2)}).`
                : undefined
            }
            action={
              pairList.length > 1 ? (
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <select
                    aria-label="Variable pair to plot"
                    value={Math.min(scatterPairIdx, pairList.length - 1)}
                    onChange={(e) => setScatterPairIdx(Number(e.target.value))}
                    className="w-56 max-w-full truncate rounded-lg border border-[#e6e4eb] bg-white px-2 py-1.5 text-[13px]"
                  >
                    {pairList.map((p, i) => (
                      <option key={`${p.varA}-${p.varB}`} value={i} title={`${p.varA} / ${p.varB}`}>
                        {shortName(p.varA, 14)} / {shortName(p.varB, 14)}
                      </option>
                    ))}
                  </select>
                  {canShowMorePairs && (
                    <button
                      type="button"
                      onClick={() => setMorePairs((v) => !v)}
                      className="text-[13px] font-semibold text-[#4e2a84] hover:underline"
                    >
                      {morePairs ? "Show fewer pairs" : `Show more pairs (${insights.moreCorrelations!.length})`}
                    </button>
                  )}
                </div>
              ) : null
            }
          >
            {pair && scatterData.length >= 5 ? (
              <InsightChart
                option={scatterOption(scatterData, pair.varA, pair.varB)}
                height={320}
                label={`Scatter plot of ${pair.varA} against ${pair.varB}`}
              />
            ) : (
              <EmptyChart message="Need at least five rows where both columns have values." />
            )}
          </ChartCard>
        </div>
      </>
    ),
    patterns: (
      <>
        <div id="insight-patterns" className="scroll-mt-14" />
        <div className="mb-3 flex items-baseline justify-between gap-3">
          <SectionTitle title="Patterns worth a look" count={autoCharts.length} />
          {autoCharts.length > 4 && (
            <button
              type="button"
              onClick={() => setShowAllAuto((v) => !v)}
              className="mb-3 text-[13px] font-semibold text-[#4e2a84] hover:underline"
            >
              {showAllAuto ? "Show fewer" : `Show all ${autoCharts.length}`}
            </button>
          )}
        </div>
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Charts picked from the column types in this dataset and ranked by how big the pattern is. They compare groups, show how often an outcome happens, and track activity over time.
        </p>
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-2">
          {(showAllAuto ? autoCharts : autoCharts.slice(0, 4)).map((spec) => (
            <ChartCard key={spec.id} title={spec.title}>
              <InsightChart option={spec.option} height={spec.height} label={`${spec.title} ${spec.takeaway}`} />
              <p className="mt-3 text-[14px] leading-relaxed text-[#1c1a22]">{spec.takeaway}</p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-[#6b6875]">{spec.howToRead}</p>
            </ChartCard>
          ))}
        </div>
      </>
    ),
    flags: (
      <>
        <div id="insight-flags" className="scroll-mt-14" />
        <SectionTitle title="Yes / no rates" count={plan.flags.length} />
        <div className="insight-in mb-8">
          <ChartCard
            title="How often each yes / no variable is yes"
            subtitle={plan.grain.repeated ? `Share where the variable is yes (or 1): per ${plan.grain.entityPlural.replace(/s$/, "")} for patient-level flags such as an outcome, per ICU day for daily ones such as ventilation. Rare events show as short bars.` : `Share of ${unit} where the variable is yes (or 1). Rare events show as short bars.`}
          >
            <InsightChart
              option={prevalenceOption(plan.flags)}
              height={Math.max(120, Math.min(12, plan.flags.length) * 30 + 16)}
              label="Bar chart of the yes rate for each yes/no variable"
            />
          </ChartCard>
        </div>
      </>
    ),
    distributions: (
      <>
        <div id="insight-distributions" className="scroll-mt-14" />
        <div className="mb-3 flex items-baseline justify-between gap-3">
          <SectionTitle title="Distributions" count={plan.distributions.length} />
          {plan.distributions.length > 6 && (
            <button
              type="button"
              onClick={() => setShowAllHistograms((v) => !v)}
              className="mb-3 text-[13px] font-semibold text-[#4e2a84] hover:underline"
            >
              {showAllHistograms ? "Show fewer" : `Show all ${plan.distributions.length}`}
            </button>
          )}
        </div>
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          {plan.grain.repeated
            ? `How values spread across each measurement. Patient-level variables such as age are counted once per ${plan.grain.entityPlural.replace(/s$/, "")}; daily measurements are counted per ICU day. Taller bars mean more in that range. The dark bar holds the median.`
            : `How ${unit} spread across each measurement. Taller bars mean more ${unit} in that range. The dark bar holds the median.`}
          {plan.distributions.length > 6 && !showAllHistograms ? " The most uneven or incomplete variables come first." : ""}
        </p>
        <div className="insight-in mb-8 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {histograms.map((c) => (
            <ChartCard
              key={c.variable}
              title={c.variable}
              subtitle={`n ${c.n.toLocaleString("en-US")} ${per(c.basis)}, mean ${fmtNum(c.mean, 1)}, median ${fmtNum(c.median, 1)}, SD ${fmtNum(c.sd, 1)}${c.missingPct > 0 ? `, ${fmtNum(c.missingPct, 1)}% missing` : ""}`}
            >
              <InsightChart option={histogramOption(c)} height={170} label={`Histogram of ${c.variable}`} />
            </ChartCard>
          ))}
        </div>
      </>
    ),
    categories: (
      <>
        <div id="insight-categories" className="scroll-mt-14" />
        <SectionTitle title="Categories" count={plan.categories.length} />
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          How many {plan.grain.repeated ? `${plan.grain.entityPlural} (for patient-level variables) or ICU days (for daily ones)` : unit} fall into each group. Labels show the count and share. Variables that split the data most evenly come first.
        </p>
        <div className="insight-in mb-8 grid gap-4 md:grid-cols-2">
          {plan.categories.map((cat) => (
            <ChartCard key={cat.variable} title={cat.variable} subtitle={`${cat.label}, n ${cat.total.toLocaleString("en-US")} ${per(cat.basis)}`}>
              <InsightChart
                option={categoryOption(cat)}
                height={Math.max(110, cat.categories.length * 32 + 16)}
                label={`Bar chart of ${cat.variable} categories`}
              />
            </ChartCard>
          ))}
        </div>
      </>
    ),
    checks: (
      <>
        <div id="insight-checks" className="scroll-mt-14" />
        <SectionTitle title="Data checks" count={extras.checks.length} />
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Automatic checks on this file. Each one only appears when the data triggers it.
        </p>
        <ul className="insight-in mb-8 divide-y divide-[#eeebf3] rounded-lg border border-[#e6e4eb] bg-white">
          {extras.checks.map((c) => (
            <li key={c.id} className="flex items-start gap-3 px-4 py-3">
              <span aria-hidden className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${c.severity === "attention" ? "bg-[#d97706]" : "bg-[#4e2a84]"}`} />
              <div className="min-w-0 flex-1">
                <p className="text-[14px] font-semibold text-[#1c1a22]">
                  <span className="sr-only">{c.severity === "attention" ? "Worth checking: " : "Note: "}</span>
                  {c.title}
                </p>
                <p className="mt-0.5 text-[13px] leading-relaxed text-[#55525e]">{c.detail}</p>
                {c.columns.length > 0 && (
                  <p className="mt-1.5 flex flex-wrap gap-1.5">
                    {c.columns.slice(0, 8).map((n) => (
                      <code key={n} title={n} className="rounded bg-[#f1ecf8] px-1.5 py-0.5 text-[12px] text-[#3d2a63]">
                        {shortName(n, 26)}
                      </code>
                    ))}
                    {c.columns.length > 8 && <span className="text-[12px] text-[#6b6875]">and {c.columns.length - 8} more</span>}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ul>
      </>
    ),
    groups: (
      <>
        <div id="insight-groups" className="scroll-mt-14" />
        <SectionTitle title="Group differences" />
        {extras.sampledRows && (
          <p className="mb-2 text-[12px] text-[#6b6875]">Calculated on an evenly spread sample of {extras.sampledRows.toLocaleString("en-US")} rows.</p>
        )}
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Which groups (categories and yes/no variables) separate the measurements most, and which groups travel together. Differences are descriptive, not proof of cause.
        </p>
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-2">
          {extras.groupEffects.length > 0 && effect && (
            <>
              <ChartCard
                title="Which groups change a measurement most?"
                subtitle="Bar = share of the measurement's variation explained by the group (0% none, 100% all). Pick a comparison on the right to see the group averages."
              >
                <InsightChart
                  option={rankedBarsOption(
                    extras.groupEffects.map((e) => ({
                      label: `${e.measure} by ${e.group}`,
                      value: Math.round(e.eta2 * 1000) / 10,
                      tip: `${e.measure} by ${e.group}<br/>${pct(e.eta2 * 100)} of variation explained`,
                    })),
                    { min: 0, max: 100, format: (v) => `${fmtNum(v, 1)}%`, labelChars: 30 },
                  )}
                  height={Math.max(150, extras.groupEffects.length * 32 + 16)}
                  label="Bar chart of how much each group explains each measurement"
                />
              </ChartCard>
              <ChartCard
                title={`${shortName(effect.measure, 28)} by ${shortName(effect.group, 24)}`}
                subtitle={`Average in each group (n shown on hover), counted ${effect.basis === "patients" ? `per ${plan.grain.entityPlural.replace(/s$/, "")}` : effect.basis === "days" ? "per ICU day" : "per row"}. The group explains ${pct(effect.eta2 * 100)} of the variation.`}
                action={
                  extras.groupEffects.length > 1 ? (
                    <select
                      aria-label="Group comparison to show"
                      value={Math.min(effectIdx, extras.groupEffects.length - 1)}
                      onChange={(e) => setEffectIdx(Number(e.target.value))}
                      className="w-52 max-w-full truncate rounded-lg border border-[#e6e4eb] bg-white px-2 py-1.5 text-[13px]"
                    >
                      {extras.groupEffects.map((e, i) => (
                        <option key={`${e.group}-${e.measure}`} value={i} title={`${e.measure} by ${e.group}`}>
                          {shortName(e.measure, 14)} by {shortName(e.group, 14)}
                        </option>
                      ))}
                    </select>
                  ) : null
                }
              >
                <InsightChart
                  option={rankedBarsOption(
                    effect.levels.map((l) => ({
                      label: l.level,
                      value: Math.round(l.mean * 100) / 100,
                      tip: `${l.level}<br/>average ${fmtNum(l.mean, 2)} (n ${l.n.toLocaleString("en-US")})`,
                    })),
                    { format: (v) => fmtNum(v, 1) },
                  )}
                  height={Math.max(150, effect.levels.length * 32 + 16)}
                  label={`Average ${effect.measure} in each ${effect.group} group`}
                />
              </ChartCard>
            </>
          )}
          {extras.associations.length > 0 && (
            <div className="lg:col-span-2">
              <ChartCard
                title="Which groups go together?"
                subtitle="Strength of the link between two categorical or yes/no variables, from 0 (unrelated) to 1 (one decides the other)."
              >
                <InsightChart
                  option={rankedBarsOption(
                    extras.associations.map((a) => ({
                      label: `${a.a} / ${a.b}`,
                      value: Math.round(a.v * 100) / 100,
                      tip: `${a.a} / ${a.b}<br/>strength ${fmtNum(a.v, 2)} (n ${a.n.toLocaleString("en-US")})`,
                    })),
                    { min: 0, max: 1, labelChars: 34 },
                  )}
                  height={Math.max(130, extras.associations.length * 32 + 16)}
                  label="Bar chart of associations between categorical variables"
                />
              </ChartCard>
            </div>
          )}
        </div>
      </>
    ),
    structure: extras.entityRows ? (
      <>
        <div id="insight-structure" className="scroll-mt-14" />
        <SectionTitle title="Row structure" />
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Each {plan.grain.entityPlural.replace(/s$/, "")} has several rows. These charts show how many, and which variables stay fixed versus change from row to row.
        </p>
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-2">
          <ChartCard
            title={`Rows per ${plan.grain.entityPlural.replace(/s$/, "")}`}
            subtitle={`Median ${fmtNum(extras.entityRows.median, 0)}, from ${fmtNum(extras.entityRows.min, 0)} to ${fmtNum(extras.entityRows.max, 0)} rows.`}
          >
            <InsightChart
              option={histogramOption({ histogram: extras.entityRows.histogram })}
              height={200}
              label={`Histogram of rows per ${plan.grain.entityPlural}`}
            />
          </ChartCard>
          <ChartCard
            title="Fixed or changing?"
            subtitle={`Share of ${plan.grain.entityPlural} whose value changes between their rows. Near 0% is a fixed attribute; near 100% is measured repeatedly.`}
          >
            <InsightChart
              option={rankedBarsOption(
                extras.variation.slice(0, 12).map((v) => ({
                  label: v.variable,
                  value: Math.round(v.changingPct * 10) / 10,
                  color: v.changingPct < 5 ? "#a9a5b3" : undefined,
                  tip: `${v.variable}<br/>changes for ${pct(v.changingPct)} of ${plan.grain.entityPlural}`,
                })),
                { min: 0, max: 100, format: (v) => `${fmtNum(v, 0)}%` },
              )}
              height={Math.max(150, Math.min(12, extras.variation.length) * 30 + 16)}
              label="Bar chart of how often each variable changes within a patient"
            />
            {extras.variation.filter((v) => v.changingPct < 5).length > 0 && (
              <p className="mt-2 text-[13px] text-[#55525e]">
                {extras.variation.filter((v) => v.changingPct < 5).length} variables stay fixed within a {plan.grain.entityPlural.replace(/s$/, "")}.
              </p>
            )}
          </ChartCard>
        </div>
      </>
    ) : null,
    unusual: (
      <>
        <div id="insight-unusual" className="scroll-mt-14" />
        <SectionTitle title="Unusual values" />
        {extras.sampledRows && (
          <p className="mb-2 text-[12px] text-[#6b6875]">Calculated on an evenly spread sample of {extras.sampledRows.toLocaleString("en-US")} rows.</p>
        )}
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Values far outside the typical range, and variables whose values bunch up on one side. Neither is wrong by itself; both change what an average means.
        </p>
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-2">
          {extras.outliers.length > 0 && (
            <ChartCard
              title="Variables with the most outliers"
              subtitle={`Share of values beyond 1.5 times the middle-half spread (IQR) from the quartiles, among ${unit}.`}
            >
              <InsightChart
                option={rankedBarsOption(
                  extras.outliers.map((o) => ({
                    label: o.variable,
                    value: Math.round(o.pct * 10) / 10,
                    color: o.pct >= 5 ? "#d97706" : undefined,
                    tip: `${o.variable}<br/>${o.count.toLocaleString("en-US")} values (${pct(o.pct)}) outside ${fmtNum(o.low, 1)} to ${fmtNum(o.high, 1)}`,
                  })),
                  { min: 0, format: (v) => `${fmtNum(v, 1)}%` },
                )}
                height={Math.max(150, extras.outliers.length * 30 + 16)}
                label="Bar chart of the share of outliers in each variable"
              />
            </ChartCard>
          )}
          {extras.skewed.length > 0 && (
            <ChartCard
              title="Lopsided variables"
              subtitle="Skew: right of zero means a long tail of high values, left means a tail of low values. Beyond ±1 is clearly lopsided; use medians there."
            >
              <InsightChart
                option={rankedBarsOption(
                  extras.skewed.map((s) => ({
                    label: s.variable,
                    value: Math.round(s.skew * 100) / 100,
                    color: s.skew >= 0 ? "#2a78d6" : "#eb6834",
                    tip: `${s.variable}<br/>skew ${fmtNum(s.skew, 2)}`,
                  })),
                  { format: (v) => fmtNum(v, 1) },
                )}
                height={Math.max(150, extras.skewed.length * 30 + 16)}
                label="Bar chart of skew for each lopsided variable"
              />
            </ChartCard>
          )}
        </div>
      </>
    ),
    profile: (
      <>
        <div id="insight-profile" className="scroll-mt-14" />
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-3">
          <SectionTitle title="Column profile" count={extras.profile.length} />
          <input
            type="search"
            aria-label="Filter columns by name"
            placeholder="Filter columns"
            value={profileQuery}
            onChange={(e) => setProfileQuery(e.target.value)}
            className="mb-3 h-8 w-48 rounded-lg border border-[#e6e4eb] bg-white px-2.5 text-[13px]"
          />
        </div>
        <div className="mb-8 overflow-x-auto rounded-lg border border-[#e6e4eb] bg-white">
          <table className="w-full min-w-[640px] text-left text-[13px]">
            <thead className="bg-[#f7f6fa]">
              <tr className="text-[12px] text-[#55525e]">
                <th scope="col" className="px-4 py-2.5 font-semibold">Column</th>
                <th scope="col" className="px-3 py-2.5 font-semibold">Type</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Distinct</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Missing</th>
                <th scope="col" className="px-3 py-2.5 font-semibold">Examples</th>
                <th scope="col" className="px-3 py-2.5 font-semibold">Flags</th>
              </tr>
            </thead>
            <tbody>
              {(showAllProfile || profileQuery ? profileRows : profileRows.slice(0, 20)).map((p) => (
                <tr key={p.name} className="border-t border-[#eeebf3] align-top even:bg-[#f7f6fa]">
                  <td className="max-w-[240px] truncate px-4 py-2 text-[#1c1a22]" title={p.name}>{p.name}</td>
                  <td className="px-3 py-2 text-[#55525e]">{p.kind === "continuous" ? "Number" : "Category"}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{p.distinct.toLocaleString("en-US")}{p.distinctCapped ? "+" : ""}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{p.missingPct > 0 ? pct(p.missingPct) : <span className="text-[#a9a5b3]">0%</span>}</td>
                  <td className="max-w-[220px] truncate px-3 py-2 text-[#55525e]" title={p.examples.join(", ")}>{p.examples.join(", ") || "—"}</td>
                  <td className="px-3 py-2">
                    <span className="flex flex-wrap gap-1">
                      {p.tags.map((t) => (
                        <span key={t} className="rounded-full bg-[#f1ecf8] px-2 py-0.5 text-[11px] font-semibold text-[#4e2a84]">{t}</span>
                      ))}
                    </span>
                  </td>
                </tr>
              ))}
              {profileRows.length === 0 && (
                <tr><td colSpan={6} className="px-4 py-4 text-center text-[#6b6875]">No column matches that name.</td></tr>
              )}
            </tbody>
          </table>
          {!profileQuery && profileRows.length > 20 && (
            <button type="button" onClick={() => setShowAllProfile((v) => !v)} className="w-full border-t border-[#eeebf3] px-4 py-2 text-left text-[13px] font-semibold text-[#4e2a84] hover:bg-[#f7f6fa]">
              {showAllProfile ? "Show fewer columns" : `Show all ${profileRows.length} columns`}
            </button>
          )}
        </div>
      </>
    ),
    "summary-table": (
      <>
        <div id="insight-summary-table" className="scroll-mt-14" />
        <SectionTitle title="Summary of all continuous columns" />
        <SummaryTable summaries={insights.continuousSummaries} />
      </>
    ),
  };

  return (
    <div className="h-full min-h-0 overflow-y-auto bg-[#f7f6fa]">
      <header className="border-b border-[#e6e4eb] bg-white px-6 pb-5 pt-6">
        <h2 className="text-[24px] font-semibold tracking-tight text-[#1c1a22]">
          {fileStem(activeDataset.fileName || activeDataset.name)}
        </h2>
        <p className="mt-1 text-[13px] text-[#6b6875]">
          {activeDataset.fileName}
          {activeDataset.dictionaryFileName ? ` with ${activeDataset.dictionaryFileName}` : ""}
        </p>
        <p className="mt-2 max-w-3xl text-[14px] leading-relaxed text-[#3d3a45]">{plan.headline}</p>
      </header>

      <div className="p-6">
        <section aria-labelledby="insight-summary" className="insight-in mb-8">
          <h3 id="insight-summary" className="mb-3 text-[16px] font-semibold text-[#1c1a22]">
            Dataset at a glance
          </h3>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
            <KpiCard label={plan.grain.repeated ? "ICU days (rows)" : "Rows"} value={overview.rowCount.toLocaleString("en-US")} />
            {plan.grain.entities !== null && plan.grain.repeated && (
              <KpiCard label={`Patients (distinct ${plan.grain.idColumn ?? "ids"})`} value={plan.grain.entities.toLocaleString("en-US")} />
            )}
            <KpiCard label="Variables" value={overview.columnCount.toLocaleString("en-US")} />
            {extras.dateRange && (
              <KpiCard label="Date range" value={`${extras.dateRange.days.toLocaleString("en-US")} days`} detail={`${extras.dateRange.from} to ${extras.dateRange.to}`} />
            )}
            {extras.duplicates.count > 0 && (
              <KpiCard label="Duplicate rows" value={extras.duplicates.count.toLocaleString("en-US")} detail={extras.duplicates.pct < 0.1 ? "under 0.1% of rows" : `${fmtNum(extras.duplicates.pct, 1)}% of rows`} />
            )}
            <KpiCard label="Completeness" value={`${fmtNum(overview.completenessPct, 1)}%`} />
            <KpiCard label="Continuous" value={overview.continuousCount.toLocaleString("en-US")} />
            <KpiCard label="Categorical" value={overview.categoricalCount.toLocaleString("en-US")} />
          </div>

          {insights.spotlightKpis.length > 0 && (
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
              {insights.spotlightKpis.map((kpi) => (
                <KpiCard key={kpi.label} label={kpi.label} value={kpi.value} detail={kpi.sub} />
              ))}
            </div>
          )}

          {findings.length > 0 && (
            <div className="mt-6">
              <h4 className="mb-2 text-[15px] font-semibold text-[#1c1a22]">What stands out</h4>
              <ul className="divide-y divide-[#eeebf3] rounded-lg border border-[#e6e4eb] bg-white">
                {findings.map((f) => (
                  <FindingRow key={f.id} finding={f} onJump={() => jump(f.section)} />
                ))}
              </ul>
            </div>
          )}

          <CompletenessStrip rows={insights.missingness} />
        </section>

        <nav aria-label="Sections on this page" className="sticky top-0 z-10 -mx-6 mb-6 flex flex-wrap gap-1.5 border-b border-[#e6e4eb] bg-[#f7f6fa]/95 px-6 py-2 backdrop-blur-sm">
          {plan.sections.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => jump(id)}
              className="rounded-md px-2.5 py-1 text-[13px] font-medium text-[#4e2a84] hover:bg-[#f1ecf8]"
            >
              {SECTION_LABELS[id]}
            </button>
          ))}
        </nav>

        {plan.sections.map((id) => (
          <div key={id}>{sections[id]}</div>
        ))}
      </div>
    </div>
  );
}

/** Variables with gaps as a ranked list: name, a bar for the share missing, and the count. */
function GapList({
  rows,
  total,
  unitOf,
  expanded,
  onToggle,
}: {
  rows: { variable: string; missing: number; missingPct: number; basis?: "patients" | "days" }[];
  total: (basis: "patients" | "days" | undefined) => number;
  unitOf: (basis: "patients" | "days" | undefined) => string;
  expanded: boolean;
  onToggle: () => void;
}) {
  const LIMIT = 8;
  const shown = expanded ? rows : rows.slice(0, LIMIT);
  return (
    <div>
      <ul className="divide-y divide-[#eeebf3]">
        {shown.map((r) => {
          const severe = r.missingPct >= 25;
          const warn = r.missingPct >= 5;
          return (
            <li key={r.variable} className="grid grid-cols-[minmax(0,1fr)_minmax(60px,120px)_auto] items-center gap-3 py-2">
              <span className="truncate text-[14px] text-[#1c1a22]" title={r.variable}>
                {r.variable}
              </span>
              <span aria-hidden className="h-2 overflow-hidden rounded-full bg-[#eeebf3]">
                <span
                  className="block h-full rounded-full"
                  style={{ width: `${Math.max(2, Math.min(100, r.missingPct))}%`, background: severe ? "#b91c1c" : warn ? "#d97706" : "#86b6ef" }}
                />
              </span>
              <span className="min-w-[120px] text-right text-[13px] tabular-nums text-[#55525e]">
                <span className={severe ? "font-semibold text-[#b91c1c]" : "font-semibold text-[#1c1a22]"}>{fmtNum(r.missingPct, 1)}%</span>
                {" · "}
                {r.missing.toLocaleString("en-US")} of {total(r.basis).toLocaleString("en-US")} {unitOf(r.basis)}
              </span>
            </li>
          );
        })}
      </ul>
      {rows.length > LIMIT && (
        <button type="button" onClick={onToggle} className="mt-2 text-[13px] font-semibold text-[#4e2a84] hover:underline">
          {expanded ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </div>
  );
}

function SummaryTable({ summaries }: { summaries: ReturnType<typeof getInsightPage>["insights"]["continuousSummaries"] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-[#e6e4eb] bg-white">
          <table className="w-full min-w-[640px] text-left text-[13px]">
            <thead className="bg-[#f7f6fa]">
              <tr className="text-[12px] text-[#55525e]">
                <th scope="col" className="px-4 py-2.5 font-semibold">Variable</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">n</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Missing %</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Mean</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">SD</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">P25</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Median</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">P75</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Min</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Max</th>
              </tr>
            </thead>
            <tbody>
              {summaries.map((c) => (
                <tr key={c.variable} className="border-t border-[#eeebf3] even:bg-[#f7f6fa]">
                  <td className="px-4 py-2 text-[#1c1a22]">{c.variable}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{c.n.toLocaleString("en-US")}{c.basis ? <span className="ml-1 text-[11px] text-[#6b6875]">{c.basis === "patients" ? "pts" : "days"}</span> : null}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {c.missingPct > 0 ? (
                      <span
                        className={`rounded-full px-2 py-0.5 text-[12px] font-semibold ${
                          c.missingPct >= 25
                            ? "bg-[#fde2e2] text-[#b91c1c]"
                            : "bg-[#fef3c7] text-[#92400e]"
                        }`}
                      >
                        {fmtNum(c.missingPct, 1)}%
                      </span>
                    ) : (
                      <span className="text-[#a9a5b3]">0%</span>
                    )}
                  </td>
                  {c.min === 0 && c.max === 1 && c.histogram.filter((bin) => bin.count > 0).length <= 2 ? (
                    <>
                      <td className="px-3 py-2 text-right tabular-nums">
                        <span className="rounded-full bg-[#f1ecf8] px-2 py-0.5 text-[12px] font-semibold text-[#4e2a84]">
                          {fmtNum(c.mean * 100, 1)}% yes
                        </span>
                      </td>
                      <td className="px-3 py-2 text-right text-[#a9a5b3]" colSpan={6}>
                        yes / no variable
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="px-3 py-2 text-right font-semibold tabular-nums">
                        {fmtNum(c.mean, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-[#55525e]">
                        {fmtNum(c.sd, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-[#55525e]">
                        {c.q1 === undefined ? "—" : fmtNum(c.q1, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {fmtNum(c.median, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-[#55525e]">
                        {c.q3 === undefined ? "—" : fmtNum(c.q3, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-[#55525e]">
                        {fmtNum(c.min, 1)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-[#55525e]">
                        {fmtNum(c.max, 1)}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
  );
}

function KpiCard({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-[#e6e4eb] bg-white px-4 py-3">
      <p className="truncate text-[12px] font-medium text-[#6b6875]">{label}</p>
      <p className="mt-1 text-[20px] font-semibold tracking-tight text-[#1c1a22]">{value}</p>
      {detail && <p className="mt-1 text-[12px] leading-snug text-[#6b6875]">{detail}</p>}
    </div>
  );
}

function SectionTitle({ title, count }: { title: string; count?: number }) {
  return (
    <div className="mb-3 flex items-baseline gap-2">
      <h3 className="text-[16px] font-semibold text-[#1c1a22]">{title}</h3>
      {count !== undefined && (
        <span className="text-[13px] text-[#6b6875]">({count})</span>
      )}
    </div>
  );
}

function ChartCard({
  title,
  subtitle,
  action,
  children,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-[#e6e4eb] bg-white p-4">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="text-[15px] font-semibold text-[#1c1a22]">{title}</h4>
          {subtitle && (
            <p className="text-[13px] text-[#6b6875]">{subtitle}</p>
          )}
        </div>
        {action}
      </div>
      {children}
    </div>
  );
}

function EmptyChart({ message }: { message: string }) {
  return (
    <div className="flex min-h-[120px] items-center justify-center rounded-lg border border-dashed border-[#e6e4eb] bg-[#f7f6fa] p-4 text-center text-[14px] text-[#6b6875]">
      {message}
    </div>
  );
}

function FindingRow({ finding, onJump }: { finding: Finding; onJump: () => void }) {
  const attention = finding.tone === "attention";
  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <span
        aria-hidden
        className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${attention ? "bg-[#d97706]" : "bg-[#4e2a84]"}`}
      />
      <p className="min-w-0 flex-1 text-[14px] leading-relaxed text-[#1c1a22]">
        <span className="sr-only">{attention ? "Worth checking: " : "Note: "}</span>
        {finding.text}
      </p>
      <button
        type="button"
        onClick={onJump}
        className="shrink-0 text-[13px] font-semibold text-[#4e2a84] hover:underline"
      >
        See chart
      </button>
    </li>
  );
}

/** One square per variable, worst gaps first, so the shape of the problem reads at a glance. */
function CompletenessStrip({
  rows,
}: {
  rows: { variable: string; missingPct: number }[];
}) {
  const sorted = [...rows].sort((a, b) => b.missingPct - a.missingPct);
  const tone = (p: number) =>
    p >= 25 ? "#b91c1c" : p >= 5 ? "#d97706" : p > 0 ? "#86b6ef" : "#2a78d6";
  return (
    <figure className="mt-5">
      <figcaption className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="text-[14px] font-semibold text-[#1c1a22]">Every variable at a glance</span>
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-[#55525e]">
          {[
            ["#2a78d6", "Complete"],
            ["#86b6ef", "Under 5% missing"],
            ["#d97706", "5 to 25%"],
            ["#b91c1c", "25% or more"],
          ].map(([c, label]) => (
            <span key={label} className="inline-flex items-center gap-1.5">
              <span aria-hidden className="h-2.5 w-2.5 rounded-sm" style={{ background: c }} />
              {label}
            </span>
          ))}
        </span>
      </figcaption>
      <div
        role="img"
        aria-label={`${sorted.filter((r) => r.missingPct > 0).length} of ${sorted.length} variables have missing values`}
        className="flex flex-wrap gap-1"
      >
        {sorted.map((r) => (
          <span
            key={r.variable}
            title={`${r.variable}: ${r.missingPct === 0 ? "complete" : `${fmtNum(r.missingPct, 1)}% missing`}`}
            className="h-5 w-5 rounded-[3px]"
            style={{ background: tone(r.missingPct) }}
          />
        ))}
      </div>
      <p className="mt-1.5 text-[12px] text-[#6b6875]">Hover a square for the variable name. One square is one variable.</p>
    </figure>
  );
}
