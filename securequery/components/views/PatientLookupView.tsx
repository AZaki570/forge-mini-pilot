"use client";

import { useDeferredValue, useId, useMemo, useState } from "react";
import { HeavyGate } from "@/components/HeavyGate";
import { IdCombobox } from "@/components/IdCombobox";
import { PatientAnalysis } from "@/components/PatientAnalysis";
import { Search, SquareTerminal, X } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { AnalysisChart } from "@/components/AnalysisChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { codebookForDataset } from "@/lib/codebook";
import { cached } from "@/lib/heavyCompute";
import { countMatchingIds, countPatients, findIdColumn, lookupPatient, patientSql, suggestIds } from "@/lib/patientLookup";
import { sandboxChartResult, stashSandboxDraft, type SandboxRun } from "@/lib/sandbox";
import type { Dataset, DatasetRecord } from "@/lib/types";

const patientCountFor = (dataset: Dataset, idColumn: string) =>
  cached(`patient-count:${idColumn}`, dataset, (d) => countPatients(d, idColumn));

const preparePatients = (d: Dataset) => {
  const id = findIdColumn(d);
  if (id) patientCountFor(d, id);
};

export function PatientLookupView() {
  const { activeDataset } = useDataset();
  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder
        title="Import a cohort to look up a patient"
        description="Enter a patient ID to see that patient's attributes and how their measurements change over time."
      />
    );
  }
  // Remount per cohort so a typed ID never carries over to a different dataset.
  return (
    <HeavyGate key={activeDataset.id} name="patient-count" dataset={activeDataset} prepare={preparePatients} title="Indexing patients">
      <Lookup dataset={activeDataset} />
    </HeavyGate>
  );
}

const show = (v: unknown) => (v === "" || v === null || v === undefined ? "—" : String(v));

function Lookup({ dataset }: { dataset: Dataset }) {
  const { setNav } = useDataset();
  const listId = useId();
  const idColumn = useMemo(() => findIdColumn(dataset), [dataset]);
  const [input, setInput] = useState("");
  const [submitted, setSubmitted] = useState<string | null>(null);
  const [trendColumn, setTrendColumn] = useState<string | null>(null);

  const [recent, setRecent] = useState<string[]>([]);
  const samples = useMemo(() => (idColumn ? suggestIds(dataset, idColumn, "", 5) : []), [dataset, idColumn]);
  const commit = (raw: string) => {
    const id = raw.trim();
    setInput(id);
    setSubmitted(id || null);
    setTrendColumn(null);
    if (id && lookupPatient(dataset, idColumn ?? "", id)) {
      setRecent((prev) => [id, ...prev.filter((x) => x !== id)].slice(0, 5));
    }
  };

  const entries = useMemo(() => new Map(codebookForDataset(dataset).map((e) => [e.variable, e])), [dataset]);
  const patientCount = useMemo(() => (idColumn ? patientCountFor(dataset, idColumn) : 0), [dataset, idColumn]);
  // Typing stays responsive on big cohorts: suggestions scan every row, so they follow a deferred copy of the text.
  const typed = useDeferredValue(input);
  const suggestions = useMemo(() => (idColumn ? suggestIds(dataset, idColumn, typed, 50) : []), [dataset, idColumn, typed]);
  const matchCount = useMemo(() => (idColumn ? countMatchingIds(dataset, idColumn, typed) : 0), [dataset, idColumn, typed]);
  const record = useMemo(
    () => (idColumn && submitted ? lookupPatient(dataset, idColumn, submitted) : null),
    [dataset, idColumn, submitted],
  );

  const label = (column: string) => entries.get(column)?.label || column.replace(/_/g, " ");
  const unit = (column: string) => {
    const u = entries.get(column)?.unit?.trim();
    return u && !/^(—|-|numeric|integer|categorical|binary|string|date)$/i.test(u) ? u : undefined;
  };

  const numericVarying = record
    ? record.varying.filter((c) => {
        const vals = record.rows.map((r) => r[c]).filter((v) => v !== "" && v !== null && v !== undefined);
        return vals.length >= 2 && vals.every((v) => typeof v === "number" || (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))));
      })
    : [];
  const activeTrend = trendColumn && numericVarying.includes(trendColumn) ? trendColumn : (numericVarying.find((c) => !/(^|_)(day|days|index|row|time|hour)s?$/i.test(c)) ?? numericVarying[0] ?? null);
  const trend = useTrend(record?.rows ?? null, activeTrend, label, record?.orderedBy ?? null);

  if (!idColumn) {
    return (
      <div className="p-8 text-[15px] text-[#55525e]">
        This cohort has no patient ID column (a column named like <span className="font-mono">patient_id</span>), so there is
        nothing to look up.
      </div>
    );
  }

  return (
    <div className="h-full overflow-y-auto bg-[#f7f6fa]">
      <div className="mx-auto max-w-7xl space-y-5 px-6 py-6">
        <section aria-label="Find a patient" className="rounded-xl border border-[#e6e4eb] bg-white p-5 shadow-[0_1px_2px_rgba(28,26,34,0.04)]">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h2 className="text-[18px] font-semibold text-[#1c1a22]">Patient lookup</h2>
            <p className="text-[13px] text-[#6b6875]">
              {patientCount.toLocaleString()} patients in this cohort
            </p>
          </div>
          <p className="mt-1 max-w-3xl text-[14px] leading-relaxed text-[#55525e]">
            See everything recorded for one patient: their fixed details, how their measurements changed from one ICU
            day to the next, and a chat that answers questions about that patient only.
          </p>
          <ol className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-[13px] text-[#55525e]" aria-label="How it works">
            {["Enter or pick a patient ID", "Review their details and daily measurements", "Ask a question about them"].map((step, i) => (
              <li key={step} className="flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[#f1ecf8] text-[12px] font-semibold text-[#4e2a84]" aria-hidden>
                  {i + 1}
                </span>
                {step}
              </li>
            ))}
          </ol>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              commit(input);
            }}
            className="mt-3 flex flex-wrap items-end gap-3"
          >
            <IdCombobox
              label="Patient ID"
              value={input}
              onChange={setInput}
              onCommit={commit}
              options={suggestions}
              totalMatches={matchCount}
            />
            <button
              type="submit"
              className="inline-flex h-11 items-center gap-1.5 rounded-lg bg-[#4e2a84] px-5 text-[14px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            >
              <Search className="h-4 w-4" aria-hidden />
              Look up
            </button>
            {submitted && (
              <button
                type="button"
                onClick={() => {
                  setInput("");
                  setSubmitted(null);
                  setTrendColumn(null);
                }}
                className="inline-flex h-11 items-center gap-1.5 rounded-lg border border-[#d4d0dd] bg-white px-4 text-[14px] font-medium text-[#3d3a45] hover:border-[#4e2a84]"
              >
                <X className="h-4 w-4" aria-hidden />
                Clear
              </button>
            )}
          </form>
          <IdShortcuts title={recent.length > 0 ? "Recent" : "Try one"} ids={recent.length > 0 ? recent : samples} current={submitted} onPick={commit} />
          <p className="mt-3 text-[12.5px] text-[#6b6875]">
            Type part of an ID to narrow the list, then press Enter or choose one. Capital letters and extra spaces don&apos;t matter.
          </p>
        </section>

        {!submitted ? (
          <section aria-label="What you will see" className="grid gap-3 sm:grid-cols-3">
            {[
              ["Patient details", "Facts that stay the same for the whole stay, such as age, sex and diagnosis."],
              ["Day-by-day measurements", "A chart and table of each measurement for every ICU day, in order."],
              ["Ask about this patient", "Ask in plain English. The server limits analysis to this patient's rows, and a second check normally reviews the answer."],
            ].map(([title, body]) => (
              <div key={title} className="rounded-lg border border-[#e6e4eb] bg-white px-4 py-3">
                <h3 className="text-[13.5px] font-semibold text-[#1c1a22]">{title}</h3>
                <p className="mt-1 text-[13px] leading-relaxed text-[#55525e]">{body}</p>
              </div>
            ))}
          </section>
        ) : !record ? (
          <div role="status" className="rounded-lg border border-[#e6e4eb] bg-white px-4 py-4 text-[14px] text-[#3d3a45]">
            <p>
              No patient with ID <span className="font-mono">{submitted}</span> in this cohort. Check the spelling, or pick one of the IDs below.
            </p>
            {suggestions.length > 0 && (
              <p className="mt-2 text-[13px] text-[#6b6875]">
                Similar IDs:{" "}
                {suggestions.map((s, i) => (
                  <span key={s}>
                    {i > 0 && ", "}
                    <button
                      type="button"
                      onClick={() => {
                        setInput(s);
                        setSubmitted(s);
                      }}
                      className="font-mono text-[#4e2a84] hover:underline"
                    >
                      {s}
                    </button>
                  </span>
                ))}
              </p>
            )}
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-[18px] font-semibold text-[#1c1a22]">
                <span className="font-mono" translate="no">{record.id}</span>
                <span className="ml-3 text-[14px] font-normal text-[#55525e]">
                  {record.rows.length} {record.rows.length === 1 ? "recorded day" : "recorded days"} (one row per day)
                </span>
              </h2>
              <button
                type="button"
                title="Opens a query for this patient that you can edit and run"
                onClick={() => {
                  stashSandboxDraft(patientSql(idColumn, record.id));
                  setNav("sandbox");
                }}
                className="inline-flex items-center gap-1.5 rounded-md border border-[#d4d0dd] bg-white px-2.5 py-1.5 text-[13px] font-medium text-[#3d3a45] hover:border-[#4e2a84]"
              >
                <SquareTerminal className="h-3.5 w-3.5" aria-hidden />
                Open in SQL sandbox
              </button>
            </div>

            <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start">
              <div className="min-w-0 space-y-5">
              {record.fixed.length > 0 && (
                <section aria-labelledby={`${listId}-fixed`} className="rounded-lg border border-[#e6e4eb] bg-white p-4">
                  <h3 id={`${listId}-fixed`} className="text-[13px] font-semibold text-[#1c1a22]">
                    Patient details
                    <span className="ml-2 text-[12px] font-normal text-[#6b6875]">the same on every day</span>
                  </h3>
                  <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
                    {record.fixed.map(({ column, value }) => (
                      <div key={column} className="min-w-0">
                        <dt className="break-words text-[12px] text-[#6b6875]" title={entries.get(column)?.description || column}>
                          {label(column)}
                        </dt>
                        <dd className="mt-0.5 text-[14px] font-medium tabular-nums text-[#1c1a22]">
                          {show(value)}
                          {unit(column) && (
                            <span className="ml-1 text-[12px] font-normal text-[#6b6875]">{unit(column)}</span>
                          )}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </section>
              )}

              {record.varying.length > 0 && record.rows.length > 1 && (
                <section className="rounded-lg border border-[#e6e4eb] bg-white">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#eeebf3] px-4 py-3">
                    <h3 className="text-[13px] font-semibold text-[#1c1a22]">
                      {record.orderedBy ? "Day-by-day measurements" : "Measurements by row"}
                      <span className="ml-2 text-[12px] font-normal text-[#6b6875]">
                        {record.orderedBy ? `one row per day, sorted by ${label(record.orderedBy)}` : "in the order they appear in the file"}
                      </span>
                    </h3>
                    {numericVarying.length > 0 && (
                      <label className="flex items-center gap-2 text-[13px] text-[#55525e]">
                        Chart measurement
                        <select
                          value={activeTrend ?? ""}
                          onChange={(e) => setTrendColumn(e.target.value)}
                          className="h-8 rounded-md border border-[#d4d0dd] bg-white px-2 text-[13px] text-[#1c1a22]"
                        >
                          {numericVarying.map((c) => (
                            <option key={c} value={c}>
                              {label(c)}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </div>
                  {trend && (
                    <div className="h-[260px] border-b border-[#eeebf3] p-3">
                      <AnalysisChart result={trend} chartKind="LINE" engine="echarts" />
                    </div>
                  )}
                  <div className="max-h-[420px] overflow-auto">
                    <table className="w-full border-separate border-spacing-0 text-left text-[13px]" translate="no">
                      <thead>
                        <tr>
                          <th scope="col" className="sticky top-0 z-10 w-10 border-b border-[#e6e4eb] bg-[#f7f6fa] px-3 py-2 text-right text-[12px] font-medium text-[#6b6875]">
                            Day
                          </th>
                          {record.varying.map((c) => (
                            <th key={c} scope="col" title={c} className="sticky top-0 z-10 whitespace-nowrap border-b border-[#e6e4eb] bg-[#f7f6fa] px-3 py-2 font-semibold text-[#1c1a22]">
                              {label(c)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {record.rows.map((row: DatasetRecord, i) => (
                          <tr key={i} className="hover:bg-[#faf9fc]">
                            <td className="border-b border-[#f0eef4] px-3 py-1.5 text-right text-[12px] tabular-nums text-[#6b6875]">{i + 1}</td>
                            {record.varying.map((c) => (
                              <td
                                key={c}
                                className={`border-b border-[#f0eef4] px-3 py-1.5 ${typeof row[c] === "number" ? "text-right tabular-nums" : ""} ${
                                  row[c] === "" || row[c] === null || row[c] === undefined ? "text-[#9a97a3]" : "text-[#1c1a22]"
                                }`}
                              >
                                {show(row[c])}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
              </div>
              <div className="lg:sticky lg:top-4">
                <PatientAnalysis
                  key={`${dataset.id}:${record.id}`}
                  dataset={dataset}
                  idColumn={idColumn}
                  patientId={record.id}
                  measures={numericVarying.filter((c) => !/(^|_)(day|days|index|row|time|hour)s?$/i.test(c)).map((c) => label(c))}
                />
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** A one-series line over the patient's rows in file order (row 1, 2, …). */
function useTrend(
  rows: DatasetRecord[] | null,
  column: string | null,
  label: (c: string) => string,
  orderedBy: string | null,
) {
  return useMemo(() => {
    if (!rows || !column || rows.length < 2) return null;
    const run: SandboxRun = {
      status: "success",
      columns: ["row", column],
      rows: rows.map((r, i) => {
        const v = r[column];
        const n = v === "" || v === null || v === undefined ? null : Number(v);
        return { row: i + 1, [column]: n !== null && Number.isFinite(n) ? n : null };
      }),
      row_count: rows.length,
      truncated: false,
      elapsed_ms: 0,
    };
    const chart = sandboxChartResult("", run);
    return chart ? { ...chart, chartXLabel: orderedBy ? `Row (by ${label(orderedBy)})` : "Row", chartYLabel: label(column), chartTitle: label(column) } : null;
  }, [rows, column, label, orderedBy]);
}

/** One-click IDs under the search box: recent lookups, or a few sample IDs before anything was looked up. */
function IdShortcuts({ title, ids, current, onPick }: { title: string; ids: string[]; current: string | null; onPick: (id: string) => void }) {
  if (ids.length === 0) return null;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2">
      <span className="text-[12px] font-semibold uppercase tracking-wide text-[#6b6875]">{title}</span>
      {ids.map((id) => (
        <button
          key={id}
          type="button"
          onClick={() => onPick(id)}
          aria-pressed={current === id}
          translate="no"
          className={`rounded-full border px-3 py-1 font-mono text-[12.5px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
            current === id ? "border-[#4e2a84] bg-[#f3effa] text-[#4e2a84]" : "border-[#e6e4eb] bg-[#faf9fc] text-[#3d3a45] hover:border-[#c9b8e6]"
          }`}
        >
          {id}
        </button>
      ))}
    </div>
  );
}
