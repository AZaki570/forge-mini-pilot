"use client";

import { useId, useState } from "react";
import type { HowComputed as HowComputedData } from "@/lib/types";

/** The answer's plain-language account: what was done, which columns it read and what it assumed. Collapsed until opened. */
export function HowComputed({ info }: { info?: HowComputedData }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  if (!info) return null;
  const method = info.method === "form" ? "Computed from a structured plan." : "SQL written by the model.";
  return (
    <div className="mb-3 text-[13px] text-[#3d3a45]">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((v) => !v)}
        className="rounded-md font-medium text-[#4e2a84] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
      >
        {open ? "Hide how this was computed" : "How this was computed"}
      </button>
      <div id={panelId} hidden={!open} className="mt-2 space-y-3 rounded-lg border border-[#e6e4eb] bg-[#fafafb] p-3.5">
        {info.summary ? <p className="leading-relaxed">{info.summary}</p> : null}
        {info.steps.length > 0 ? (
          <section aria-label="Steps">
            <h5 className="mb-1 text-[12px] font-semibold text-[#55525e]">Steps</h5>
            <ol className="list-decimal space-y-1 pl-5">
              {info.steps.map((step, i) => (
                <li key={i}>{step}</li>
              ))}
            </ol>
          </section>
        ) : null}
        {info.columns.length > 0 ? (
          <section aria-label="Columns used">
            <h5 className="mb-1 text-[12px] font-semibold text-[#55525e]">Columns used</h5>
            <div className="overflow-x-auto rounded-lg border border-[#e6e4eb] bg-white">
              <table className="w-full text-left text-[12.5px]">
                <thead className="bg-[#f7f6fa]">
                  <tr>
                    <th scope="col" className="px-2.5 py-1.5 font-semibold text-[#55525e]">Column</th>
                    <th scope="col" className="px-2.5 py-1.5 font-semibold text-[#55525e]">What it is</th>
                    <th scope="col" className="px-2.5 py-1.5 font-semibold text-[#55525e]">Used for</th>
                  </tr>
                </thead>
                <tbody>
                  {info.columns.map((c) => (
                    <tr key={c.name} className="border-t border-[#eeebf3] align-top">
                      <th scope="row" className="px-2.5 py-1.5 whitespace-nowrap font-mono text-[12px] font-medium text-[#1c1a22]">
                        {c.name}
                      </th>
                      <td className="px-2.5 py-1.5">
                        {c.meaning || "No description in the dictionary."}
                        {c.level ? <span className="text-[#6b6875]"> ({c.level} level)</span> : null}
                      </td>
                      <td className="px-2.5 py-1.5">{c.usedFor}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}
        {info.assumptions.length > 0 ? (
          <section aria-label="Assumptions">
            <h5 className="mb-1 text-[12px] font-semibold text-[#55525e]">Assumptions</h5>
            <ul className="list-disc space-y-1 pl-5">
              {info.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </section>
        ) : null}
        <p className="text-[12px] text-[#6b6875]">
          Method: {method}
          {info.checkedBy ? ` ${info.checkedBy}` : ""}
        </p>
      </div>
    </div>
  );
}
