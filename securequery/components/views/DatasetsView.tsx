"use client";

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

  return (
    <div className="h-full min-h-0 overflow-y-auto bg-[#f8f9fa] p-5">
      <div
        onClick={openImportModal}
        onKeyDown={(e) => e.key === "Enter" && openImportModal()}
        role="button"
        tabIndex={0}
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
        className={`mb-5 cursor-pointer border border-dashed px-6 py-10 text-center ${
          dragOver
            ? "border-[#111827] bg-white"
            : "border-[#d1d5db] bg-white"
        }`}
      >
        <p className="text-[16px] font-medium text-[#111827]">
          Import cohort + data dictionary
        </p>
        <p className="mt-2 text-[14px] text-[#6b7280]">
          Click or drop files to open the import dialog (cohort CSV and
          dictionary CSV required)
        </p>
      </div>

      <h3 className="mb-2 text-[15px] font-semibold text-[#111827]">
        Mounted datasets
      </h3>
      <p className="mb-3 text-[14px] text-[#6b7280]">
        Stored in this browser tab only (React state + sessionStorage). Original
        files remain on your device.
      </p>
      <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {datasets.map((d) => (
          <button
            key={d.id}
            type="button"
            onClick={() => setActiveId(d.id)}
            className={`border p-4 text-left ${
              d.id === activeId
                ? "border-[#111827] bg-white"
                : "border-[#e5e7eb] bg-white hover:border-[#9ca3af]"
            }`}
          >
            <div className="text-[15px] font-medium text-[#111827]">
              {d.name}
            </div>
            <div className="mt-1 font-mono text-[13px] text-[#6b7280]">
              {d.fileName}
            </div>
            <div className="mt-1 font-mono text-[12px] text-[#9ca3af]">
              Dict: {d.dictionaryFileName || "—"}
            </div>
            <div className="mt-2 font-mono text-[13px] text-[#374151]">
              N={d.rows.length} · {d.columns.length} vars
            </div>
          </button>
        ))}
      </div>

      <h3 className="mb-2 text-[15px] font-semibold text-[#111827]">
        Cohort record preview (first 25 rows
        {search ? ", filtered" : ""})
      </h3>
      <div className="overflow-x-auto border border-[#e5e7eb] bg-white">
        <table className="w-full text-left text-[14px]">
          <thead className="border-b border-[#e5e7eb] bg-[#fcfcfc]">
            <tr>
              {activeDataset.columns.map((c) => (
                <th
                  key={c.name}
                  className="whitespace-nowrap px-3 py-2 font-medium text-[#374151]"
                >
                  {c.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {filtered.map((row, i) => (
              <tr key={i} className="border-b border-[#e5e7eb]">
                {activeDataset.columns.map((c) => (
                  <td
                    key={c.name}
                    className="whitespace-nowrap px-3 py-1.5 font-mono text-[#111827]"
                  >
                    {String(row[c.name] ?? "")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
