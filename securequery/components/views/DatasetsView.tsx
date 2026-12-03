"use client";

import { BROWSER_STORAGE_ALLOWED } from "@/lib/storagePolicy";
import { BookOpen, FileText, Trash2, Upload, X } from "lucide-react";
import { useDeferredValue, useMemo, useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { filterRowsBySearch } from "@/lib/csv";
import { getGrain } from "@/lib/patientLevel";

export function DatasetsView() {
  const {
    datasets,
    activeId,
    setActiveId,
    activeDataset,
    openImportModal,
    removeDataset,
    setRemember,
    storageNotice,
    dismissStorageNotice,
    search,
  } = useDataset();
  const [dragOver, setDragOver] = useState(false);

  // Typing stays responsive on big cohorts: the filter runs on a deferred copy of the search text.
  const deferredSearch = useDeferredValue(search);
  const matches = useMemo(() => {
    if (!activeDataset) return [];
    return filterRowsBySearch(activeDataset.rows, activeDataset.columns, deferredSearch);
  }, [activeDataset, deferredSearch]);
  const filtered = useMemo(() => matches.slice(0, 25), [matches]);

  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder
        title="No cohort mounted"
        description="Import a cohort CSV together with its data dictionary CSV. Both files are parsed in your browser and kept in this tab only, unless you choose to remember a dataset on this device."
      />
    );
  }

  const fileStem = (name: string) =>
    name.replace(/\.csv$/i, "").replace(/\s*\(\d+\)$/, "");

  return (
    <div className="h-full min-h-0 space-y-6 overflow-y-auto bg-[#f7f6fa] p-6">
      {storageNotice && (
        <div role="alert" className="flex items-start justify-between gap-3 rounded-lg border border-[#f0d9a8] bg-[#fdf3e1] px-3.5 py-2.5 text-[13px] text-[#6b4a0a]">
          <span>{storageNotice}</span>
          <button type="button" onClick={dismissStorageNotice} aria-label="Dismiss" className="shrink-0 rounded p-0.5 hover:bg-[#f5e3bd]">
            <X className="h-4 w-4" aria-hidden />
          </button>
        </div>
      )}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight text-[#1c1a22]">Datasets</h1>
          <p className="mt-1 text-[14px] text-[#55525e]">
            Your mounted cohorts. Pick one to make it active everywhere in the app.
          </p>
        </div>
        <button
          type="button"
          onClick={openImportModal}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            openImportModal();
          }}
          className={`flex h-11 items-center gap-2.5 rounded-lg border-2 border-dashed px-[18px] text-[14px] font-semibold text-[#4e2a84] ${
            dragOver ? "border-[#4e2a84] bg-[#f1ecf8]" : "border-[#c9b8e6] bg-white hover:border-[#4e2a84]"
          }`}
        >
          <Upload className="h-[18px] w-[18px]" />
          Import Cohort + Data Dictionary
        </button>
      </div>

      <section>
        <div className="mb-2.5 flex flex-wrap items-baseline gap-2.5">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">Mounted datasets</h2>
          <span className="text-[13px] text-[#6b6875]">
            {BROWSER_STORAGE_ALLOWED
              ? "Kept in this tab unless remembered. Original files stay on your device."
              : "Kept in this tab only; nothing is stored in this browser. Original files stay on your device."}
          </span>
        </div>
        <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {datasets.map((d) => {
            const active = d.id === activeId;
            return (
              <div key={d.id} className="group relative">
              <button
                type="button"
                aria-pressed={active}
                onClick={() => setActiveId(d.id)}
                className={`flex w-full flex-col gap-3 rounded-lg bg-white p-[18px] pb-14 text-left ${
                  active
                    ? "border-2 border-[#4e2a84] shadow-[0_2px_8px_rgba(78,42,132,0.10)]"
                    : "border border-[#e6e4eb] hover:border-[#c9b8e6]"
                }`}
              >
                <span className="flex items-center justify-between gap-2">
                  <span
                    title={fileStem(d.fileName || d.name)}
                    className="min-w-0 break-words text-[18px] font-bold leading-tight text-[#1c1a22] [overflow-wrap:anywhere]"
                  >
                    {fileStem(d.fileName || d.name)}
                  </span>
                  {active && (
                    <span className="text-[13px] font-semibold text-[#4e2a84]">
                      Active
                    </span>
                  )}
                </span>
                <span className="flex flex-col gap-1.5 text-[13px] text-[#55525e]">
                  <span className="flex items-center gap-2">
                    <FileText className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">Cohort: {d.fileName}</span>
                  </span>
                  <span className="flex items-center gap-2">
                    <BookOpen className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">Dictionary: {d.dictionaryFileName || "\u2014"}</span>
                  </span>
                </span>
                <span className="text-[13px] tabular-nums text-[#3d3a45]">
                  {d.rows.length.toLocaleString("en-US")} {getGrain(d).repeated ? "ICU days (one row per day)" : "rows"}, {d.columns.length} variables
                </span>
              </button>
              {BROWSER_STORAGE_ALLOWED ? (
              <button
                type="button"
                role="switch"
                aria-checked={d.remember === true}
                onClick={() => setRemember(d.id, d.remember !== true)}
                title={
                  d.remember
                    ? "Stored unencrypted in this browser. Turn off to delete the stored copy, history and pins."
                    : "Keep this dataset, its history and pins in this browser. Stored unencrypted."
                }
                className="absolute bottom-3 left-[18px] flex items-center gap-2 rounded-md py-1 text-[13px] text-[#3d3a45] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
              >
                <span
                  aria-hidden="true"
                  className={`relative inline-block h-4 w-7 shrink-0 rounded-full motion-safe:transition-colors ${d.remember ? "bg-[#4e2a84]" : "bg-[#b9b5c4]"}`}
                >
                  <span className={`absolute top-0.5 h-3 w-3 rounded-full bg-white motion-safe:transition-all ${d.remember ? "left-3.5" : "left-0.5"}`} />
                </span>
                Remember on this device
              </button>
              ) : null}
              <button
                type="button"
                aria-label={`Remove ${fileStem(d.fileName || d.name)}`}
                title={d.remember ? "Remove and delete the stored copy" : "Remove from this session"}
                onClick={() => {
                  if (
                    window.confirm(
                      `Remove "${fileStem(d.fileName || d.name)}" from this session${d.remember ? " and delete its copy stored on this device" : ""}? Your original files are not deleted.`,
                    )
                  ) {
                    removeDataset(d.id);
                  }
                }}
                className="absolute bottom-3 right-3 flex h-8 w-8 items-center justify-center rounded-lg text-[#6b6875] opacity-0 hover:bg-[#fef2f2] hover:text-[#b91c1c] focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
              >
                <Trash2 className="h-4 w-4" aria-hidden />
              </button>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <div className="mb-2.5 flex flex-wrap items-baseline gap-2.5">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">Cohort row preview</h2>
          <span className="text-[13px] text-[#6b6875]">
            {search.trim()
              ? `${matches.length.toLocaleString("en-US")} of ${activeDataset.rows.length.toLocaleString("en-US")} rows match "${search.trim()}"${matches.length > filtered.length ? `, showing first ${filtered.length}` : ""}`
              : `First ${filtered.length} of ${activeDataset.rows.length.toLocaleString("en-US")} rows`}
          </span>
        </div>
        <div className="overflow-x-auto rounded-lg border border-[#e6e4eb] bg-white">
          <table className="w-full text-left text-[14px]">
            <thead className="sticky top-0 bg-[#f7f6fa]">
              <tr>
                {activeDataset.columns.map((c) => (
                  <th
                    key={c.name}
                    scope="col"
                    className={`whitespace-nowrap px-3.5 py-2.5 text-[12px] font-semibold text-[#55525e] ${
                      c.kind === "continuous" ? "text-right" : ""
                    }`}
                  >
                    {c.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.map((row, rowIndex) => (
                <tr
                  key={rowIndex}
                  className="border-t border-[#eeebf3] even:bg-[#f7f6fa] hover:bg-[#f7f6fa]"
                >
                  {activeDataset.columns.map((c) => (
                    <td
                      key={c.name}
                      className={`whitespace-nowrap px-3.5 py-2 text-[#1c1a22] ${
                        c.kind === "continuous" ? "text-right tabular-nums" : ""
                      }`}
                    >
                      {String(row[c.name] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {filtered.length === 0 && (
            <p className="px-4 py-6 text-[14px] text-[#6b6875]">
              No rows contain &quot;{search.trim()}&quot; in any column. Clear the filter to see all rows.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
