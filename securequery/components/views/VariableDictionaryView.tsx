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

  const activeVar = selected ?? filtered[0]?.variable ?? null;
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
    <div className="flex h-full min-h-0 flex-col bg-[#f8f9fa]">
      <div className="flex flex-wrap items-center gap-2 border-b border-[#e5e7eb] bg-white px-4 py-2">
        <span className="text-[12px] text-[#6b7280]">CDISC domain</span>
        {DOMAINS.map((d) => (
          <button
            key={d}
            type="button"
            onClick={() => setDomain(d)}
            className={`font-mono text-[11px] border px-2 py-0.5 ${
              domain === d
                ? "border-[#111827] bg-[#111827] text-white"
                : "border-[#e5e7eb] text-[#374151]"
            }`}
          >
            {d}
          </button>
        ))}
        <button
          type="button"
          onClick={exportCsv}
          className="ml-auto flex items-center gap-1 border border-[#111827] px-2 py-1 text-[12px] text-[#111827]"
        >
          <Download className="h-3.5 w-3.5" />
          Export Codebook (.CSV)
        </button>
      </div>

      <div className="grid min-h-0 flex-1 lg:grid-cols-[1fr_1.2fr]">
        <div className="min-h-0 overflow-auto border-r border-[#e5e7eb] bg-white p-2">
          <h3 className="mb-2 px-1 text-[12px] font-semibold text-[#111827]">
            Master codebook index
          </h3>
          <table className="w-full text-[12px]">
            <thead className="sticky top-0 bg-[#fcfcfc]">
              <tr className="border-b border-[#e5e7eb] text-[#6b7280]">
                <th className="py-1 text-left font-medium">Variable</th>
                <th className="py-1 text-left font-medium">Domain</th>
                <th className="py-1 text-left font-medium">Type</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((e) => (
                <tr
                  key={e.variable}
                  onClick={() => setSelected(e.variable)}
                  className={`cursor-pointer border-b border-[#e5e7eb] ${
                    activeEntry?.variable === e.variable
                      ? "bg-[#f8f9fa]"
                      : "hover:bg-[#fcfcfc]"
                  }`}
                >
                  <td className="py-1 font-mono text-[#111827]">{e.variable}</td>
                  <td className="py-1 font-mono">{e.cdiscDomain}</td>
                  <td className="py-1">{e.kind}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="min-h-0 overflow-auto p-4">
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
  return (
    <article className="border border-[#e5e7eb] bg-white">
      <header className="border-b border-[#e5e7eb] px-4 py-3">
        <h3 className="font-mono text-[14px] text-[#111827]">{entry.variable}</h3>
        <p className="text-[13px] text-[#374151]">{entry.label}</p>
      </header>

      <dl className="grid gap-2 border-b border-[#e5e7eb] px-4 py-3 text-[12px] sm:grid-cols-2">
        {[
          ["CDISC SDTM Domain", entry.cdiscDomain],
          ["Terminology", entry.terminology],
          ["Clinical unit", entry.unit],
          ["Reference range", entry.referenceRange],
          ["Collection method", entry.collectionMethod],
          ["eCRF validation", entry.validationRule],
        ].map(([k, v]) => (
          <div key={k}>
            <dt className="text-[#6b7280]">{k}</dt>
            <dd className="text-[#111827]">{v}</dd>
          </div>
        ))}
      </dl>

      {!profile ? (
        <p className="p-4 text-[13px] text-[#6b7280]">No empirical profile.</p>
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
    <div className="p-4">
      <p className="mb-2 text-[11px] text-[#6b7280]">
        Empirical profiling (N={profile.n}, missing={profile.missing}) · 95% CI{" "}
        <span className="font-mono text-[#111827]">
          [{fmtNum(profile.ci95![0], 2)}, {fmtNum(profile.ci95![1], 2)}]
        </span>{" "}
        · Outliers (&gt;1.5×IQR):{" "}
        <span className="font-mono">{profile.outlierCount}</span>
      </p>
      <div className="mb-4 grid grid-cols-2 gap-px border border-[#e5e7eb] bg-[#e5e7eb] sm:grid-cols-4">
        {cells.map(([label, val]) => (
          <div key={label} className="bg-white p-2">
            <div className="text-[10px] text-[#6b7280]">{label}</div>
            <div className="font-mono text-[12px]">{val}</div>
          </div>
        ))}
      </div>
      <div className="h-32">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={profile.histogram}>
            <XAxis dataKey="bin" tick={{ fontSize: 9 }} interval={0} angle={-20} textAnchor="end" height={45} />
            <YAxis tick={{ fontSize: 10 }} />
            <Bar dataKey="count" fill="#111827" />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function CategoricalProfile({ profile }: { profile: EmpiricalProfile }) {
  return (
    <div className="space-y-2 p-4">
      {profile.categories?.map((c) => (
        <div key={c.value}>
          <div className="flex justify-between text-[12px]">
            <span className="text-[#374151]">{c.value}</span>
            <span className="font-mono text-[#111827]">
              {c.count} ({fmtNum(c.pct, 1)}%)
            </span>
          </div>
          <div className="mt-1 h-1.5 bg-[#f3f4f6]">
            <div
              className="h-full bg-[#111827]"
              style={{ width: `${Math.min(100, c.pct)}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}
