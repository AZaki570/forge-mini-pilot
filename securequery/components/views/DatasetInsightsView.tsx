"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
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

const GREYS = ["#111827", "#374151", "#6b7280", "#9ca3af", "#d1d5db"];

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
    <div className="h-full min-h-0 overflow-y-auto bg-[#f8f9fa]">
      <header className="border-b border-[#e5e7eb] bg-white px-5 py-4">
        <h2 className="text-[17px] font-semibold text-[#111827]">
          {activeDataset.name}
        </h2>
        <p className="mt-1 font-mono text-[13px] text-[#6b7280]">
          {activeDataset.fileName} · {activeDataset.dictionaryFileName}
        </p>
        <p className="mt-1 text-[14px] text-[#4b5563]">
          Live profiling computed from mounted rows — charts update when you
          switch cohorts.
        </p>
      </header>

      <div className="p-5">
        <div className="mb-5 grid grid-cols-2 gap-px border border-[#e5e7eb] bg-[#e5e7eb] lg:grid-cols-5">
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

        <div className="mb-5 grid grid-cols-2 gap-px border border-[#e5e7eb] bg-[#e5e7eb] lg:grid-cols-4">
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
            <ResponsiveContainer width="100%" height={260}>
              <BarChart
                data={insights.missingness}
                layout="vertical"
                margin={{ left: 8, right: 16 }}
              >
                <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
                <XAxis
                  type="number"
                  tick={{ fontSize: 11 }}
                  domain={[0, 100]}
                  unit="%"
                />
                <YAxis
                  type="category"
                  dataKey="variable"
                  width={100}
                  tick={{ fontSize: 11 }}
                />
                <Tooltip
                  formatter={(v) => [
                    `${fmtNum(Number(v), 1)}%`,
                    "Missing",
                  ]}
                />
                <Bar dataKey="missingPct" fill="#374151" name="Missing %" />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <div className="grid gap-4 sm:grid-cols-2">
            <ChartCard title="Variable types" subtitle="Inferred at CSV ingest">
              <ResponsiveContainer width="100%" height={200}>
                <PieChart>
                  <Pie
                    data={insights.typeMix}
                    dataKey="count"
                    nameKey="type"
                    innerRadius={44}
                    outerRadius={70}
                    stroke="#e5e7eb"
                  >
                    {insights.typeMix.map((_, i) => (
                      <Cell key={i} fill={GREYS[i % GREYS.length]} />
                    ))}
                  </Pie>
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                </PieChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="CDISC domains (codebook)"
              subtitle="Variables per SDTM domain"
            >
              {insights.domains.length ? (
                <ResponsiveContainer width="100%" height={200}>
                  <BarChart data={insights.domains}>
                    <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
                    <XAxis dataKey="domain" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} allowDecimals={false} />
                    <Tooltip />
                    <Bar dataKey="count" fill="#111827" />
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
                  <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
                  <XAxis type="number" domain={[0, 1]} tick={{ fontSize: 11 }} />
                  <YAxis
                    type="category"
                    dataKey="pair"
                    width={120}
                    tick={{ fontSize: 9 }}
                  />
                  <Tooltip
                    formatter={(_v, _n, item) => {
                      const p = item.payload as { r: number };
                      return [fmtNum(p.r, 3), "Pearson r"];
                    }}
                  />
                  <Bar dataKey="absR" fill="#111827" />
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
                    className="border border-[#e5e7eb] px-2 py-1 text-[12px]"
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
                    <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
                    <XAxis
                      type="number"
                      dataKey="x"
                      name={scatterPair.varA}
                      tick={{ fontSize: 11 }}
                    />
                    <YAxis
                      type="number"
                      dataKey="y"
                      name={scatterPair.varB}
                      tick={{ fontSize: 11 }}
                    />
                    <Tooltip cursor={{ strokeDasharray: "3 3" }} />
                    <Scatter data={scatterData} fill="#111827" />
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
              <div className="mb-2 flex justify-between font-mono text-[12px] text-[#6b7280]">
                <span>μ {fmtNum(c.mean, 2)}</span>
                <span>σ {fmtNum(c.sd, 2)}</span>
                <span>Mdn {fmtNum(c.median, 2)}</span>
              </div>
              <ResponsiveContainer width="100%" height={160}>
                <BarChart data={c.histogram}>
                  <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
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
                  <Bar dataKey="count" fill="#374151" />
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
                  <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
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
                  <Bar dataKey="count" fill="#111827" />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          ))}
        </div>

        <SectionTitle title="Parametric summary — all continuous columns" />
        <div className="overflow-x-auto border border-[#e5e7eb] bg-white">
          <table className="w-full min-w-[640px] text-left text-[14px]">
            <thead className="border-b border-[#e5e7eb] bg-[#fcfcfc]">
              <tr className="text-[#6b7280]">
                <th className="px-3 py-2 font-medium">Variable</th>
                <th className="px-3 py-2 text-right font-medium">n</th>
                <th className="px-3 py-2 text-right font-medium">Missing %</th>
                <th className="px-3 py-2 text-right font-medium">Mean</th>
                <th className="px-3 py-2 text-right font-medium">SD</th>
                <th className="px-3 py-2 text-right font-medium">Median</th>
                <th className="px-3 py-2 text-right font-medium">Min</th>
                <th className="px-3 py-2 text-right font-medium">Max</th>
              </tr>
            </thead>
            <tbody>
              {insights.continuousSummaries.map((c) => (
                <tr key={c.variable} className="border-b border-[#e5e7eb]">
                  <td className="px-3 py-2 text-[#374151]">{c.variable}</td>
                  <td className="px-3 py-2 text-right font-mono">{c.n}</td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.missingPct, 1)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.mean, 2)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.sd, 2)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.median, 2)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.min, 2)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">
                    {fmtNum(c.max, 2)}
                  </td>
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
    <div className="bg-white p-4">
      <div className="text-[13px] text-[#6b7280]">{label}</div>
      <div className="font-mono text-[18px] text-[#111827]">{value}</div>
      <div className="text-[12px] text-[#9ca3af]">{sub}</div>
    </div>
  );
}

function SectionTitle({ title, count }: { title: string; count?: number }) {
  return (
    <div className="mb-3 flex items-baseline gap-2">
      <h3 className="text-[16px] font-semibold text-[#111827]">{title}</h3>
      {count !== undefined && (
        <span className="font-mono text-[13px] text-[#6b7280]">({count})</span>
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
    <div className="border border-[#e5e7eb] bg-white p-4">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h4 className="text-[15px] font-semibold text-[#111827]">{title}</h4>
          {subtitle && (
            <p className="text-[13px] text-[#6b7280]">{subtitle}</p>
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
    <div className="flex min-h-[120px] items-center justify-center border border-dashed border-[#e5e7eb] bg-white p-4 text-[14px] text-[#6b7280]">
      {message}
    </div>
  );
}
