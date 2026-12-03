"use client";

import { AnalysisChart } from "@/components/AnalysisChart";
import { CannotVerifyCard, CheckedBadge, UncheckedBadge } from "@/components/CrossCheckCards";
import { HowComputed } from "@/components/HowComputed";
import { InlineAnswer } from "@/components/InlineAnswer";
import { SummaryView } from "@/components/SummaryView";
import { partHeading, partState } from "@/lib/answerParts";
import type { AnalysisResult } from "@/lib/types";

/**
 * The parts of a multi-part question, each its own checked answer. A part that did not pass its check is shown
 * with the same failed card as a whole answer and carries no number, table or chart.
 */
export function AnswerParts({
  parts,
  onRephrase,
}: {
  parts?: AnalysisResult[];
  onRephrase: (question: string) => void;
}) {
  if (!parts || parts.length === 0) return null;
  return (
    <div className="mt-4 space-y-3 border-t border-[#eeebf3] pt-3" role="list" aria-label="Parts of this question">
      {parts.map((part, index) => (
        <PartCard key={`${index}-${part.id}`} part={part} onRephrase={onRephrase} />
      ))}
    </div>
  );
}

function PartCard({ part, onRephrase }: { part: AnalysisResult; onRephrase: (question: string) => void }) {
  const state = partState(part);
  const heading = partHeading(part.question);
  const showChart = state !== "failed" && part.chartData.length > 0 && part.compatibleCharts.length > 0;

  return (
    <section role="listitem" aria-label={heading} className="rounded-lg border border-[#e6e4eb] bg-white p-3.5">
      <h4 className="mb-1.5 text-[13px] font-semibold leading-snug text-[#1c1a22]">{heading}</h4>
      {state === "failed" ? (
        <CannotVerifyCard msg={part} onRephrase={onRephrase} />
      ) : (
        <>
          {state === "agreed" ? <CheckedBadge /> : <UncheckedBadge />}
          {part.interpretation ? (
            <p className="mb-2.5 whitespace-pre-line text-[13px] leading-relaxed text-[#3d3a45]">{part.interpretation}</p>
          ) : null}
          <InlineAnswer result={part} moreHint="Open the SQL sandbox for every row." />
          {showChart ? (
            <div className="mb-1 h-[260px] w-full">
              <AnalysisChart result={part} chartKind={part.chartKind} engine="echarts" />
            </div>
          ) : (
            <SummaryView result={part} />
          )}
          <HowComputed info={part.howComputed} />
        </>
      )}
    </section>
  );
}
