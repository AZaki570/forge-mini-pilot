"use client";

import { Search, Upload } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";

export function HeaderBar() {
  const {
    datasets,
    activeId,
    setActiveId,
    activeDataset,
    nav,
    search,
    setSearch,
    openImportModal,
  } = useDataset();

  const searchable = nav === "datasets" || nav === "dictionary";
  const searchLabel =
    nav === "dictionary"
      ? "Filter variables"
      : nav === "datasets"
        ? "Filter records"
        : "Filter (Datasets and Variable Dictionary only)";

  const n = activeDataset?.rows.length ?? 0;
  const vars = activeDataset?.columns.length ?? 0;

  return (
    <header className="flex h-16 shrink-0 items-center gap-3.5 border-b border-[#e6e4eb] bg-white px-5">
      <div className="flex min-w-0 items-center gap-2">
        <label htmlFor="active-cohort" className="text-[14px] text-[#6b6875]">Active Cohort</label>
        <select
          id="active-cohort"
          value={activeId ?? ""}
          disabled={!datasets.length}
          onChange={(e) => setActiveId(e.target.value)}
          className="h-10 max-w-[260px] truncate rounded-lg border border-[#e6e4eb] bg-[#f7f6fa] px-3 text-[15px] font-medium text-[#1c1a22] focus:border-[#4e2a84] disabled:opacity-50"
        >
          {!datasets.length && <option value="">No cohort mounted</option>}
          {datasets.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
      </div>

      <div className="hidden items-center gap-2 xl:flex">
        <span className="whitespace-nowrap text-[13px] tabular-nums text-[#3d3a45]">
          {n.toLocaleString("en-US")} records, {vars} variables
        </span>
        <span className="whitespace-nowrap text-[13px] text-[#6b6875]">
          Raw rows stay on the server
        </span>
      </div>

      <div className="ml-auto flex min-w-0 flex-1 items-center justify-end gap-3 sm:max-w-lg">
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9ca3af]" aria-hidden />
          <input
            type="search"
            name="search"
            autoComplete="off"
            spellCheck={false}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={searchLabel + (searchable ? "…" : "")}
            aria-label={searchLabel}
            disabled={!searchable}
            title={searchable ? undefined : "Filtering works on the Datasets and Variable Dictionary views"}
            className="placeholder:text-[#6b6875] h-10 w-full rounded-lg border border-[#e6e4eb] bg-[#f7f6fa] pl-10 pr-3 text-[15px] text-[#1c1a22] focus:border-[#4e2a84]"
          />
        </div>
        <button
          type="button"
          data-tour="import-button"
          onClick={openImportModal}
          className="flex h-10 shrink-0 items-center gap-2 rounded-lg border border-[#d4d0dd] bg-white px-4 text-[15px] text-[#1c1a22] hover:bg-[#f7f6fa]"
        >
          <Upload className="h-4 w-4" />
          Import CSV
        </button>
      </div>
    </header>
  );
}
