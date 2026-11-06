"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useDataset } from "@/context/DatasetProvider";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import {
  computeDatasetInsights,
  scatterSample,
} from "@/lib/datasetInsights";
import { fmtNum } from "@/lib/stats";

const TYPE_COLORS = ["#4e2a84", "#b9a3dc", "#7c5cb8", "#e4daf2"];
const CATEGORY_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#6250d6", "#008300", "#e34948"];
const HIST_SOFT = "#86b6ef";
const HIST_MEDIAN = "#256abf";
const ACCENT_BLUE = "#2a78d6";

function missingShade(pct: number): string {
  if (pct >= 50) return "#0d366b";
  if (pct >= 25) return "#256abf";
  if (pct >= 5) return "#86b6ef";
  return "#cde2fb";
}

/** Index of the histogram bin that holds the median observation. */
function medianBinIndex(bins: { count: number }[]): number {
  const total = bins.reduce((sum, bin) => sum + bin.count, 0);
  let running = 0;
  for (let binIndex = 0; binIndex < bins.length; binIndex++) {
    running += bins[binIndex].count;
    if (running >= total / 2) return binIndex;
  }
  return -1;
}

function fileStem(name: string): string {
  return name.replace(/\.csv$/i, "").replace(/\s*\(\d+\)$/, "");
}

export function DatasetInsightsView() {
  const { activeDataset } = useDataset();
  const [scatterPairIdx, setScatterPairIdx] = useState(0);

  const insights = useMemo(
    () => (activeDataset ? computeDatasetInsights(activeDataset) : null),
    [activeDataset],
  );

  if (!activeDataset || !insights) {
    return (
      <NoDatasetPlaceholder title="Mount a cohort to view dataset insights" />
    );
  }

  const { overview } = insights;
  const scatterPair = insights.topCorrelations[scatterPairIdx];
  const scatterData =
    scatterPair && activeDataset
      ? scatterSample(activeDataset, scatterPair.varA, scatterPair.varB)
      : [];

  return (
    <div className="h-full min-h-0 overflow-y-auto bg-[#fafafb]">
      <header className="border-b border-[#e6e4eb] bg-white px-6 pb-5 pt-6">
        <h1 className="text-[28px] font-bold tracking-tight text-[#1c1a22]">
          {fileStem(activeDataset.fileName || activeDataset.name)}
        </h1>
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <span className="rounded-full border border-[#e6e4eb] bg-[#f7f6fa] px-2.5 py-1 text-[13px] text-[#3d3a45]">
            Cohort · {activeDataset.fileName}
          </span>
          {activeDataset.dictionaryFileName && (
            <span className="rounded-full border border-[#e6e4eb] bg-[#f7f6fa] px-2.5 py-1 text-[13px] text-[#3d3a45]">
              Dictionary · {activeDataset.dictionaryFileName}
            </span>
          )}
        </div>
        <p className="mt-2 text-[13px] text-[#6b6875]">
          Live profiling computed from mounted rows — charts update when you
          switch cohorts.
        </p>
      </header>

      <div className="p-6">
        <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-5">
          {[
            ["Records", String(overview.rowCount), "rows in cohort"],
            ["Variables", String(overview.columnCount), "columns"],
            [
              "Completeness",
              `${fmtNum(overview.completenessPct, 1)}%`,
              "non-missing cells",
            ],
            [
              "Continuous",
              String(overview.continuousCount),
              "numeric variables",
            ],
            [
              "Categorical",
              String(overview.categoricalCount),
              "factor variables",
            ],
          ].map(([label, val, sub]) => (
            <Kpi key={label} label={label} value={val} sub={sub} />
          ))}
        </div>

        <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
          {insights.spotlightKpis.map((k, i) => (
            <Kpi
              key={`${k.label}-${i}`}
              label={k.label}
              value={k.value}
              sub={k.sub}
            />
          ))}
        </div>

        <div className="mb-5 grid gap-4 lg:grid-cols-2">
          <ChartCard
            title="Missingness by variable"
            subtitle="Top columns by % missing (lower is better)"
          >
            {insights.missingness.every((row) => row.missingPct === 0) ? (
              <div className="flex min-h-[160px] items-center justify-center gap-3 rounded-[10px] bg-[#ecfdf3] p-4">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-[#15803d] text-[18px] font-bold text-white" aria-hidden>
                  ✓
                </span>
                <span className="text-[15px] font-semibold text-[#14532d]">
                  No blank cells in any of the {activeDataset.columns.length} variables
                </span>
              </div>
            ) : (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart
                data={insights.missingness.filter((row) => row.missingPct > 0).slice(0, 10)}
                layout="vertical"
                margin={{ left: 8, right: 16 }}
              >
                <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" horizontal={false} />
                <XAxis
                  type="number"
                  tick={{ fontSize: 11 }}
                  domain={[0, 100]}
                  unit="%"
                />
                <YAxis
                  type="category"
                  dataKey="variable"
                  width={190}
                  tick={{ fontSize: 11 }}
                />
                <Tooltip
                  formatter={(v) => [
                    `${fmtNum(Number(v), 1)}%`,
                    "Missing",
                  ]}
                />
                <Bar dataKey="missingPct" name="Missing %" radius={[0, 4, 4, 0]}>
                  {insights.missingness
                    .filter((row) => row.missingPct > 0)
                    .slice(0, 10)
                    .map((row) => (
                      <Cell key={row.variable} fill={missingShade(row.missingPct)} />
                    ))}
                  <LabelList
                    dataKey="missingPct"
                    position="right"
                    formatter={(v) => `${fmtNum(Number(v), 1)}%`}
                    style={{ fontSize: 11, fill: "#3d3a45" }}
                  />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
            )}
          </ChartCard>

          <div className="grid gap-4 sm:grid-cols-2">
            <ChartCard title="Variable types" subtitle="Inferred at CSV ingest">
              {(() => {
                const total = insights.typeMix.reduce((sum, item) => sum + item.count, 0) || 1;
                return (
                  <div className="flex min-h-[160px] flex-col justify-center gap-4">
                    <div className="flex h-4 overflow-hidden rounded-full bg-[#f1ecf8]">
                      {insights.typeMix.map((item, typeIndex) => (
                        <div
                          key={item.type}
                          style={{
                            width: `${(item.count / total) * 100}%`,
                            background: TYPE_COLORS[typeIndex % TYPE_COLORS.length],
                          }}
                        />
                      ))}
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      {insights.typeMix.map((item, typeIndex) => (
                        <div key={item.type} className="flex flex-col gap-0.5">
                          <span className="flex items-center gap-1.5 text-[12px] capitalize text-[#6b6875]">
                            <span
                              aria-hidden
                              className="h-2.5 w-2.5 rounded-full"
                              style={{ background: TYPE_COLORS[typeIndex % TYPE_COLORS.length] }}
                            />
                            {item.type}
                          </span>
                          <span className="text-[26px] font-bold leading-tight tabular-nums text-[#1c1a22]">
                            {item.count}
                          </span>
                          <span className="text-[12px] text-[#6b6875]">
                            {fmtNum((item.count / total) * 100, 0)}% of variables
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                );
              })()}
            </ChartCard>

            <ChartCard
              title="CDISC domains (codebook)"
              subtitle="Variables per SDTM domain"
            >
              {insights.domains.length === 1 ? (
                <div className="flex min-h-[160px] flex-col justify-center gap-1 rounded-[10px] bg-[#f7f6fa] p-4">
                  <span className="text-[28px] font-bold text-[#1c1a22]">
                    {insights.domains[0].domain} · {insights.domains[0].count}
                  </span>
                  <span className="text-[13px] text-[#55525e]">
                    Every variable is in one domain.
                  </span>
                </div>
              ) : insights.domains.length ? (
                <ResponsiveContainer width="100%" height={200}>
                  <BarChart data={insights.domains}>
                    <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" />
                    <XAxis dataKey="domain" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} allowDecimals={false} />
                    <Tooltip />
                    <Bar dataKey="count" fill={ACCENT_BLUE} radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <EmptyChart message="No domain metadata in dictionary." />
              )}
            </ChartCard>
          </div>
        </div>

        {insights.topCorrelations.length > 0 && (
          <div className="mb-5 grid gap-4 lg:grid-cols-2">
            <ChartCard
              title="Strongest numeric associations"
              subtitle="Pearson |r| across continuous pairs (in-browser)"
            >
              <ResponsiveContainer width="100%" height={240}>
                <BarChart
                  data={insights.topCorrelations.map((p) => ({
                    pair: `${p.varA} × ${p.varB}`,
                    absR: Math.abs(p.r),
                    r: p.r,
                  }))}
                  layout="vertical"
                  margin={{ left: 4, right: 12 }}
                >
                  <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" />
                  <XAxis type="number" domain={[0, 1]} tick={{ fontSize: 11 }} />
                  <YAxis
                    type="category"
                    dataKey="pair"
                    width={210}
                    tick={{ fontSize: 10 }}
                  />
                  <Tooltip
                    formatter={(_v, _n, item) => {
                      const p = item.payload as { r: number };
                      return [fmtNum(p.r, 3), "Pearson r"];
                    }}
                  />
                  <Bar dataKey="absR" fill={ACCENT_BLUE} radius={[0, 4, 4, 0]}>
                    <LabelList
                      dataKey="absR"
                      position="right"
                      formatter={(v) => fmtNum(Number(v), 2)}
                      style={{ fontSize: 11, fill: "#3d3a45" }}
                    />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Scatter — selected pair"
              subtitle={
                scatterPair
                  ? `${scatterPair.varA} vs ${scatterPair.varB} (r = ${fmtNum(scatterPair.r, 3)})`
                  : "No pairs"
              }
              action={
                insights.topCorrelations.length > 1 ? (
                  <select
                    value={scatterPairIdx}
                    onChange={(e) => setScatterPairIdx(Number(e.target.value))}
                    className="rounded-lg border border-[#e6e4eb] bg-white px-2 py-1.5 text-[12px]"
                  >
                    {insights.topCorrelations.map((p, i) => (
                      <option key={i} value={i}>
                        {p.varA} / {p.varB}
                      </option>
                    ))}
                  </select>
                ) : null
              }
            >
              {scatterData.length >= 5 && scatterPair ? (
                <ResponsiveContainer width="100%" height={240}>
                  <ScatterChart margin={{ top: 8, right: 8, bottom: 8, left: 8 }}>
                    <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" />
                    <XAxis
                      type="number"
                      dataKey="x"
                      name={scatterPair.varA}
                      domain={["dataMin", "dataMax"]}
                      tick={{ fontSize: 11 }}
                    />
                    <YAxis
                      type="number"
                      dataKey="y"
                      name={scatterPair.varB}
                      domain={["dataMin", "dataMax"]}
                      tick={{ fontSize: 11 }}
                    />
                    <Tooltip cursor={{ strokeDasharray: "3 3" }} />
                    <Scatter data={scatterData} fill={ACCENT_BLUE} fillOpacity={0.5} />
                  </ScatterChart>
                </ResponsiveContainer>
              ) : (
                <EmptyChart message="Need at least two numeric columns with overlapping values." />
              )}
            </ChartCard>
          </div>
        )}

        <SectionTitle
          title="Continuous variable distributions"
          count={Math.min(6, insights.continuousSummaries.length)}
        />
        <div className="mb-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {insights.continuousSummaries.length === 0 && (
            <EmptyChart message="No continuous columns detected in this cohort." />
          )}
          {insights.continuousSummaries.slice(0, 6).map((c) => (
            <ChartCard
              key={c.variable}
              title={c.variable}
              subtitle={`${c.label} · n=${c.n} · missing ${fmtNum(c.missingPct, 1)}%`}
            >
              <div className="mb-2 flex flex-wrap gap-1.5">
                <span className="rounded-full bg-[#eef4fc] px-2 py-0.5 text-[12px] font-semibold text-[#184f95]">μ {fmtNum(c.mean, 1)}</span>
                <span className="rounded-full bg-[#f1eef6] px-2 py-0.5 text-[12px] text-[#3d3a45]">σ {fmtNum(c.sd, 1)}</span>
                <span className="rounded-full bg-[#f1eef6] px-2 py-0.5 text-[12px] text-[#3d3a45]">Mdn {fmtNum(c.median, 1)}</span>
              </div>
              <ResponsiveContainer width="100%" height={160}>
                <BarChart data={c.histogram}>
                  <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" />
                  <XAxis
                    dataKey="bin"
                    tick={{ fontSize: 9 }}
                    interval={0}
                    angle={-25}
                    textAnchor="end"
                    height={50}
                  />
                  <YAxis tick={{ fontSize: 10 }} allowDecimals={false} />
                  <Tooltip />
                  <Bar dataKey="count" radius={[3, 3, 0, 0]}>
                    {c.histogram.map((bin, binIndex) => (
                      <Cell
                        key={bin.bin}
                        fill={binIndex === medianBinIndex(c.histogram) ? HIST_MEDIAN : HIST_SOFT}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          ))}
        </div>

        <SectionTitle
          title="Categorical composition"
          count={insights.categoricalBreakdowns.length}
        />
        <div className="mb-5 grid gap-4 md:grid-cols-2">
          {insights.categoricalBreakdowns.length === 0 && (
            <EmptyChart message="No low-cardinality categorical columns to chart (IDs and high-cardinality fields are skipped)." />
          )}
          {insights.categoricalBreakdowns.map((cat) => (
            <ChartCard
              key={cat.variable}
              title={cat.variable}
              subtitle={`${cat.label} · n=${cat.total}`}
            >
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={cat.categories} layout="vertical">
                  <CartesianGrid stroke="#efedf3" strokeDasharray="3 3" />
                  <XAxis type="number" tick={{ fontSize: 11 }} />
                  <YAxis
                    type="category"
                    dataKey="value"
                    width={90}
                    tick={{ fontSize: 10 }}
                  />
                  <Tooltip
                    formatter={(v, _n, item) => {
                      const p = item?.payload as { pct?: number } | undefined;
                      return [
                        `${v} (${fmtNum(Number(p?.pct ?? 0), 1)}%)`,
                        "Count",
                      ];
                    }}
                  />
                  <Bar dataKey="count" radius={[0, 4, 4, 0]}>
                    {cat.categories.map((category, categoryIndex) => (
                      <Cell
                        key={category.value}
                        fill={
                          category.value === "Other"
                            ? "#9b9a94"
                            : CATEGORY_COLORS[categoryIndex % CATEGORY_COLORS.length]
                        }
                      />
                    ))}
                    <LabelList
                      dataKey="count"
                      position="right"
                      style={{ fontSize: 11, fill: "#3d3a45" }}
                    />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          ))}
        </div>

        <SectionTitle title="Parametric summary — all continuous columns" />
        <div className="overflow-x-auto rounded-[14px] border border-[#e6e4eb] bg-white">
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
                <tr key={c.variable} className="border-t border-[#f1eef6] even:bg-[#fbfafd]">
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

function Kpi({
  label,
  value,
  sub,
}: {
  label: string;
  value: string;
  sub: string;
}) {
  return (
    <div className="flex flex-col gap-0.5 rounded-xl border border-[#e6e4eb] bg-white px-4 py-3.5">
      <div className="text-[12px] text-[#6b6875]">{label}</div>
      <div className="text-[26px] font-bold leading-tight tabular-nums text-[#1c1a22]">{value}</div>
      <div className="text-[12px] text-[#6b6875]">{sub}</div>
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
    <div className="rounded-[14px] border border-[#e6e4eb] bg-white p-[18px]">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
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
    <div className="flex min-h-[120px] items-center justify-center rounded-xl border border-dashed border-[#e4daf2] bg-[#faf8fd] p-4 text-center text-[14px] text-[#6b6875]">
      {message}
    </div>
  );
}
