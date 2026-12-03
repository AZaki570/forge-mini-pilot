"use client";

import { nextTab } from "@/lib/chartTabs";

/** One tab per chart for an answer that has several, so the charts are viewed one at a time at full size. */
export function ChartTabs({
  labels,
  active,
  onSelect,
}: {
  labels: string[];
  active: number;
  onSelect: (index: number) => void;
}) {
  return (
    <div role="tablist" aria-label="Charts for this answer" className="flex min-w-0 flex-wrap justify-end gap-1.5">
      {labels.map((label, index) => (
        <button
          key={`${label}-${index}`}
          type="button"
          role="tab"
          id={`chart-tab-${index}`}
          aria-selected={index === active}
          aria-controls="chart-tabpanel"
          tabIndex={index === active ? 0 : -1}
          onClick={() => onSelect(index)}
          onKeyDown={(e) => {
            const next = nextTab(index, e.key, labels.length);
            if (next === null) return;
            e.preventDefault();
            onSelect(next);
            document.getElementById(`chart-tab-${next}`)?.focus();
          }}
          className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-lg border px-2.5 py-1 text-[12.5px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
            index === active
              ? "border-[#4e2a84] bg-[#f1ecf8] font-semibold text-[#4e2a84]"
              : "border-[#e6e4eb] bg-white text-[#3d3a45] hover:border-[#c9b8e6]"
          }`}
        >
          <span className="truncate">{label}</span>
        </button>
      ))}
    </div>
  );
}
