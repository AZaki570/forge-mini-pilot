"use client";

import {
  BarChart3,
  Database,
  BookOpen,
  LayoutGrid,
  ShieldCheck,
} from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { ModelProviderSwitcher } from "@/components/ModelProviderSwitcher";
import type { NavView } from "@/lib/types";

const NAV: { id: NavView; label: string; icon: typeof LayoutGrid }[] = [
  { id: "workspace", label: "Analysis Workspace", icon: LayoutGrid },
  { id: "datasets", label: "Datasets", icon: Database },
  { id: "insights", label: "Dataset Insights", icon: BarChart3 },
  { id: "dictionary", label: "Variable Dictionary", icon: BookOpen },
];

export function Sidebar() {
  const { nav, setNav, datasets, activeDataset } = useDataset();
  const colCount = activeDataset?.columns.length ?? 0;

  return (
    <aside className="flex h-full w-60 shrink-0 flex-col border-r border-[#e5e7eb] bg-[#fcfcfc]">
      <div className="border-b border-[#e5e7eb] px-4 py-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center border border-[#e5e7eb] bg-white text-[13px] font-semibold tracking-tight text-[#111827]">
            SQ
          </div>
          <div>
            <div className="text-[15px] font-semibold text-[#111827]">
              SecureQuery
            </div>
            <div className="text-[11px] uppercase tracking-wide text-[#6b7280]">
              Zero-LLM data isolation
            </div>
          </div>
        </div>
      </div>

      <nav className="flex-1 space-y-0.5 p-2">
        {NAV.map(({ id, label, icon: Icon }) => {
          const active = nav === id;
          const badge =
            id === "datasets"
              ? datasets.length
              : id === "dictionary"
                ? colCount
                : null;
          return (
            <button
              key={id}
              type="button"
              onClick={() => setNav(id)}
              className={`flex w-full items-center justify-between gap-2 border px-3 py-2.5 text-left text-[15px] transition-colors ${
                active
                  ? "border-[#111827] bg-white text-[#111827]"
                  : "border-transparent text-[#374151] hover:border-[#e5e7eb] hover:bg-white"
              }`}
            >
              <span className="flex items-center gap-2">
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                {label}
              </span>
              {badge !== null && (
                <span className="font-mono text-[13px] text-[#6b7280]">
                  {badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-[#e5e7eb] p-3">
        <div className="space-y-2">
          <ModelProviderSwitcher />
          <div className="flex gap-2 border border-[#e5e7eb] bg-white p-3">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#111827]" />
            <p className="text-[12px] leading-snug text-[#4b5563]">
              Local Engine Verified — No LLM touches patient rows. Stats &
              profiles run 100% in-browser.
            </p>
          </div>
        </div>
      </div>
    </aside>
  );
}
