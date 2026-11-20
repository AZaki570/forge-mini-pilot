"use client";

import { useEffect, useRef, useState } from "react";
import { FAQ, matchFaq } from "@/lib/faq";
import { ChatComposer } from "@/components/ChatComposer";

interface Turn {
  id: number;
  question: string;
  answer: string;
}

const NO_MATCH =
  "I can only answer the common questions listed here for now. Pick one of them, or try different words.";

/** Placeholder FAQ assistant. It looks like a chat but replies from fixed answers: no model is called. */
export function FaqView() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns]);

  const ask = (question: string) => {
    const q = question.trim();
    if (!q) return;
    const entry = FAQ.find((f) => f.question === q) ?? matchFaq(q);
    setTurns((prev) => [...prev, { id: prev.length + 1, question: q, answer: entry ? entry.answer : NO_MATCH }]);
    setInput("");
  };

  const unasked = FAQ.filter((f) => !turns.some((t) => t.question === f.question));

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#f7f6fa]">
      <div className="border-b border-[#e6e4eb] bg-white px-5 py-3">
        <h2 className="text-[16px] font-semibold text-[#1c1a22]">FAQ</h2>
        <p className="text-[14px] text-[#6b6875]">
          Common questions about SecureQuery.{" "}
          <span className="rounded-full bg-[#f1ecf8] px-2 py-0.5 text-[12px] font-medium text-[#3b1f66]">
            Placeholder: answers are written in advance, no AI involved.
          </span>
        </p>
      </div>

      <div ref={logRef} role="log" aria-live="polite" aria-label="FAQ conversation" className="min-h-0 flex-1 overflow-y-auto px-4 py-5">
        <div className="mx-auto max-w-2xl space-y-4">
          <div className="max-w-[min(94%,36rem)] rounded-lg border border-[#e6e4eb] bg-white px-4 py-3 text-[14px] leading-relaxed text-[#3d3a45]">
            Hi, I can answer common questions about how SecureQuery works. Pick one below or type your own.
          </div>

          {turns.map((t) => (
            <div key={t.id} className="space-y-3">
              <div className="flex justify-end">
                <div className="max-w-[min(85%,28rem)] rounded-lg bg-[#4e2a84] px-3.5 py-2.5 text-[14px] leading-relaxed text-white">
                  {t.question}
                </div>
              </div>
              <div className="max-w-[min(94%,36rem)] rounded-lg border border-[#e6e4eb] bg-white px-4 py-3 text-[14px] leading-relaxed text-[#3d3a45]">
                {t.answer}
              </div>
            </div>
          ))}

          {unasked.length > 0 && (
            <div>
              <p className="mb-2 text-[12px] font-medium text-[#55525e]">
                {turns.length === 0 ? "Common questions" : "More questions"}
              </p>
              <ul className="space-y-2" aria-label="Common questions">
                {unasked.map((f) => (
                  <li key={f.id}>
                    <button
                      type="button"
                      onClick={() => ask(f.question)}
                      className="w-full rounded-lg border border-[#e6e4eb] bg-white px-3.5 py-2.5 text-left text-[14px] text-[#3d3a45] hover:border-[#c9b8e6] hover:bg-[#faf9fc] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
                    >
                      {f.question}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      <div className="mx-auto w-full max-w-2xl">
        <ChatComposer
          value={input}
          onChange={setInput}
          onSubmit={ask}
          busy={false}
          onStop={() => {}}
          inputRef={inputRef}
          pins={[]}
          onAsk={ask}
          onUnpin={() => {}}
          pinsPersist={false}
          placeholder="Ask about SecureQuery"
          hint="Enter to send · Shift+Enter for a new line"
        />
      </div>
    </div>
  );
}
