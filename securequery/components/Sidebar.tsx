"use client";

import {
  BarChart3,
  Database,
  BookOpen,
  LayoutGrid,
  ShieldCheck,
} from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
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
    <aside className="flex h-full w-60 shrink-0 flex-col border-r border-[#e4deee] bg-[#f3effa]">
      <div className="border-b border-[#e4deee] px-4 py-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-[#4e2a84] text-[13px] font-bold tracking-tight text-white">
            SQ
          </div>
          <div>
            <div className="text-[15px] font-semibold text-[#111827]">
              SecureQuery
            </div>
            <div className="text-[11px] uppercase tracking-wide text-[#5e5670]">
              Zero-LLM data isolation
            </div>
          </div>
        </div>
      </div>

      <nav className="flex-1 space-y-1 px-2 py-2.5">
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
              aria-current={active ? "page" : undefined}
              className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2.5 text-left text-[15px] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                active
                  ? "bg-white font-semibold text-[#4e2a84] shadow-[inset_3px_0_0_#4e2a84,0_1px_2px_rgba(78,42,132,0.12)]"
                  : "font-medium text-[#3d3a45] hover:bg-white/60"
              }`}
            >
              <span className="flex items-center gap-2">
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.9} />
                {label}
              </span>
              {badge !== null && (
                <span
                  className={`rounded-full px-2 py-px text-[12px] font-semibold ${
                    active ? "bg-[#4e2a84] text-white" : "bg-[#e4daf2] text-[#4e2a84]"
                  }`}
                >
                  {badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-[#e4deee] p-3">
        <div className="space-y-2">
          <div className="flex gap-2 rounded-[10px] border border-[#e4deee] bg-white p-3">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#0f766e]" />
            <p className="text-[12px] leading-snug text-[#3d3a45]">
              <strong className="text-[#0f766e]">Local Engine Verified</strong> No LLM touches patient rows. Stats &
              profiles run 100% in-browser.
            </p>
          </div>
        </div>
      </div>
    </aside>
  );
}
