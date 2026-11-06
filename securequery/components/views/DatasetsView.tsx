"use client";

import { BookOpen, FileText, Upload } from "lucide-react";
import { useMemo, useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { filterRowsBySearch } from "@/lib/csv";

export function DatasetsView() {
  const {
    datasets,
    activeId,
    setActiveId,
    activeDataset,
    openImportModal,
    search,
  } = useDataset();
  const [dragOver, setDragOver] = useState(false);

  const filtered = useMemo(() => {
    if (!activeDataset) return [];
    return filterRowsBySearch(
      activeDataset.rows,
      activeDataset.columns,
      search,
    ).slice(0, 25);
  }, [activeDataset, search]);

  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder
        title="No cohort mounted"
        description="Import a cohort CSV together with its data dictionary CSV. Both files are parsed in your browser and kept in this tab's memory only."
      />
    );
  }

  const fileStem = (name: string) =>
    name.replace(/\.csv$/i, "").replace(/\s*\(\d+\)$/, "");

  return (
    <div className="h-full min-h-0 space-y-6 overflow-y-auto bg-[#fafafb] p-6">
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
          className={`flex h-11 items-center gap-2.5 rounded-[10px] border-2 border-dashed px-[18px] text-[14px] font-semibold text-[#4e2a84] ${
            dragOver ? "border-[#4e2a84] bg-[#f1ecf8]" : "border-[#c9b8e6] bg-white hover:border-[#4e2a84]"
          }`}
        >
          <Upload className="h-[18px] w-[18px]" />
          Import cohort + data dictionary
        </button>
      </div>

      <section>
        <div className="mb-2.5 flex flex-wrap items-baseline gap-2.5">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">Mounted datasets</h2>
          <span className="text-[13px] text-[#6b6875]">
            Kept in this browser tab. Original files stay on your device.
          </span>
        </div>
        <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {datasets.map((d) => {
            const active = d.id === activeId;
            return (
              <button
                key={d.id}
                type="button"
                aria-pressed={active}
                onClick={() => setActiveId(d.id)}
                className={`flex flex-col gap-3 rounded-[14px] bg-white p-[18px] text-left ${
                  active
                    ? "border-2 border-[#4e2a84] shadow-[0_2px_8px_rgba(78,42,132,0.10)]"
                    : "border border-[#e6e4eb] hover:border-[#c9b8e6]"
                }`}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-[18px] font-bold text-[#1c1a22]">
                    {fileStem(d.fileName || d.name)}
                  </span>
                  {active && (
                    <span className="rounded-full bg-[#4e2a84] px-2.5 py-0.5 text-[12px] font-semibold text-white">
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
                <span className="flex gap-2">
                  <span className="rounded-full bg-[#f1ecf8] px-2.5 py-1 text-[12px] font-semibold text-[#4e2a84]">
                    {d.rows.length} records
                  </span>
                  <span className="rounded-full bg-[#f1ecf8] px-2.5 py-1 text-[12px] font-semibold text-[#4e2a84]">
                    {d.columns.length} vars
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section>
        <div className="mb-2.5 flex flex-wrap items-baseline gap-2.5">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">Cohort record preview</h2>
          <span className="text-[13px] text-[#6b6875]">
            First {filtered.length} of {activeDataset.rows.length} rows
            {search ? ", filtered" : ""}
          </span>
        </div>
        <div className="overflow-x-auto rounded-[14px] border border-[#e6e4eb] bg-white">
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
                  className="border-t border-[#f1eef6] even:bg-[#fbfafd] hover:bg-[#f7f3fc]"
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
        </div>
      </section>
    </div>
  );
}
