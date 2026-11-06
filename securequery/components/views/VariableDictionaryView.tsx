"use client";

import { useMemo, useState } from "react";
import { Download } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import {
  codebookForDataset,
  computeEmpiricalVariableProfile,
  exportCodebookCsv,
} from "@/lib/codebook";
import { downloadTextFile } from "@/lib/csv";
import { fmtNum } from "@/lib/stats";
import type { CodebookEntry, EmpiricalProfile } from "@/lib/types";
import {
  Bar,
  BarChart,
  ResponsiveContainer,
  XAxis,
  YAxis,
} from "recharts";

const DOMAINS = ["ALL", "DM", "VS", "LB", "CE", "SU", "EX"] as const;

export function VariableDictionaryView() {
  const { activeDataset, search } = useDataset();
  const [domain, setDomain] = useState<(typeof DOMAINS)[number]>("ALL");
  const [selected, setSelected] = useState<string | null>(null);

  const entries = useMemo(
    () => (activeDataset ? codebookForDataset(activeDataset) : []),
    [activeDataset],
  );

  const profiles = useMemo(() => {
    const m = new Map<string, EmpiricalProfile | null>();
    if (!activeDataset) return m;
    for (const c of activeDataset.columns) {
      m.set(c.name, computeEmpiricalVariableProfile(activeDataset, c.name));
    }
    return m;
  }, [activeDataset]);

  const filtered = useMemo(() => {
    const q = search.toLowerCase();
    return entries.filter((e) => {
      if (domain !== "ALL" && e.cdiscDomain !== domain) return false;
      if (!q) return true;
      return (
        e.variable.toLowerCase().includes(q) ||
        e.label.toLowerCase().includes(q) ||
        e.terminology.toLowerCase().includes(q)
      );
    });
  }, [entries, domain, search]);

  const domainCounts = useMemo(() => {
    const counts = new Map<string, number>([["ALL", entries.length]]);
    for (const e of entries) counts.set(e.cdiscDomain, (counts.get(e.cdiscDomain) ?? 0) + 1);
    return counts;
  }, [entries]);

  // Open on the first variable that has a useful profile, not an ID column.
  const firstUseful =
    filtered.find((e) => !/_id$/i.test(e.variable))?.variable ?? filtered[0]?.variable ?? null;
  const activeVar = selected ?? firstUseful;
  const activeEntry = filtered.find((e) => e.variable === activeVar) ?? filtered[0];
  const profile = activeEntry ? profiles.get(activeEntry.variable) : null;

  const exportCsv = () => {
    if (!activeDataset) return;
    const csv = exportCodebookCsv(activeDataset, profiles);
    downloadTextFile("securequery_codebook.csv", csv);
  };

  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder title="Mount a cohort to browse the variable dictionary" />
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#fafafb]">
      <div className="flex flex-wrap items-center gap-2 border-b border-[#e6e4eb] bg-white px-5 py-3">
        <span className="mr-1 text-[13px] text-[#6b6875]">CDISC domain</span>
        {DOMAINS.map((d) => (
          <button
            key={d}
            type="button"
            onClick={() => setDomain(d)}
            aria-pressed={domain === d}
            className={`flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold ${
              domain === d
                ? "bg-[#4e2a84] text-white"
                : (domainCounts.get(d) ?? 0) === 0
                  ? "border border-[#eeebf3] bg-white text-[#a9a5b3]"
                  : "border border-[#e4daf2] bg-white text-[#4e2a84] hover:bg-[#f7f3fc]"
            }`}
          >
            {d}
            <span className={`text-[11px] font-medium ${domain === d ? "text-[#e4daf2]" : "text-[#a9a5b3]"}`}>
              {domainCounts.get(d) ?? 0}
            </span>
          </button>
        ))}
        <button
          type="button"
          onClick={exportCsv}
          className="ml-auto flex h-9 items-center gap-2 rounded-lg bg-[#4e2a84] px-3.5 text-[13px] font-semibold text-white hover:bg-[#3b1f66]"
        >
          <Download className="h-4 w-4" />
          Export Codebook (.CSV)
        </button>
      </div>

      <div className="grid min-h-0 flex-1 lg:grid-cols-[1fr_1.2fr]">
        <div className="min-h-0 overflow-auto border-r border-[#e6e4eb] bg-white">
          <div className="flex items-baseline justify-between px-4 pb-2.5 pt-3.5">
            <h3 className="text-[16px] font-semibold text-[#1c1a22]">Master codebook index</h3>
            <span className="text-[12px] text-[#6b6875]">{filtered.length} variables</span>
          </div>
          <table className="w-full text-[13px]">
            <thead className="sticky top-0 bg-[#f7f6fa]">
              <tr className="text-[12px] text-[#55525e]">
                <th scope="col" className="px-4 py-2 text-left font-semibold">Variable</th>
                <th scope="col" className="px-2.5 py-2 text-left font-semibold">Domain</th>
                <th scope="col" className="px-4 py-2 text-left font-semibold">Type</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((e) => (
                <tr
                  key={e.variable}
                  onClick={() => setSelected(e.variable)}
                  aria-selected={activeEntry?.variable === e.variable}
                  className={`cursor-pointer border-t border-[#f1eef6] ${
                    activeEntry?.variable === e.variable
                      ? "bg-[#f1ecf8] shadow-[inset_3px_0_0_#4e2a84]"
                      : "even:bg-[#fcfbfe] hover:bg-[#f7f3fc]"
                  }`}
                >
                  <td
                    className={`px-4 py-1.5 font-mono text-[13px] ${
                      activeEntry?.variable === e.variable ? "font-semibold text-[#4e2a84]" : "text-[#1c1a22]"
                    }`}
                  >
                    {e.variable}
                  </td>
                  <td className="px-2.5 py-1.5 text-[#6b6875]">{e.cdiscDomain}</td>
                  <td className="px-4 py-1.5">
                    <span className="rounded-md bg-[#f1f0f4] px-2 py-0.5 text-[12px] text-[#3d3a45]">
                      {e.dataType || e.kind}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="min-h-0 overflow-auto p-5">
          {activeEntry && (
            <VariableDetailCard entry={activeEntry} profile={profile ?? null} />
          )}
        </div>
      </div>
    </div>
  );
}

function VariableDetailCard({
  entry,
  profile,
}: {
  entry: CodebookEntry;
  profile: EmpiricalProfile | null;
}) {
  const isEmpty = (v: string | undefined) =>
    !v || v === "\u2014" || v === "-" || v === "Not in uploaded dictionary" || v === "Add row to dictionary CSV";
  const fields: [string, string | undefined][] = [
    ["Units / values", entry.unitsOrValues ?? entry.unit],
    ["Level", entry.level],
    ["CDISC SDTM domain", entry.cdiscDomain],
    ["Terminology", entry.terminology],
    ["Clinical unit", entry.unit],
    ["Reference range", entry.referenceRange],
    ["Collection method", entry.collectionMethod],
    ["eCRF validation", entry.validationRule],
  ];
  const filled = fields.filter(([, v]) => !isEmpty(v));
  const empty = fields.filter(([, v]) => isEmpty(v)).map(([k]) => k);
  const description =
    entry.description || (entry.label !== entry.variable ? entry.label : undefined);

  return (
    <article className="overflow-hidden rounded-[14px] border border-[#e6e4eb] bg-white">
      <header className="space-y-1.5 border-b border-[#eeebf3] px-5 py-4">
        <div className="flex items-center gap-2.5">
          <h3 className="font-mono text-[20px] font-medium text-[#4e2a84]">{entry.variable}</h3>
          <span className="rounded-md bg-[#f1f0f4] px-2 py-0.5 text-[12px] text-[#3d3a45]">
            {entry.dataType || entry.kind}
          </span>
        </div>
        {description && <p className="text-[16px] text-[#1c1a22]">{description}</p>}
      </header>

      {filled.length > 0 && (
        <dl className="grid gap-3.5 border-b border-[#eeebf3] px-5 py-4 sm:grid-cols-3">
          {filled.map(([k, v]) => (
            <div key={k}>
              <dt className="text-[12px] text-[#6b6875]">{k}</dt>
              <dd className="mt-0.5 text-[14px] font-medium text-[#1c1a22]">{v}</dd>
            </div>
          ))}
        </dl>
      )}
      {empty.length > 0 && (
        <p className="border-b border-[#eeebf3] px-5 py-2.5 text-[13px] text-[#6b6875]">
          More metadata · {empty.join(", ")} {empty.length === 1 ? "is" : "are"} empty
        </p>
      )}

      {!profile ? (
        <p className="p-5 text-[13px] text-[#6b6875]">No empirical profile.</p>
      ) : profile.kind === "categorical" ? (
        <CategoricalProfile profile={profile} />
      ) : (
        <ContinuousProfile profile={profile} />
      )}
    </article>
  );
}

function ContinuousProfile({ profile }: { profile: EmpiricalProfile }) {
  const cells = [
    ["Mean", fmtNum(profile.mean!, 2)],
    ["SD", fmtNum(profile.sd!, 2)],
    ["Min", fmtNum(profile.min!, 2)],
    ["Q1", fmtNum(profile.q1!, 2)],
    ["Median", fmtNum(profile.median!, 2)],
    ["Q3", fmtNum(profile.q3!, 2)],
    ["Max", fmtNum(profile.max!, 2)],
    [
      "IQR / Skew",
      `${fmtNum(profile.iqr!, 2)} / ${fmtNum(profile.skewness!, 2)}`,
    ],
  ];

  return (
    <div className="p-5">
      <p className="mb-3 text-[12px] text-[#6b6875]">
        Empirical profiling (N={profile.n}, missing={profile.missing}) · 95% CI{" "}
        <span className="text-[#1c1a22]">
          [{fmtNum(profile.ci95![0], 2)}, {fmtNum(profile.ci95![1], 2)}]
        </span>{" "}
        · Outliers (&gt;1.5×IQR):{" "}
        <span className="text-[#1c1a22]">{profile.outlierCount}</span>
      </p>
      <div className="mb-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {cells.map(([label, val]) => (
          <div key={label} className="rounded-[10px] bg-[#f7f6fa] px-3 py-2.5">
            <div className="text-[11px] text-[#6b6875]">{label}</div>
            <div className="text-[18px] font-bold tabular-nums text-[#1c1a22]">{val}</div>
          </div>
        ))}
      </div>
      <div className="h-32">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={profile.histogram}>
            <XAxis dataKey="bin" tick={{ fontSize: 9 }} interval={0} angle={-20} textAnchor="end" height={45} />
            <YAxis tick={{ fontSize: 10 }} />
            <Bar dataKey="count" fill="#86b6ef" radius={[3, 3, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function CategoricalProfile({ profile }: { profile: EmpiricalProfile }) {
  return (
    <div className="space-y-2.5 p-5">
      {profile.categories?.map((c) => (
        <div key={c.value}>
          <div className="flex justify-between text-[13px]">
            <span className="text-[#3d3a45]">{c.value}</span>
            <span className="tabular-nums text-[#1c1a22]">
              {c.count} ({fmtNum(c.pct, 1)}%)
            </span>
          </div>
          <div className="mt-1 h-2 rounded-full bg-[#f1f0f4]">
            <div
              className="h-full rounded-full bg-[#2a78d6]"
              style={{ width: `${Math.min(100, c.pct)}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}
