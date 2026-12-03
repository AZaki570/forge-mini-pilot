"use client";

import { useState } from "react";
import { Check, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { sendDataTeamReport, sendFeedback } from "@/lib/agentClient";
import { describeMethod, reasonForReport } from "@/lib/crossCheckReport";
import type { AnalysisResult } from "@/lib/types";

/** Shown on an answer both independent checks agreed on. */
export function CheckedBadge() {
  return (
    <p className="mb-2 inline-flex items-center gap-1.5 rounded-full border border-[#bbf7d0] bg-[#f0fdf4] px-2.5 py-0.5 text-[12px] font-medium text-[#166534]">
      <Check className="h-3 w-3" strokeWidth={3} aria-hidden /> Checked by two independent methods
    </p>
  );
}

/** Shown when cross-checking is switched off on the server, so nobody mistakes the answer for a checked one. */
export function UncheckedBadge() {
  return (
    <p className="mb-2 inline-flex items-center rounded-full border border-[#e6e4eb] bg-[#f7f6fa] px-2.5 py-0.5 text-[12px] font-medium text-[#55525e]">
      Not cross-checked
    </p>
  );
}

/** Shown on an answer the model wrote without running SQL (an explanation, a definition): it was not checked against the data. */
export function GeneralAnswerBadge() {
  return (
    <p className="mb-2 inline-flex items-center rounded-full border border-[#e6e4eb] bg-[#f7f6fa] px-2.5 py-0.5 text-[12px] font-medium text-[#55525e]">
      General answer · not checked against the data
    </p>
  );
}

/** Shown on an answer written from the dataset documentation (notebooks, paper): not from the data, so not checked against it. */
export function DocsAnswerBadge() {
  return (
    <p className="mb-2 inline-flex items-center rounded-full border border-[#c6dcf7] bg-[#eef5fd] px-2.5 py-0.5 text-[12px] font-medium text-[#1f4f8f]">
      From the dataset documentation · not checked against the data
    </p>
  );
}

type RatingState = "idle" | "sending" | "up" | "down" | "failed";

const RATING_MESSAGE: Record<RatingState, string> = {
  idle: "Was this answer right?",
  sending: "Saving…",
  up: "Thanks. Saved, and reused the next time this question is asked.",
  down: "Thanks. Sent to the data team.",
  failed: "Couldn't save. Try again.",
};

const rateButton =
  "inline-flex h-7 items-center gap-1.5 rounded-lg border border-[#e6e4eb] bg-white px-2.5 hover:border-[#4e2a84] disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]";

/** Thumbs on a checked answer: up teaches the SQL agent, down goes to the data team. */
export function RateAnswer({ msg }: { msg: AnalysisResult }) {
  const [rating, setRating] = useState<RatingState>("idle");
  const done = rating === "up" || rating === "down";

  const rate = async (choice: "up" | "down") => {
    setRating("sending");
    const saved = await sendFeedback({ answerId: msg.answerId ?? "", rating: choice });
    setRating(saved ? choice : "failed");
  };

  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-[#3d3a45]" aria-live="polite">
      <span>{RATING_MESSAGE[rating]}</span>
      {done ? null : (
        <>
          <button type="button" onClick={() => rate("up")} disabled={rating === "sending"} className={rateButton}>
            <ThumbsUp className="h-3.5 w-3.5" aria-hidden /> Helpful
          </button>
          <button type="button" onClick={() => rate("down")} disabled={rating === "sending"} className={rateButton}>
            <ThumbsDown className="h-3.5 w-3.5" aria-hidden /> Not right
          </button>
        </>
      )}
    </div>
  );
}

type ReportState = "idle" | "sending" | "sent" | "failed";

const REPORT_LABEL: Record<ReportState, string> = {
  idle: "Send to data team",
  sending: "Sending…",
  sent: "Sent to data team",
  failed: "Couldn't send. Try again",
};

/** Shown when the two checks never agreed. Deliberately has no number, table or chart. */
export function CannotVerifyCard({
  msg,
  onRephrase,
}: {
  msg: AnalysisResult;
  onRephrase: (question: string) => void;
}) {
  const [report, setReport] = useState<ReportState>("idle");
  const cross = msg.crossCheck;
  const methods = cross?.methods ?? [];
  const sqlCode = methods.find((m) => m.kind === "sql_agent")?.code ?? msg.sql;
  const checkerMethod = methods.find((m) => m.kind !== "sql_agent");
  const checkerCode = checkerMethod?.code ?? null;
  // The server sends details only when SECUREQUERY_DEBUG is on; without them this is the short generic message.
  const generic = !cross?.explanation && methods.length === 0;
  const checkerCodeLabel = checkerMethod?.kind === "sql_check" ? "Show SQL checker query" : "Show pandas check code";

  const onReport = async () => {
    setReport("sending");
    const saved = await sendDataTeamReport({
      question: msg.question,
      reason: reasonForReport(cross) ?? cross?.reason ?? null,
      sql: msg.sql,
    });
    setReport(saved ? "sent" : "failed");
  };

  return (
    <div className="space-y-3.5">
      <div className="space-y-1">
        <h3 className="text-[15px] font-semibold leading-snug text-[#1c1a22]">
          {generic ? "I can’t answer this question right now" : "I couldn’t verify this answer"}
        </h3>
        <p className="text-[14px] leading-relaxed text-[#3d3a45]">{cross?.explanation ?? msg.interpretation}</p>
        {!generic && <p className="text-[12px] text-[#6b6875]">No number is shown because it did not pass its check.</p>}
      </div>

      {methods.length > 0 && (
        <section aria-label="What each method did" className="space-y-1.5">
          <h4 className="text-[12px] font-semibold text-[#1c1a22]">What each method did</h4>
          <ul className="space-y-1.5">
            {methods.map((m) => (
              <li key={m.kind} className="flex gap-2 text-[13px] text-[#3d3a45]">
                {m.outcome === "failed" ? (
                  <X className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#b91c1c]" aria-label="Failed" />
                ) : (
                  <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#15803d]" strokeWidth={3} aria-label="Answered" />
                )}
                <span>
                  <span className="font-medium text-[#1c1a22]">{m.name}</span>
                  {m.outcome === "failed" ? " could not answer: " : " answered: "}
                  {describeMethod(m).join("; ")}.
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(cross?.attempts?.length ?? 0) > 0 && (
        <details className="text-[13px] text-[#3d3a45]">
          <summary className="cursor-pointer select-none text-[12px] font-semibold text-[#1c1a22]">
            Round by round ({cross!.rounds} tries)
          </summary>
          <ol className="mt-1.5 list-decimal space-y-1 pl-5">
            {cross!.attempts!.map((a) => (
              <li key={a.round}>{a.summary}</li>
            ))}
          </ol>
        </details>
      )}

      {(cross?.suggestions?.length ?? 0) > 0 && (
        <section aria-label="What you can try" className="space-y-1">
          <h4 className="text-[12px] font-semibold text-[#1c1a22]">What you can try</h4>
          <ul className="list-disc space-y-1 pl-5 text-[13px] text-[#3d3a45]">
            {cross!.suggestions!.map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
        </section>
      )}

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onRephrase(msg.question)}
          className="h-8 rounded-lg bg-[#4e2a84] px-3 text-[13px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
        >
          Rephrase
        </button>
        <button
          type="button"
          onClick={onReport}
          disabled={report === "sending" || report === "sent"}
          className="h-8 rounded-md border border-[#e6e4eb] bg-white px-3 text-[13px] text-[#1c1a22] hover:border-[#4e2a84] disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
        >
          {REPORT_LABEL[report]}
        </button>
      </div>

      {sqlCode && (
      <details className="text-[12px] text-[#6b6875]">
        <summary className="cursor-pointer select-none">Show SQL</summary>
        <pre className="mt-2 overflow-x-auto rounded-md border border-[#e6e4eb] bg-[#f7f6fa] p-2 font-mono text-[12px] text-[#1c1a22]">
          {sqlCode}
        </pre>
      </details>
      )}
      {checkerCode && (
        <details className="text-[12px] text-[#6b6875]">
          <summary className="cursor-pointer select-none">{checkerCodeLabel}</summary>
          <pre className="mt-2 overflow-x-auto rounded-md border border-[#e6e4eb] bg-[#f7f6fa] p-2 font-mono text-[12px] text-[#1c1a22]">
            {checkerCode}
          </pre>
        </details>
      )}

      {cross?.note && <p className="text-[12px] leading-relaxed text-[#6b6875]">{cross.note}</p>}
    </div>
  );
}
