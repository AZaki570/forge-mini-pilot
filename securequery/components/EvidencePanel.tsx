import type { EvidenceItem } from "@/lib/types";

const SOURCE_LABEL: Record<string, string> = { notebook: "Preparation notebook", research_paper: "Research paper" };

/** The documentation excerpts an answer was written from, numbered as the answer cites them. Shown in place of a table. */
export function EvidencePanel({ items }: { items: EvidenceItem[] }) {
  if (items.length === 0) return null;
  const cited = items.filter((item) => item.cited).length;
  return (
    <section aria-label="Evidence used" className="mb-3">
      <h4 className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-[#55525e]">
        Evidence used · {items.length} {items.length === 1 ? "excerpt" : "excerpts"}
        {cited > 0 ? `, ${cited} cited in the answer` : ""}
      </h4>
      <ol className="space-y-2">
        {items.map((item) => (
          <li key={item.rank} className="rounded-lg border border-[#e6e4eb] bg-white px-3 py-2">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-[12px] font-semibold tabular-nums text-[#1c1a22]">[{item.rank}]</span>
              <span className="text-[13px] font-medium text-[#1c1a22]">{item.sourceName}</span>
              <span className="text-[12px] text-[#6b6875]">{SOURCE_LABEL[item.sourceType] ?? "Source"}</span>
              {item.cited ? (
                <span className="rounded-full bg-[#eef5fd] px-2 py-0.5 text-[12px] font-medium text-[#1f4f8f]">Cited in the answer</span>
              ) : null}
            </div>
            {item.section ? <p className="mt-0.5 text-[12px] text-[#6b6875]">{item.section}</p> : null}
            {item.columns ? <p className="mt-0.5 text-[12px] text-[#6b6875]">Columns: {item.columns}</p> : null}
            <details className="group mt-1.5">
              <summary className="cursor-pointer text-[12px] font-medium text-[#55525e] hover:text-[#1c1a22]">
                <span className="group-open:hidden">Show excerpt</span>
                <span className="hidden group-open:inline">Hide excerpt</span>
              </summary>
              <pre className="mt-1.5 max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-[#f7f6fa] px-2.5 py-2 font-mono text-[12px] leading-relaxed text-[#3d3a45]">
                {item.excerpt}
              </pre>
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}
