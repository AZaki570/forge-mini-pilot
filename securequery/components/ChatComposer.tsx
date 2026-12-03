"use client";

import { useEffect, useLayoutEffect, useState, type RefObject } from "react";
import { ArrowUp, HelpCircle, Pin, Square, X } from "lucide-react";
import type { Pin as PinItem } from "@/lib/persist";

const MAX_HEIGHT_PX = 168;

/** What a good question names. Plain words, no jargon, so anyone can use it. */
const ASK_TIPS: { label: string; text: string }[] = [
  { label: "Who", text: "Say which patients to include, for example age 65 or older, or patients who were ventilated." },
  { label: "What to measure", text: "Name each measure: a count of patients, a mortality rate, an average length of stay." },
  { label: "How to group", text: "Say what to split by, for example by diagnosis category, or in bands such as 1-2, 3-5 and 6+ days." },
  { label: "When", text: "Give the window if it matters, such as the first three ICU days or the last day of the stay." },
  { label: "Return format", text: "Say exactly what you want back: one table, which columns it should have, one number, counts or percentages or both, or a particular chart." },
  { label: "Wording", text: "Use the names in the Variable Dictionary. If a term could mean two things, say which one." },
];

/**
 * The question box: one rounded field that grows with its text. Enter sends, Shift+Enter adds a line,
 * Escape stops a running analysis, and the send button turns into Stop while it runs.
 */
export function ChatComposer({
  value,
  onChange,
  onSubmit,
  busy,
  onStop,
  inputRef,
  pins,
  suggestions = [],
  onAsk,
  onUnpin,
  pinsPersist,
  placeholder = "Ask a question",
  guideOpen = false,
  hint = "Enter to send · Shift+Enter for a new line · / to focus",
}: {
  value: string;
  onChange: (next: string) => void;
  onSubmit: (question: string) => void;
  busy: boolean;
  onStop: () => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  pins: PinItem[];
  /** Starter questions, shown as chips above the box. */
  suggestions?: string[];
  onAsk: (question: string) => void;
  onUnpin: (question: string) => void;
  pinsPersist: boolean;
  placeholder?: string;
  hint?: string;
  /** First visit to the page, before any question has been asked: the guide button says so. It never opens by itself. */
  guideOpen?: boolean;
}) {
  const newHere = guideOpen;
  const [guide, setGuide] = useState(false);
  // Escape closes the guide (and does not also stop a running analysis).
  useEffect(() => {
    if (!guide) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setGuide(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [guide]);
  // Grow to fit the text, up to a cap, then scroll inside the box.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [value, inputRef]);

  const canSend = value.trim().length > 0 && !busy;

  return (
    <div data-tour="composer" className="border-t border-[#e6e4eb] bg-white px-3 pb-3 pt-2.5">
      {pins.length > 0 && (
        <div className="mb-2.5">
          <p className="mb-1 flex items-center gap-1 text-[12px] font-medium text-[#55525e]">
            <Pin className="h-3 w-3" aria-hidden /> Pinned
            {!pinsPersist && (
              <span className="font-normal text-[#6b6875]"> · this session only. Remember the dataset to keep them.</span>
            )}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {pins.map((pin) => (
              <span key={pin.id} className="inline-flex max-w-full items-center rounded-md border border-[#c9b8e6] bg-[#f4f0fa]">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onAsk(pin.question)}
                  title={pin.question}
                  className="min-w-0 truncate px-2.5 py-1.5 text-left text-[13px] text-[#3b1f66] hover:underline disabled:opacity-50"
                >
                  {pin.question}
                </button>
                <button
                  type="button"
                  onClick={() => onUnpin(pin.question)}
                  aria-label={`Unpin: ${pin.question}`}
                  className="shrink-0 rounded-r-md px-1.5 py-1.5 text-[#6b6875] hover:text-[#1c1a22]"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      {suggestions.length > 0 && (
        <div className="mb-2.5 flex flex-wrap gap-1.5">
          {suggestions.map((p) => (
            <button
              key={p}
              type="button"
              disabled={busy}
              onClick={() => onAsk(p)}
              className="rounded-full border border-[#e4daf2] bg-[#faf8fd] px-3 py-1.5 text-left text-[13px] text-[#3d3a45] hover:border-[#4e2a84] hover:bg-[#f1ecf8] disabled:opacity-50"
            >
              {p}
            </button>
          ))}
        </div>
      )}

      <div className="relative mb-2">
        <button
          type="button"
          onClick={() => setGuide((open) => !open)}
          aria-expanded={guide}
          aria-controls="ask-guide"
          className="flex w-full items-center gap-2 rounded-lg border border-[#4e2a84] bg-[#f4f0fa] px-3 py-2 text-left text-[14px] font-semibold text-[#3b1f66] hover:bg-[#ebe3f6] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
        >
          <HelpCircle className="h-4 w-4 shrink-0" aria-hidden />
          <span>How to ask a question for the best results</span>
          <span className="ml-auto shrink-0 text-[12px] font-medium underline underline-offset-2">
            {guide ? "Close" : newHere ? "New here? Open" : "Open"}
          </span>
        </button>
        {guide && (
          <div
            id="ask-guide"
            role="dialog"
            aria-label="How to ask for the best results"
            className="absolute bottom-full left-0 z-20 mb-2 max-h-[min(60vh,28rem)] w-[min(34rem,calc(100vw-2rem))] overflow-y-auto rounded-xl border border-[#d4d0dd] bg-white p-4 text-[13px] text-[#3d3a45] shadow-[0_8px_28px_rgba(28,26,34,0.16)]"
          >
            <div className="mb-2 flex items-start justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-[#1c1a22]">How to ask for the best results</h3>
              <button
                type="button"
                onClick={() => setGuide(false)}
                aria-label="Close the guide"
                className="rounded-md p-1 text-[#6b6875] hover:bg-[#f4f0fa] hover:text-[#1c1a22]"
              >
                <X className="h-4 w-4" aria-hidden />
              </button>
            </div>
            <div className="space-y-2.5">
              <p className="text-[14px] leading-relaxed text-[#1c1a22]">
                <strong className="font-semibold">Specificity matters a lot.</strong> The more specific the question, the better
                the answer. You can even say the exact format you want back, such as the columns of the table or the kind of chart.
              </p>
              <ul className="space-y-1.5">
                {ASK_TIPS.map((tip) => (
                  <li key={tip.label}>
                    <span className="font-semibold text-[#1c1a22]">{tip.label}.</span> {tip.text}
                  </li>
                ))}
              </ul>
              <div className="grid gap-2 sm:grid-cols-2">
                <p className="rounded-md bg-[#f7f6fa] px-3 py-2 text-[#55525e]">
                  <span className="font-semibold text-[#1c1a22]">Vague:</span> &ldquo;How did the older patients do?&rdquo;
                </p>
                <p className="rounded-md bg-[#f7f6fa] px-3 py-2 text-[#55525e]">
                  <span className="font-semibold text-[#1c1a22]">Specific:</span> &ldquo;Among patients aged 65 or older, show the
                  number of patients and the in-hospital mortality rate for each diagnosis category, as one table with a column
                  for each.&rdquo;
                </p>
              </div>
              <p className="text-[#55525e]">
                Ask one thing at a time when you can. A question with a second table that is grouped differently is answered in
                parts, and a vague question may come back with a question of its own.
              </p>
            </div>
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (canSend) onSubmit(value);
        }}
        className="flex items-end gap-2 rounded-xl border border-[#d4d0dd] bg-white py-2 pl-3.5 pr-2 focus-within:border-[#4e2a84] focus-within:ring-1 focus-within:ring-[#4e2a84]"
      >
        <textarea
          ref={inputRef}
          name="question"
          data-bare-focus
          style={{ outline: "none" }} // the box around it draws the focus ring; the app-wide ring would nest a second one
          rows={1}
          autoComplete="off"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape" && busy) {
              e.preventDefault();
              onStop();
              return;
            }
            // Enter sends; Shift+Enter is a new line; never send mid-composition (IME).
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (canSend) onSubmit(value);
            }
          }}
          placeholder={placeholder}
          aria-label="Ask a question"
          className="max-h-[168px] min-h-6 flex-1 resize-none bg-transparent py-1 text-[14px] leading-6 text-[#1c1a22] outline-none placeholder:text-[#6b6875]"
        />
        {busy ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop analysis"
            title="Stop (Esc)"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#1c1a22] text-white hover:bg-[#3d3a45] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!canSend}
            aria-label="Send question"
            title="Send (Enter)"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#4e2a84] text-white hover:bg-[#3b1f66] disabled:bg-[#d4d0dd] disabled:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            <ArrowUp className="h-4 w-4" strokeWidth={2.5} aria-hidden />
          </button>
        )}
      </form>
      <p className="mt-1.5 px-1 text-[12px] text-[#6b6875]">{hint}</p>
    </div>
  );
}
