"use client";

import {
  BarChart3,
  Database,
  BookOpen,
  HelpCircle,
  LayoutGrid,
  SquareTerminal,
  UserSearch,
} from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { ModelProviderSwitcher } from "@/components/ModelProviderSwitcher";
import type { NavView } from "@/lib/types";

const NAV: { id: NavView; label: string; icon: typeof LayoutGrid }[] = [
  { id: "workspace", label: "Analysis Workspace", icon: LayoutGrid },
  { id: "datasets", label: "Datasets", icon: Database },
  { id: "insights", label: "Dataset Insights", icon: BarChart3 },
  { id: "dictionary", label: "Variable Dictionary", icon: BookOpen },
  { id: "patient", label: "Patient Lookup", icon: UserSearch },
  { id: "sandbox", label: "SQL Sandbox", icon: SquareTerminal },
  { id: "faq", label: "FAQ", icon: HelpCircle },
];

export function Sidebar() {
  const { nav, setNav, datasets, activeDataset } = useDataset();
  const colCount = activeDataset?.columns.length ?? 0;

  return (
    <aside className="flex h-full w-16 shrink-0 flex-col border-r border-[#e4deee] bg-[#f3effa] lg:w-60">
      <div className="border-b border-[#e4deee] px-3 py-4 lg:px-5">
        <div translate="no" className="flex items-center justify-center gap-2.5 lg:justify-start">
          <span
            aria-hidden="true"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#4e2a84] text-[14px] font-bold tracking-[-0.04em] text-white"
          >
            SQ
          </span>
          <span className="sr-only lg:hidden">SecureQuery</span>
          <span className="hidden min-w-0 flex-col gap-0.5 lg:flex">
            <span className="text-[15px] font-semibold leading-tight text-[#1c1a22]">
              SecureQuery
            </span>
            <span className="text-[12px] leading-tight text-[#6b6875]">
              Clinical data workbench
            </span>
          </span>
        </div>
      </div>

      <nav data-tour="sidebar-nav" aria-label="Primary" className="flex-1 space-y-1 px-2 py-2.5">
        {NAV.map(({ id, label, icon: Icon }) => {
          const active = nav === id;
          const badge =
            id === "datasets"
              ? datasets.length
              : id === "dictionary"
                ? colCount
                : null;
          return (
            <a
              key={id}
              data-tour={`nav-${id}`}
              href={`#${id}`}
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
                event.preventDefault();
                setNav(id);
              }}
              aria-current={active ? "page" : undefined}
              title={label}
              className={`flex w-full items-center justify-center gap-2 rounded-lg px-3 py-2.5 text-left text-[15px] transition-colors lg:justify-between ${
                active
                  ? "bg-white font-semibold text-[#4e2a84] ring-1 ring-[#e6e4eb]"
                  : "font-medium text-[#3d3a45] hover:bg-white/70"
              }`}
            >
              <span className="flex items-center gap-2">
                <Icon className="h-5 w-5 shrink-0 lg:h-4 lg:w-4" strokeWidth={1.9} aria-hidden />
                <span className="hidden lg:inline">{label}</span>
                <span className="sr-only lg:hidden">{label}</span>
              </span>
              {badge !== null && (
                <span className="hidden text-[13px] tabular-nums text-[#6b6875] lg:inline">
                  {badge}
                </span>
              )}
            </a>
          );
        })}
      </nav>

      <div className="hidden border-t border-[#e4deee] p-3 lg:block">
        <ModelProviderSwitcher />
      </div>
    </aside>
  );
}
