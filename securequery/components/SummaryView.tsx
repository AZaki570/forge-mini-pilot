import { chooseSummaryView, type SummaryView as View } from "@/lib/summaryView";
import type { AnalysisResult } from "@/lib/types";

const BRAND = "78, 42, 132"; // #4e2a84

/** The summary visual for an answer with no model-chosen chart; nothing when the table has nothing to show. */
export function SummaryView({ result, large = false }: { result: Pick<AnalysisResult, "tableColumns" | "tableRows">; large?: boolean }) {
  const view = chooseSummaryView(result.tableColumns, result.tableRows);
  if (!view) return null;
  return (
    <figure aria-label="Summary view" className={`mb-3 rounded-lg border border-[#e6e4eb] bg-white ${large ? "p-5" : "p-3.5"}`}>
      <figcaption className="mb-2.5 text-[12px] text-[#6b6875]">
        <span className="font-semibold text-[#55525e]">Summary view</span> drawn from the table
      </figcaption>
      {view.kind === "tiles" ? <Tiles view={view} /> : view.kind === "bars" ? <Bars view={view} /> : <Heat view={view} />}
      {view.kind !== "tiles" && view.total > view.shown ? (
        <p className="mt-2 text-[12px] text-[#6b6875]">
          Showing the first {view.shown} of {view.total} rows. The table has all of them.
        </p>
      ) : null}
    </figure>
  );
}

function Tiles({ view }: { view: Extract<View, { kind: "tiles" }> }) {
  return (
    <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
      {view.tiles.map((t) => (
        <div key={t.label} className="rounded-lg border border-[#e6e4eb] bg-[#f7f6fa] px-3 py-2.5">
          <dt className="text-[12px] font-semibold text-[#55525e]">{t.label}</dt>
          <dd className="mt-0.5 text-[20px] font-semibold tabular-nums text-[#1c1a22]">{t.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Bars({ view }: { view: Extract<View, { kind: "bars" }> }) {
  return (
    <div className="space-y-4">
      {view.measures.map((m) => (
        <div key={m.label}>
          <p className="mb-1.5 text-[12px] font-semibold text-[#55525e]">{m.label}</p>
          <ul className="space-y-1">
            {m.rows.map((r, i) => (
              <li key={`${r.label}-${i}`} className="grid grid-cols-[minmax(0,9rem)_1fr_auto] items-center gap-2 text-[13px] sm:grid-cols-[minmax(0,12rem)_1fr_auto]">
                <span className="truncate text-[#3d3a45]" title={r.label}>
                  {r.label}
                </span>
                <span aria-hidden className="h-2.5 rounded-sm bg-[#f1ecf8]">
                  {r.share !== undefined ? (
                    <span className="block h-full rounded-sm bg-[#4e2a84]" style={{ width: `${Math.max(2, r.share * 100)}%` }} />
                  ) : null}
                </span>
                <span className="min-w-[3.5rem] text-right font-medium tabular-nums text-[#1c1a22]">{r.value}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

function Heat({ view }: { view: Extract<View, { kind: "heat" }> }) {
  return (
    <>
      <div className="overflow-x-auto rounded-lg border border-[#e6e4eb]">
        <table className="w-full text-left text-[13px]">
          <thead className="bg-[#f7f6fa]">
            <tr>
              <th scope="col" className="px-3 py-2 text-[12px] font-semibold text-[#55525e]">
                {view.labelHeader}
              </th>
              {view.headers.map((h) => (
                <th key={h} scope="col" className="px-3 py-2 text-right text-[12px] font-semibold text-[#55525e]">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {view.rows.map((r, i) => (
              <tr key={`${r.label}-${i}`} className="border-t border-[#eeebf3]">
                <th scope="row" className="min-w-[9rem] px-3 py-2 font-medium text-[#1c1a22]">
                  {r.label}
                </th>
                {r.cells.map((c, j) => (
                  <td
                    key={j}
                    className="px-3 py-2 text-right tabular-nums text-[#1c1a22]"
                    style={c.tint > 0 ? { backgroundColor: `rgba(${BRAND}, ${(0.06 + c.tint * 0.26).toFixed(3)})` } : undefined}
                  >
                    {c.value}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[12px] text-[#6b6875]">A darker cell is higher within its own column. Every value is printed.</p>
    </>
  );
}
