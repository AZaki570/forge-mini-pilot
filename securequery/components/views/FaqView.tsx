"use client";

import { useMemo, useState } from "react";
import { FAQ, FAQ_CATEGORIES, matchFaq, type FaqEntry } from "@/lib/faq";

function matches(entry: FaqEntry, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    entry.question.toLowerCase().includes(q) ||
    entry.answer.toLowerCase().includes(q) ||
    entry.keywords.some((k) => k.includes(q))
  );
}

/** A normal FAQ page: search box, questions grouped by topic, each opening to its answer. */
export function FaqView() {
  const [query, setQuery] = useState("");

  const visible = useMemo(() => {
    const direct = FAQ.filter((entry) => matches(entry, query));
    if (direct.length > 0 || !query.trim()) return direct;
    const closest = matchFaq(query);
    return closest ? [closest] : [];
  }, [query]);

  const searching = query.trim().length > 0;

  return (
    <div className="h-full overflow-y-auto bg-[#f7f6fa]">
      <div className="border-b border-[#e6e4eb] bg-white px-5 py-6">
        <div className="mx-auto max-w-3xl">
          <h2 className="text-[22px] font-semibold text-[#1c1a22]">Frequently asked questions</h2>
          <p className="mt-1 text-[14px] leading-relaxed text-[#55525e]">
            SecureQuery lets you ask questions about clinical data in plain English and get answers that are
            checked by two independent methods. Find out how it works, what it offers and how your data is handled.
          </p>
          <label className="mt-4 block">
            <span className="sr-only">Search the FAQ</span>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search questions, for example “privacy” or “import”"
              className="w-full rounded-lg border border-[#d9d6e0] bg-white px-3.5 py-2.5 text-[14px] text-[#1c1a22] placeholder:text-[#8a8794] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            />
          </label>
        </div>
      </div>

      <div className="mx-auto max-w-3xl space-y-8 px-5 py-6">
        {visible.length === 0 ? (
          <p className="rounded-lg border border-[#e6e4eb] bg-white px-4 py-5 text-[14px] text-[#55525e]">
            No questions match “{query}”. Try a different word, such as “data”, “chart” or “verify”.
          </p>
        ) : (
          FAQ_CATEGORIES.map((category) => {
            const entries = visible.filter((entry) => entry.category === category);
            if (entries.length === 0) return null;
            return (
              <section key={category} aria-labelledby={`faq-${category}`}>
                <h3 id={`faq-${category}`} className="mb-2 text-[13px] font-semibold uppercase tracking-wide text-[#6b6875]">
                  {category}
                </h3>
                <div className="divide-y divide-[#eeebf3] rounded-lg border border-[#e6e4eb] bg-white">
                  {entries.map((entry) => (
                    <details key={entry.id} className="group px-4 py-3" open={searching && visible.length <= 3}>
                      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-[15px] font-medium text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] [&::-webkit-details-marker]:hidden">
                        {entry.question}
                        <span aria-hidden className="text-[18px] leading-none text-[#4e2a84] transition-transform group-open:rotate-45">
                          +
                        </span>
                      </summary>
                      <p className="mt-2 text-[14px] leading-relaxed text-[#3d3a45]">{entry.answer}</p>
                    </details>
                  ))}
                </div>
              </section>
            );
          })
        )}
      </div>
    </div>
  );
}
