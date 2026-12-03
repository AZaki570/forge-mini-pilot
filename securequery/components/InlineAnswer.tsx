"use client";

import { formatValue, prettyLabel } from "@/lib/formatValue";
import type { AnalysisResult } from "@/lib/types";

const INLINE_ROWS = 8;

/** The answer itself, in the chat reply: one value shown large, several rows as a short table. */
export function InlineAnswer({ result, moreHint = "Open the SQL sandbox for every row." }: { result: AnalysisResult; moreHint?: string }) {
  const { tableColumns, tableRows } = result;
  if (tableRows.length === 0 || tableColumns.length === 0) return null;
  if (tableRows.length === 1 && tableColumns.length === 1) {
    return (
      <div className="mb-3 rounded-lg border border-[#e6e4eb] bg-[#f7f6fa] px-4 py-3">
        <p className="text-[12px] font-semibold uppercase tracking-wide text-[#6b6875]">
          {/[()]/.test(tableColumns[0]) || tableColumns[0] === "Answer" ? "Result" : prettyLabel(tableColumns[0])}
        </p>
        <p className="text-[28px] font-semibold tabular-nums text-[#1c1a22]">
          {formatValue(tableRows[0][tableColumns[0]])}
        </p>
      </div>
    );
  }
  const shown = tableRows.slice(0, INLINE_ROWS);
  const hidden = tableRows.length - shown.length;
  return (
    <div className="mb-3">
      <SummaryTable result={{ ...result, tableRows: shown }} />
      {hidden > 0 ? (
        <p className="mt-1.5 text-[12px] text-[#6b6875]">
          Showing {shown.length} of {tableRows.length} rows. {moreHint}
        </p>
      ) : null}
    </div>
  );
}

export function SummaryTable({ result }: { result: AnalysisResult }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-[#e6e4eb]">
      <table className="w-full text-left text-[13px]">
        <thead className="bg-[#f7f6fa]">
          <tr>
            {result.tableColumns.map((c) => (
              <th key={c} scope="col" className="px-3 py-2 text-[12px] font-semibold text-[#55525e]">
                {prettyLabel(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.tableRows.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-t border-[#eeebf3] even:bg-[#f7f6fa]">
              {result.tableColumns.map((c) => (
                <td key={c} className="px-3 py-2 tabular-nums text-[#1c1a22]">
                  {formatValue(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
