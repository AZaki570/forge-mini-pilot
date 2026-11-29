"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Download } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { HeavyGate } from "@/components/HeavyGate";
import { InsightChart } from "@/components/InsightChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import {
  codebookForDataset,
  computeEmpiricalVariableProfile,
  exportCodebookCsv,
} from "@/lib/codebook";
import { downloadTextFile } from "@/lib/csv";
import { cached } from "@/lib/heavyCompute";
import { getGrain, getPatientView } from "@/lib/patientLevel";
import { histogramOption, timelineOption } from "@/lib/insightsCharts";
import { detectVariableShape, formatShapeDate, type BinaryShape, type DateShape } from "@/lib/variableShapes";
import { fmtNum } from "@/lib/stats";
import type { CodebookEntry, Dataset, EmpiricalProfile } from "@/lib/types";

function profilesFor(dataset: Dataset): Map<string, EmpiricalProfile | null> {
  return cached("dict-profiles", dataset, (d) => {
    // Rows are ICU days. A patient-level variable (age, sex) repeats on every day of a stay, so it is profiled on one
    // row per patient; a daily measurement is profiled over ICU days. Each profile says which.
    const view = getPatientView(d);
    const m = new Map<string, EmpiricalProfile | null>();
    for (const c of d.columns) {
      const patientLevel = Boolean(view && view.fixed.has(c.name));
      const profile = computeEmpiricalVariableProfile(patientLevel && view ? view.dataset : d, c.name);
      m.set(c.name, profile && view ? { ...profile, basis: patientLevel ? "patients" : "days" } : profile);
    }
    return m;
  });
}

const prepareProfiles = (d: Dataset) => {
  profilesFor(d);
};

/** Keyed by dataset id so the selection and domain filter reset when the cohort changes. */
export function VariableDictionaryView() {
  const { activeDataset } = useDataset();
  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder title="Mount a cohort to browse the variable dictionary" />
    );
  }
  return (
    <HeavyGate key={activeDataset.id} name="dict-profiles" dataset={activeDataset} prepare={prepareProfiles} title="Profiling every variable">
      <DictionaryBody />
    </HeavyGate>
  );
}

function DictionaryBody() {
  const { activeDataset, search } = useDataset();
  const [domain, setDomain] = useState<string>("ALL");
  const [selected, setSelected] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  const entries = useMemo(
    () => (activeDataset ? codebookForDataset(activeDataset) : []),
    [activeDataset],
  );

  const grain = activeDataset ? getGrain(activeDataset) : null;
  const profiles = useMemo(
    () => (activeDataset ? profilesFor(activeDataset) : new Map<string, EmpiricalProfile | null>()),
    [activeDataset],
  );

  // Only offer domains that actually occur in this dictionary.
  const domains = useMemo(() => {
    const counts = new Map<string, number>();
    for (const e of entries) counts.set(e.cdiscDomain, (counts.get(e.cdiscDomain) ?? 0) + 1);
    return [
      ["ALL", entries.length] as const,
      ...[...counts.entries()].sort((a, b) => b[1] - a[1]),
    ];
  }, [entries]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return entries.filter((e) => {
      if (domain !== "ALL" && e.cdiscDomain !== domain) return false;
      if (!q) return true;
      return (
        e.variable.toLowerCase().includes(q) ||
        e.label.toLowerCase().includes(q) ||
        (e.description ?? "").toLowerCase().includes(q) ||
        e.terminology.toLowerCase().includes(q)
      );
    });
  }, [entries, domain, search]);

  // Open on the first variable that has a useful profile, not an ID column.
  const firstUseful =
    filtered.find((e) => !/_id$/i.test(e.variable))?.variable ?? filtered[0]?.variable ?? null;
  const activeVar = selected ?? firstUseful;
  const activeIndex = Math.max(
    0,
    filtered.findIndex((e) => e.variable === activeVar),
  );
  const activeEntry = filtered[activeIndex];
  const profile = activeEntry ? profiles.get(activeEntry.variable) : null;

  const move = (delta: number) => {
    const next = filtered[Math.min(filtered.length - 1, Math.max(0, activeIndex + delta))];
    if (next) setSelected(next.variable);
  };

  // Keep the selected row visible when moving with the keyboard.
  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>('[aria-selected="true"]')
      ?.scrollIntoView({ block: "nearest" });
  }, [activeVar]);

  const exportCsv = () => {
    if (!activeDataset) return;
    downloadTextFile("securequery_codebook.csv", exportCodebookCsv(activeDataset, profiles));
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#f7f6fa]">
      {grain?.repeated && grain && (
        <p className="border-b border-[#e6e4eb] bg-[#f1ecf8] px-5 py-2 text-[13px] leading-relaxed text-[#3d2a63]">
          Each row is one day in the ICU for one {grain.entityPlural.replace(/s$/, "")}, not one {grain.entityPlural.replace(/s$/, "")}. Variables that stay the same within a {grain.entityPlural.replace(/s$/, "")} (such as age or sex) are summarised once per {grain.entityPlural.replace(/s$/, "")}; daily measurements are summarised over ICU days. Each profile says which.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 border-b border-[#e6e4eb] bg-white px-5 py-3">
        {domains.length > 2 && (
          <span className="mr-1 text-[13px] text-[#6b6875]">Domain</span>
        )}
        {domains.length > 2 && domains.map(([d, count]) => (
          <button
            key={d}
            type="button"
            onClick={() => setDomain(d)}
            aria-pressed={domain === d}
            className={`flex h-8 items-center gap-1.5 rounded-md px-3 text-[13px] font-semibold ${
              domain === d
                ? "bg-[#4e2a84] text-white"
                : "border border-[#e6e4eb] bg-white text-[#4e2a84] hover:bg-[#f7f6fa]"
            }`}
          >
            {d === "ALL" ? "All" : d}
            <span className={`text-[12px] font-medium tabular-nums ${domain === d ? "text-[#e6e4eb]" : "text-[#6b6875]"}`}>
              {count}
            </span>
          </button>
        ))}
        <button
          type="button"
          onClick={exportCsv}
          className="ml-auto flex h-9 items-center gap-2 rounded-lg border border-[#4e2a84] bg-white px-3.5 text-[13px] font-semibold text-[#4e2a84] hover:bg-[#f7f6fa]"
        >
          <Download className="h-4 w-4" aria-hidden />
          Export Codebook (.CSV)
        </button>
      </div>

      <div className="grid min-h-0 flex-1 grid-rows-[minmax(14rem,40%)_1fr] lg:grid-cols-[minmax(22rem,1fr)_1.2fr] lg:grid-rows-1">
        <div
          ref={listRef}
          className="min-h-0 overflow-auto border-b border-[#e6e4eb] bg-white lg:border-b-0 lg:border-r"
        >
          <div className="sticky top-0 z-10 flex items-baseline justify-between border-b border-[#eeebf3] bg-white px-4 py-2.5">
            <h3 className="text-[15px] font-semibold text-[#1c1a22]">Variables</h3>
            <span className="text-[13px] tabular-nums text-[#6b6875]">
              {filtered.length === entries.length
                ? `${entries.length} total`
                : `${filtered.length} of ${entries.length}`}
            </span>
          </div>
          <ul
            id={listboxId}
            role="listbox"
            aria-label="Variables"
            aria-activedescendant={
              activeEntry
                ? `${listboxId}-option-${encodeURIComponent(activeEntry.variable)}`
                : undefined
            }
            tabIndex={0}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") { event.preventDefault(); move(1); }
              else if (event.key === "ArrowUp") { event.preventDefault(); move(-1); }
              else if (event.key === "Home") { event.preventDefault(); move(-filtered.length); }
              else if (event.key === "End") { event.preventDefault(); move(filtered.length); }
            }}
            className="outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#4e2a84]"
          >
            {filtered.map((e) => {
              const isActive = activeEntry?.variable === e.variable;
              const missing = profiles.get(e.variable)?.missing ?? 0;
              return (
                <li
                  key={e.variable}
                  id={`${listboxId}-option-${encodeURIComponent(e.variable)}`}
                  role="option"
                  aria-selected={isActive}
                  onClick={() => setSelected(e.variable)}
                  className={`cursor-pointer border-t border-[#eeebf3] px-4 py-2 ${
                    isActive ? "bg-[#f1ecf8]" : "hover:bg-[#f7f6fa]"
                  }`}
                >
                  <div className="flex items-baseline justify-between gap-3">
                    <span
                      className={`truncate font-mono text-[13px] ${
                        isActive ? "font-semibold text-[#4e2a84]" : "text-[#1c1a22]"
                      }`}
                    >
                      {e.variable}
                    </span>
                    <span className="shrink-0 text-[12px] text-[#6b6875]">
                      {e.dataType || e.kind}
                      {missing > 0 && (
                        <span className="ml-2 text-[#b45309]">{missing} missing</span>
                      )}
                    </span>
                  </div>
                  {(e.description || e.label !== e.variable) && (
                    <p className="mt-0.5 truncate text-[13px] text-[#55525e]">
                      {e.description || e.label}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
          {filtered.length === 0 && (
            <p className="px-4 py-6 text-[14px] text-[#6b6875]">
              {search.trim()
                ? `No variables match "${search.trim()}". Search covers name, label, description and terminology.`
                : "No variables in this domain."}
            </p>
          )}
        </div>

        <div className="min-h-0 overflow-auto p-5">
          {activeEntry && (
            <>
              <div className="mb-3 flex items-center justify-between gap-3">
                <span className="text-[13px] tabular-nums text-[#6b6875]">
                  {activeIndex + 1} of {filtered.length}
                </span>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => move(-1)}
                    disabled={activeIndex === 0}
                    aria-label="Previous variable"
                    className="flex h-8 w-8 items-center justify-center rounded-md border border-[#e6e4eb] bg-white text-[#3d3a45] hover:border-[#4e2a84] disabled:opacity-40"
                  >
                    <ChevronUp className="h-4 w-4" aria-hidden />
                  </button>
                  <button
                    type="button"
                    onClick={() => move(1)}
                    disabled={activeIndex === filtered.length - 1}
                    aria-label="Next variable"
                    className="flex h-8 w-8 items-center justify-center rounded-md border border-[#e6e4eb] bg-white text-[#3d3a45] hover:border-[#4e2a84] disabled:opacity-40"
                  >
                    <ChevronDown className="h-4 w-4" aria-hidden />
                  </button>
                </div>
              </div>
              <VariableDetailCard entry={activeEntry} profile={profile ?? null} dataset={activeDataset!} />
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function VariableDetailCard({
  entry,
  profile,
  dataset,
}: {
  entry: CodebookEntry;
  profile: EmpiricalProfile | null;
  dataset: Dataset;
}) {
  const shape = useMemo(() => detectVariableShape(dataset, entry.variable), [dataset, entry.variable]);
  const repeatedRows = useMemo(() => getGrain(dataset).repeated, [dataset]);
  const isEmpty = (v: string | undefined) =>
    !v || v === "\u2014" || v === "-" || v === "Not in uploaded dictionary" || v === "Add row to dictionary CSV";
  const fields: [string, string | undefined][] = [
    ["Units / values", entry.unitsOrValues ?? entry.unit],
    ["Level", explainLevel(entry.level, repeatedRows)],
    ["CDISC SDTM domain", entry.cdiscDomain],
    ["Terminology", entry.terminology],
    ["Clinical unit", entry.unit],
    ["Reference range", entry.referenceRange],
    ["Collection method", entry.collectionMethod],
    ["eCRF validation", entry.validationRule],
  ];
  const filled = fields.filter(([, v]) => !isEmpty(v));
  const description =
    entry.description || (entry.label !== entry.variable ? entry.label : undefined);
  const isIdentifier = isIdentifierVariable(entry.variable, description);

  return (
    <article className="overflow-hidden rounded-lg border border-[#e6e4eb] bg-white">
      <header className="space-y-1.5 border-b border-[#eeebf3] px-5 py-4">
        <div className="flex items-center gap-2.5">
          <h3 className="font-mono text-[20px] font-medium text-[#4e2a84]">{entry.variable}</h3>
          <span className="rounded-md bg-[#eeebf3] px-2 py-0.5 text-[12px] text-[#3d3a45]">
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
      {isIdentifier && profile?.kind === "categorical" ? (
        <CategoricalProfile
          key={entry.variable}
          profile={profile}
          dataType={entry.dataType}
          isIdentifier
        />
      ) : shape?.shape === "binary" ? (
        <BinaryProfile shape={shape} />
      ) : shape?.shape === "date" ? (
        <DateProfile shape={shape} />
      ) : !profile ? (
        <p className="p-5 text-[13px] text-[#6b6875]">No empirical profile.</p>
      ) : profile.kind === "categorical" ? (
        <CategoricalProfile
          key={entry.variable}
          profile={profile}
          dataType={entry.dataType}
          isIdentifier={isIdentifier}
        />
      ) : (
        <ContinuousProfile profile={profile} />
      )}
    </article>
  );
}

function isIdentifierVariable(variable: string, description?: string): boolean {
  const name = variable.trim();
  return (
    /(?:^|[_\W])(?:id|identifier)$/i.test(name) ||
    /^(?:id|usubjid|subjid|(?:patient|subject|participant|record|visit|cohort)_?(?:id|identifier))$/i.test(name) ||
    /[a-z0-9](?:Id|ID)$/.test(name) ||
    /\bidentifier\b|\b(?:patient|subject|participant|record|visit)\s+ID\b/i.test(description ?? "")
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
        Empirical profiling (N={profile.n}{profile.basis === "patients" ? " patients" : profile.basis === "days" ? " ICU days" : ""}, missing={profile.missing}) · 95% CI{" "}
        <span className="text-[#1c1a22]">
          [{fmtNum(profile.ci95![0], 2)}, {fmtNum(profile.ci95![1], 2)}]
        </span>{" "}
        · Outliers (&gt;1.5×IQR):{" "}
        <span className="text-[#1c1a22]">{profile.outlierCount}</span>
      </p>
      <div className="mb-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {cells.map(([label, val]) => (
          <div key={label} className="rounded-lg bg-[#f7f6fa] px-3 py-2.5">
            <div className="text-[12px] text-[#6b6875]">{label}</div>
            <div className="text-[18px] font-bold tabular-nums text-[#1c1a22]">{val}</div>
          </div>
        ))}
      </div>
      <InsightChart
        option={histogramOption({ histogram: profile.histogram ?? [] })}
        height={160}
        label="Histogram of this variable"
      />
    </div>
  );
}

function CategoricalProfile({
  profile,
  dataType,
  isIdentifier,
}: {
  profile: EmpiricalProfile;
  dataType?: string;
  isIdentifier: boolean;
}) {
  const [showAll, setShowAll] = useState(false);
  const [page, setPage] = useState(0);
  const categories = profile.categories ?? [];
  const isString = dataType?.toLowerCase() === "string";
  const pageSize = 25;
  const pageCount = Math.ceil(categories.length / pageSize);
  const visible = showAll
    ? categories.slice(page * pageSize, (page + 1) * pageSize)
    : categories.slice(0, 8);
  const leastFrequent = categories[categories.length - 1]?.count ?? 0;
  const mostFrequent = categories[0]?.count ?? 0;
  const frequencySummary =
    leastFrequent === mostFrequent
      ? `Each identifier appears ${mostFrequent === 1 ? "once" : `${mostFrequent} times`}.`
      : `Identifiers appear ${leastFrequent}–${mostFrequent} times across rows.`;

  return (
    <section className="p-5" aria-label={isString ? "String value summary" : "Category distribution"}>
      <div className="mb-4 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-[#55525e]">
        <span><strong className="font-semibold text-[#1c1a22]">{profile.n.toLocaleString("en-US")}</strong> {profile.basis === "patients" ? "patients" : profile.basis === "days" ? "ICU days" : ""} observed</span>
        <span><strong className="font-semibold text-[#1c1a22]">{categories.length.toLocaleString("en-US")}</strong> distinct {isIdentifier ? "identifiers" : isString ? "values" : "categories"}</span>
        <span><strong className="font-semibold text-[#1c1a22]">{profile.missing.toLocaleString("en-US")}</strong> missing</span>
      </div>

      {categories.length === 0 ? (
        <p className="text-[13px] text-[#6b6875]">No non-missing values to summarize.</p>
      ) : (
        <>
          <div className="mb-2 flex items-baseline justify-between gap-3">
            <h4 className="text-[13px] font-semibold text-[#1c1a22]">
              {isIdentifier ? "Identifier summary" : isString ? "Most frequent values" : "Category distribution"}
            </h4>
            {!isIdentifier && <span className="text-[12px] text-[#6b6875]">Share of observed values</span>}
          </div>

          {isIdentifier ? (
            <p className="text-[13px] text-[#55525e]">
              {frequencySummary} Identifier values are hidden here.
            </p>
          ) : (
            <div className={showAll ? "max-h-80 space-y-3 overflow-y-auto pr-2" : "space-y-3"}>
              {visible.map((c) => (
                <div key={c.value}>
                  <div className="flex items-start justify-between gap-3 text-[13px]">
                    <span className="min-w-0 break-words text-[#3d3a45]">{c.value}</span>
                    <span className="shrink-0 tabular-nums text-[#1c1a22]">
                      {c.count.toLocaleString("en-US")} ({fmtNum(c.pct, 1)}%)
                    </span>
                  </div>
                  <div className="mt-1 h-2 overflow-hidden rounded-full bg-[#eeebf3]" aria-hidden="true">
                    <div
                      className="h-full rounded-full bg-[#4e2a84]"
                      style={{ width: `${Math.min(100, c.pct)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}

          {!isIdentifier && categories.length > 8 && (
            showAll ? (
              <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                <button
                  type="button"
                  disabled={page === 0}
                  onClick={() => setPage((current) => Math.max(0, current - 1))}
                  className="min-h-9 rounded-md border border-[#e6e4eb] px-3 text-[13px] font-semibold text-[#3d3a45] hover:bg-[#f7f6fa] disabled:opacity-50"
                >
                  Previous
                </button>
                <span aria-live="polite" className="text-[12px] tabular-nums text-[#6b6875]">
                  Values {page * pageSize + 1}–{Math.min((page + 1) * pageSize, categories.length)} of {categories.length.toLocaleString("en-US")}
                </span>
                <button
                  type="button"
                  disabled={page >= pageCount - 1}
                  onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
                  className="min-h-9 rounded-md border border-[#e6e4eb] px-3 text-[13px] font-semibold text-[#3d3a45] hover:bg-[#f7f6fa] disabled:opacity-50"
                >
                  Next
                </button>
                <button
                  type="button"
                  onClick={() => { setShowAll(false); setPage(0); }}
                  className="min-h-9 rounded-md px-2 text-[13px] font-semibold text-[#4e2a84] underline decoration-[#c9b8e6] underline-offset-4 hover:bg-[#f7f6fa]"
                >
                  Back to top 8
                </button>
              </div>
            ) : (
              <button
                type="button"
                aria-expanded={false}
                onClick={() => { setShowAll(true); setPage(0); }}
                className="mt-4 min-h-9 rounded-md px-2 text-[13px] font-semibold text-[#4e2a84] underline decoration-[#c9b8e6] underline-offset-4 hover:bg-[#f7f6fa]"
              >
                Browse all {categories.length.toLocaleString("en-US")} values
              </button>
            )
          )}
        </>
      )}
    </section>
  );
}

const BINARY_COLORS = ["#2a78d6", "#eb6834"];

function BinaryProfile({ shape }: { shape: BinaryShape }) {
  const [a, b] = shape.groups as [BinaryShape["groups"][number], BinaryShape["groups"][number]];
  return (
    <div className="space-y-4 p-5">
      <p className="text-[13px] text-[#6b6875]">
        Two possible values across {shape.n.toLocaleString("en-US")} recorded
        {shape.missing > 0 ? `, ${shape.missing.toLocaleString("en-US")} left blank` : ""}.
      </p>
      <div
        role="img"
        aria-label={`${a.label} ${fmtNum(a.pct, 1)} percent, ${b.label} ${fmtNum(b.pct, 1)} percent`}
        className="flex h-9 w-full overflow-hidden rounded-lg"
      >
        {[a, b].map((g, i) => (
          <div
            key={g.raw}
            title={`${g.label}: ${g.count.toLocaleString("en-US")}`}
            className="flex items-center justify-center text-[13px] font-semibold tabular-nums text-white"
            style={{ width: `${g.pct}%`, background: BINARY_COLORS[i], minWidth: g.pct > 0 ? 2 : 0 }}
          >
            {g.pct >= 12 ? `${fmtNum(g.pct, 1)}%` : ""}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2.5">
        {[a, b].map((g, i) => (
          <div key={g.raw} className="rounded-lg bg-[#f7f6fa] px-3 py-2.5">
            <div className="flex items-center gap-2 text-[12px] text-[#6b6875]">
              <span aria-hidden className="h-2.5 w-2.5 rounded-sm" style={{ background: BINARY_COLORS[i] }} />
              {g.label}
            </div>
            <div className="text-[18px] font-bold tabular-nums text-[#1c1a22]">
              {g.count.toLocaleString("en-US")}
              <span className="ml-1.5 text-[13px] font-medium text-[#6b6875]">{fmtNum(g.pct, 1)}%</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function DateProfile({ shape }: { shape: DateShape }) {
  const span =
    shape.spanDays >= 730
      ? `${fmtNum(shape.spanDays / 365.25, 1)} years`
      : shape.spanDays >= 60
        ? `${Math.round(shape.spanDays / 30.44)} months`
        : `${shape.spanDays + 1} days`;
  const cells: [string, string][] = [
    ["Earliest", formatShapeDate(shape.min)],
    ["Latest", formatShapeDate(shape.max)],
    ["Time covered", span],
    ["Distinct dates", shape.distinctDays.toLocaleString("en-US")],
  ];
  return (
    <div className="p-5">
      <div className="mb-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {cells.map(([label, val]) => (
          <div key={label} className="rounded-lg bg-[#f7f6fa] px-3 py-2.5">
            <div className="text-[12px] text-[#6b6875]">{label}</div>
            <div className="text-[16px] font-bold tabular-nums text-[#1c1a22]">{val}</div>
          </div>
        ))}
      </div>
      <p className="mb-1 text-[12px] text-[#6b6875]">
        Records per {shape.unit}
        {shape.missing > 0 ? ` · ${shape.missing.toLocaleString("en-US")} without a date` : ""}
      </p>
      <InsightChart
        option={timelineOption(shape.bins)}
        height={160}
        label={`Records per ${shape.unit} for this date variable`}
      />
    </div>
  );
}

/** In a one-row-per-day table every column has a value on every row; say what that means for each level. */
function explainLevel(level: string | undefined, repeatedRows: boolean): string | undefined {
  if (!level || !repeatedRows) return level;
  const key = level.trim().toLowerCase();
  if (key.startsWith("patient")) return `${level}: one value per patient, repeated on each of their daily rows`;
  if (key.startsWith("visit") || key.startsWith("stay") || key.startsWith("encounter")) {
    return `${level}: one value per ICU stay, repeated on each daily row`;
  }
  if (key.startsWith("day")) return `${level}: recorded separately on each ICU day`;
  return level;
}
