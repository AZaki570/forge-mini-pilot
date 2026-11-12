"use client";

import { useMemo, useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { InsightChart } from "@/components/InsightChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import {
  computeDatasetInsights,
  correlationMatrix,
  scatterSample,
} from "@/lib/datasetInsights";
import {
  categoryOption,
  correlationBarsOption,
  correlationHeatmapOption,
  histogramOption,
  missingnessOption,
  scatterOption,
  typeMixOption,
} from "@/lib/insightsCharts";
import { generateAutoCharts } from "@/lib/autoCharts";
import { buildFindings, type Finding } from "@/lib/insightFindings";
import { fmtNum } from "@/lib/stats";

function fileStem(name: string): string {
  return name.replace(/\.csv$/i, "").replace(/\s*\(\d+\)$/, "");
}

/** Keyed by dataset id so per-dataset UI state (selected pair, expanded lists) resets on switch. */
export function DatasetInsightsView() {
  const { activeDataset } = useDataset();
  if (!activeDataset) {
    return <NoDatasetPlaceholder title="Mount a cohort to view dataset insights" />;
  }
  return <InsightsBody key={activeDataset.id} />;
}

function InsightsBody() {
  const { activeDataset } = useDataset();
  const [scatterPairIdx, setScatterPairIdx] = useState(0);
  const [showAllHistograms, setShowAllHistograms] = useState(false);
  const [showAllAuto, setShowAllAuto] = useState(false);

  const insights = useMemo(
    () => (activeDataset ? computeDatasetInsights(activeDataset) : null),
    [activeDataset],
  );
  const autoCharts = useMemo(
    () => (activeDataset ? generateAutoCharts(activeDataset) : []),
    [activeDataset],
  );
  const matrix = useMemo(
    () =>
      activeDataset && insights
        ? correlationMatrix(activeDataset, insights.topCorrelations)
        : null,
    [activeDataset, insights],
  );

  if (!activeDataset || !insights || !matrix) return null;

  const { overview } = insights;
  const pair = insights.topCorrelations[scatterPairIdx];
  const scatterData = pair ? scatterSample(activeDataset, pair.varA, pair.varB) : [];
  const missingRows = insights.missingness.filter((r) => r.missingPct > 0);
  const findings = buildFindings(insights);
  const jump = (id: string) =>
    document.getElementById(`insight-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const histograms = showAllHistograms
    ? insights.continuousSummaries
    : insights.continuousSummaries.slice(0, 6);

  return (
    <div className="h-full min-h-0 overflow-y-auto bg-[#f7f6fa]">
      <header className="border-b border-[#e6e4eb] bg-white px-6 pb-5 pt-6">
        <h2 className="text-[24px] font-semibold tracking-tight text-[#1c1a22]">
          {fileStem(activeDataset.fileName || activeDataset.name)}
        </h2>
        <p className="mt-1 text-[13px] text-[#6b6875]">
          {activeDataset.fileName}
          {activeDataset.dictionaryFileName
            ? ` with ${activeDataset.dictionaryFileName}`
            : ""}
        </p>
      </header>

      <div className="p-6">
        <section aria-labelledby="insight-summary" className="insight-in mb-8">
          <h3 id="insight-summary" className="mb-3 text-[16px] font-semibold text-[#1c1a22]">
            Dataset at a glance
          </h3>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
            <KpiCard label="Records" value={overview.rowCount.toLocaleString("en-US")} />
            <KpiCard label="Variables" value={overview.columnCount.toLocaleString("en-US")} />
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
          {[
            ["quality", "Data quality"],
            ...(insights.topCorrelations.length > 0 ? [["relationships", "Relationships"]] : []),
            ...(autoCharts.length > 0 ? [["patterns", "Patterns"]] : []),
            ["distributions", "Distributions"],
            ["categories", "Categories"],
            ["summary-table", "Summary table"],
          ].map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => jump(id!)}
              className="rounded-md px-2.5 py-1 text-[13px] font-medium text-[#4e2a84] hover:bg-[#f1ecf8]"
            >
              {label}
            </button>
          ))}
        </nav>

        <div id="insight-quality" className="scroll-mt-14" />
        <SectionTitle title="Data quality" />
        <div className="insight-in mb-8 grid gap-4 lg:grid-cols-3">
          <div className="lg:col-span-2">
            <ChartCard
              title={missingRows.length > 0 ? `${missingRows.length} of ${overview.columnCount} variables have gaps` : "No missing values"}
              subtitle={
                missingRows.length > 0
                  ? "Share of patients with no recorded value. Longest bars are the biggest gaps. Top 10 shown."
                  : undefined
              }
            >
              {missingRows.length === 0 ? (
                <p className="flex min-h-[160px] items-center text-[14px] text-[#3d3a45]">
                  No blank cells in any of the {overview.columnCount} variables.
                </p>
              ) : (
                <InsightChart
                  option={missingnessOption(insights.missingness)}
                  height={Math.max(180, Math.min(10, missingRows.length) * 30 + 40)}
                  label="Bar chart of missing value percentage by variable"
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

        {insights.topCorrelations.length > 0 && (
          <>
            <div id="insight-relationships" className="scroll-mt-14" />
            <SectionTitle title="Relationships" />
            <div className="insight-in mb-4 grid gap-4 lg:grid-cols-2">
              <ChartCard
                title="Which measurements move together?"
                subtitle="Each square compares two variables. Dark purple: they rise together. Blue: one rises as the other falls. White: no clear link."
              >
                <InsightChart
                  option={correlationHeatmapOption(matrix)}
                  height={340}
                  label="Heatmap of pairwise correlations"
                />
              </ChartCard>
              <ChartCard
                title="The strongest links"
                subtitle="Bars show correlation (r) from -1 to +1. Further from zero means a tighter link. A link does not mean one causes the other."
              >
                <InsightChart
                  option={correlationBarsOption(insights.topCorrelations)}
                  height={340}
                  label="Bar chart of the strongest correlations"
                />
              </ChartCard>
            </div>
            <div className="mb-8">
              <ChartCard
                title="See one link up close"
                subtitle={
                  pair
                    ? `Each dot is one patient. The dashed line is the overall trend between ${pair.varA} and ${pair.varB} (r = ${fmtNum(pair.r, 2)}).`
                    : undefined
                }
                action={
                  insights.topCorrelations.length > 1 ? (
                    <select
                      aria-label="Variable pair to plot"
                      value={scatterPairIdx}
                      onChange={(e) => setScatterPairIdx(Number(e.target.value))}
                      className="w-56 max-w-full truncate rounded-lg border border-[#e6e4eb] bg-white px-2 py-1.5 text-[13px]"
                    >
                      {insights.topCorrelations.map((p, i) => (
                        <option key={`${p.varA}-${p.varB}`} value={i}>
                          {p.varA} / {p.varB}
                        </option>
                      ))}
                    </select>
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
        )}

        {autoCharts.length > 0 && (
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
              Charts picked from your column types and ranked by how big the pattern is. They compare groups, show how often an outcome happens, and track activity over time.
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
        )}

        <div id="insight-distributions" className="scroll-mt-14" />
        <div className="mb-3 flex items-baseline justify-between gap-3">
          <SectionTitle title="Distributions" count={insights.continuousSummaries.length} />
          {insights.continuousSummaries.length > 6 && (
            <button
              type="button"
              onClick={() => setShowAllHistograms((v) => !v)}
              className="mb-3 text-[13px] font-semibold text-[#4e2a84] hover:underline"
            >
              {showAllHistograms ? "Show fewer" : `Show all ${insights.continuousSummaries.length}`}
            </button>
          )}
        </div>
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          Each chart shows how patients spread across a measurement. Taller bars mean more patients in that range. The dark bar holds the median patient.
        </p>
        <div className="insight-in mb-8 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {insights.continuousSummaries.length === 0 && (
            <EmptyChart message="No continuous columns detected in this cohort." />
          )}
          {histograms.map((c) => (
            <ChartCard
              key={c.variable}
              title={c.variable}
              subtitle={`n ${c.n.toLocaleString("en-US")}, mean ${fmtNum(c.mean, 1)}, median ${fmtNum(c.median, 1)}, SD ${fmtNum(c.sd, 1)}${c.missingPct > 0 ? `, ${fmtNum(c.missingPct, 1)}% missing` : ""}`}
            >
              <InsightChart
                option={histogramOption(c)}
                height={170}
                label={`Histogram of ${c.variable}`}
              />
            </ChartCard>
          ))}
        </div>

        <div id="insight-categories" className="scroll-mt-14" />
        <SectionTitle title="Categories" count={insights.categoricalBreakdowns.length} />
        <p className="-mt-1 mb-3 max-w-2xl text-[13px] text-[#6b6875]">
          How many patients fall into each group. Labels show the count and share of the cohort.
        </p>
        <div className="insight-in mb-8 grid gap-4 md:grid-cols-2">
          {insights.categoricalBreakdowns.length === 0 && (
            <EmptyChart message="No low-cardinality categorical columns to chart. IDs and high-cardinality fields are skipped." />
          )}
          {insights.categoricalBreakdowns.map((cat) => (
            <ChartCard
              key={cat.variable}
              title={cat.variable}
              subtitle={`${cat.label}, n ${cat.total.toLocaleString("en-US")}`}
            >
              <InsightChart
                option={categoryOption(cat)}
                height={Math.max(110, cat.categories.length * 32 + 16)}
                label={`Bar chart of ${cat.variable} categories`}
              />
            </ChartCard>
          ))}
        </div>

        <div id="insight-summary-table" className="scroll-mt-14" />
        <SectionTitle title="Summary of all continuous columns" />
        <div className="overflow-x-auto rounded-lg border border-[#e6e4eb] bg-white">
          <table className="w-full min-w-[640px] text-left text-[13px]">
            <thead className="bg-[#f7f6fa]">
              <tr className="text-[12px] text-[#55525e]">
                <th scope="col" className="px-4 py-2.5 font-semibold">Variable</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">n</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Missing %</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Mean</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">SD</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Median</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Min</th>
                <th scope="col" className="px-3 py-2.5 text-right font-semibold">Max</th>
              </tr>
            </thead>
            <tbody>
              {insights.continuousSummaries.map((c) => (
                <tr key={c.variable} className="border-t border-[#eeebf3] even:bg-[#f7f6fa]">
                  <td className="px-4 py-2 text-[#1c1a22]">{c.variable}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{c.n}</td>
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
                      <td className="px-3 py-2 text-right text-[#a9a5b3]" colSpan={4}>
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
                      <td className="px-3 py-2 text-right tabular-nums">
                        {fmtNum(c.median, 1)}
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
      </div>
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
