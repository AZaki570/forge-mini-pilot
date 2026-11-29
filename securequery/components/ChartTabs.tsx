"use client";

import { nextTab, tabLabel } from "@/lib/chartTabs";

/** One tab per chart for an answer that has several, so the charts are viewed one at a time at full size. */
export function ChartTabs({
  titles,
  active,
  onSelect,
}: {
  titles: string[];
  active: number;
  onSelect: (index: number) => void;
}) {
  return (
    <div role="tablist" aria-label="Charts for this answer" className="flex flex-wrap gap-2">
      {titles.map((title, index) => (
        <button
          key={`${title}-${index}`}
          type="button"
          role="tab"
          id={`chart-tab-${index}`}
          aria-selected={index === active}
          aria-controls="chart-tabpanel"
          tabIndex={index === active ? 0 : -1}
          onClick={() => onSelect(index)}
          onKeyDown={(e) => {
            const next = nextTab(index, e.key, titles.length);
            if (next === null) return;
            e.preventDefault();
            onSelect(next);
            document.getElementById(`chart-tab-${next}`)?.focus();
          }}
          className={`inline-flex max-w-[15rem] items-center gap-2 rounded-lg border px-3 py-1.5 text-[13px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
            index === active
              ? "border-[#4e2a84] bg-[#f1ecf8] font-semibold text-[#4e2a84]"
              : "border-[#e6e4eb] bg-white text-[#3d3a45] hover:border-[#c9b8e6]"
          }`}
        >
          <span aria-hidden className="tabular-nums text-[11px] opacity-70">
            {index + 1}
          </span>
          <span className="truncate">{tabLabel(title, index)}</span>
        </button>
      ))}
    </div>
  );
}
