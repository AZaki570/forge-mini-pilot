"use client";

import { useState } from "react";
import { Check, Copy, Pencil, Pin, RotateCcw } from "lucide-react";
import type { AnalysisResult } from "@/lib/types";

const button =
  "inline-flex h-8 w-8 items-center justify-center rounded-md text-[#6b6875] hover:bg-[#f1ecf8] hover:text-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] disabled:opacity-40 disabled:hover:bg-transparent aria-pressed:text-[#4e2a84]";

/** Row under an answer, as in Claude and ChatGPT: copy, retry, edit the question, pin it. */
export function AnswerActions({
  msg,
  text,
  pinned,
  busy,
  onRetry,
  onEdit,
  onTogglePin,
}: {
  msg: AnalysisResult;
  /** What Copy puts on the clipboard (the answer as prose). */
  text: string;
  pinned: boolean;
  busy: boolean;
  onRetry: () => void;
  onEdit: () => void;
  onTogglePin: () => void;
}) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div role="group" aria-label={`Actions for: ${msg.question}`} className="-ml-1 mt-1.5 flex items-center gap-0.5">
      <button type="button" onClick={copy} aria-label={copied ? "Copied" : "Copy answer"} title={copied ? "Copied" : "Copy answer"} className={button}>
        {copied ? <Check className="h-4 w-4" aria-hidden /> : <Copy className="h-4 w-4" aria-hidden />}
      </button>
      <button type="button" onClick={onRetry} disabled={busy} aria-label="Ask again" title="Ask again" className={button}>
        <RotateCcw className="h-4 w-4" aria-hidden />
      </button>
      <button type="button" onClick={onEdit} aria-label="Edit question" title="Edit question" className={button}>
        <Pencil className="h-4 w-4" aria-hidden />
      </button>
      <button type="button" onClick={onTogglePin} aria-pressed={pinned} aria-label={pinned ? "Unpin question" : "Pin question"} title={pinned ? "Unpin question" : "Pin question"} className={button}>
        <Pin className={`h-4 w-4 ${pinned ? "fill-current" : ""}`} aria-hidden />
      </button>
      <span className="sr-only" aria-live="polite">{copied ? "Answer copied" : ""}</span>
    </div>
  );
}
