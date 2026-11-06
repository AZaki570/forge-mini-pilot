"use client";

import { Search, Upload } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";

export function HeaderBar() {
  const {
    datasets,
    activeId,
    setActiveId,
    activeDataset,
    search,
    setSearch,
    openImportModal,
  } = useDataset();

  const n = activeDataset?.rows.length ?? 0;
  const vars = activeDataset?.columns.length ?? 0;

  return (
    <header className="flex h-16 shrink-0 items-center gap-4 border-b border-[#e5e7eb] bg-white px-5">
      <div className="flex min-w-0 items-center gap-2">
        <label className="text-[14px] text-[#6b7280]">Active Cohort</label>
        <select
          value={activeId ?? ""}
          disabled={!datasets.length}
          onChange={(e) => setActiveId(e.target.value)}
          className="h-10 max-w-[260px] truncate border border-[#e5e7eb] bg-[#f8f9fa] px-3 text-[15px] text-[#111827] outline-none focus:border-[#111827] disabled:opacity-50"
        >
          {!datasets.length && <option value="">No cohort mounted</option>}
          {datasets.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
      </div>

      <div className="hidden items-center gap-2 md:flex">
        <span className="font-mono text-[14px] text-[#111827]">
          (N = {n} records, {vars} vars)
        </span>
        <span className="border border-[#e5e7eb] px-2.5 py-1 text-[11px] uppercase tracking-wide text-[#374151]">
          Zero-LLM Data Access
        </span>
      </div>

      <div className="ml-auto flex min-w-0 flex-1 items-center justify-end gap-3 sm:max-w-lg">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9ca3af]" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter records / variables…"
            className="h-10 w-full border border-[#e5e7eb] bg-[#f8f9fa] pl-10 pr-3 text-[15px] text-[#111827] outline-none focus:border-[#111827]"
          />
        </div>
        <button
          type="button"
          onClick={openImportModal}
          className="flex h-10 shrink-0 items-center gap-2 border border-[#111827] bg-white px-4 text-[15px] text-[#111827] hover:bg-[#f8f9fa]"
        >
          <Upload className="h-4 w-4" />
          Import CSV
        </button>
      </div>
    </header>
  );
}
