"use client";

import { CHART_LABELS } from "@/lib/chartLabels";
import { comboLabel, type CustomSpec } from "@/lib/customChart";
import type { ChartKind } from "@/lib/types";

const field =
  "min-w-0 rounded-md border border-[#d4d0dd] bg-white px-2.5 py-1.5 text-[13px] text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]";

const KIND_ORDER: ChartKind[] = ["BAR", "HORIZONTAL_BAR", "STACKED_BAR", "LINE", "AREA", "PIE", "SCATTER", "HEATMAP", "SANKEY", "HISTOGRAM"];

const same = (a: CustomSpec, b: CustomSpec) =>
  a.kind === b.kind && a.x === b.x && a.y === b.y && a.series === b.series;

/**
 * The picker behind the "Custom chart" button: choose a type of graph, then which data of the answer table to draw with
 * it. The second list only holds charts of the chosen type, so it stays short.
 */
export function ChartExplorer({
  labels,
  spec,
  onChange,
  onReset,
  active,
  combos,
}: {
  labels: Record<string, string>;
  spec: CustomSpec;
  onChange: (next: CustomSpec) => void;
  onReset: () => void;
  active: boolean;
  /** Every chart the table can be drawn as (see allCombos). */
  combos: CustomSpec[];
}) {
  const label = (key: string) => labels[key] ?? key;
  const kinds = KIND_ORDER.filter((kind) => combos.some((c) => c.kind === kind));
  const kind = kinds.includes(spec.kind) ? spec.kind : (kinds[0] ?? "BAR");
  const ofKind = combos.filter((c) => c.kind === kind);
  const selected = ofKind.findIndex((c) => same(c, spec));

  return (
    <div className="flex flex-wrap items-end gap-x-4 gap-y-2 rounded-lg border border-[#e6e4eb] bg-[#faf9fc] px-3 py-2.5 text-[12px] text-[#55525e]">
      <label className="flex flex-col gap-1">
        Type of graph
        <select
          className={field}
          value={kind}
          onChange={(e) => {
            const first = combos.find((c) => c.kind === e.target.value);
            if (first) onChange(first);
          }}
        >
          {kinds.map((k) => (
            <option key={k} value={k}>
              {CHART_LABELS[k]} ({combos.filter((c) => c.kind === k).length})
            </option>
          ))}
        </select>
      </label>
      <label className="flex min-w-[16rem] flex-1 flex-col gap-1">
        What to draw
        <select
          className={field}
          value={selected >= 0 ? String(selected) : ""}
          onChange={(e) => {
            const picked = ofKind[Number(e.target.value)];
            if (picked) onChange(picked);
          }}
        >
          {selected < 0 && <option value="">Choose…</option>}
          {ofKind.map((c, i) => (
            <option key={i} value={i}>{comboLabel(c, label)}</option>
          ))}
        </select>
      </label>
      {active && (
        <button
          type="button"
          onClick={onReset}
          className="rounded-md border border-[#d4d0dd] bg-white px-3 py-1.5 text-[12.5px] font-medium text-[#3d3a45] hover:border-[#4e2a84]"
        >
          Start over
        </button>
      )}
    </div>
  );
}
