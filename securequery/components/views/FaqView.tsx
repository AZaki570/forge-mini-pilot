"use client";

import { useEffect, useMemo, useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { FAQ, FAQ_CATEGORIES, FAQ_CATEGORY_DESCRIPTIONS, matchFaq, type FaqCategory, type FaqEntry } from "@/lib/faq";

function matches(entry: FaqEntry, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    entry.question.toLowerCase().includes(q) ||
    entry.answer.toLowerCase().includes(q) ||
    entry.keywords.some((k) => k.includes(q))
  );
}

const QUICK_ANSWERS = [
  { label: "Import a dataset", id: "import" },
  { label: "Check an answer", id: "two-checks" },
  { label: "Look up one patient", id: "lookup" },
  { label: "Understand data privacy", id: "model-sees" },
];

/** A normal FAQ page: search, topic filter, questions that open to their answers. */
export function FaqView() {
  const { setNav } = useDataset();
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState<FaqCategory | "all">("all");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [jumpTo, setJumpTo] = useState<string | null>(null);

  const searching = query.trim().length > 0;

  const results = useMemo(() => {
    const inTopic = FAQ.filter((entry) => topic === "all" || entry.category === topic);
    const direct = inTopic.filter((entry) => matches(entry, query));
    if (direct.length > 0 || !searching) return { entries: direct, closest: false };
    const closest = matchFaq(query);
    return closest && inTopic.includes(closest)
      ? { entries: [closest], closest: true }
      : { entries: [], closest: false };
  }, [query, topic, searching]);
  const visible = results.entries;

  // Open a small set of direct search results once, while leaving the user free to close any answer.
  useEffect(() => {
    if (searching && visible.length > 0 && visible.length <= 3 && !results.closest) {
      setOpen(new Set(visible.map((entry) => entry.id)));
    }
  }, [query, topic, searching, visible, results.closest]);

  useEffect(() => {
    if (!jumpTo) return;
    document.getElementById(`faq-entry-${jumpTo}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    setJumpTo(null);
  }, [jumpTo, visible]);

  const countIn = (category: FaqCategory) => FAQ.filter((e) => e.category === category && matches(e, query)).length;
  const allOpen = visible.length > 0 && visible.every((entry) => open.has(entry.id));

  const toggle = (id: string, isOpen: boolean) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (isOpen) next.add(id);
      else next.delete(id);
      return next;
    });

  const pill = (active: boolean) =>
    `rounded-full border px-3 py-1 text-[13px] font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
      active ? "border-[#4e2a84] bg-[#4e2a84] text-white" : "border-[#d9d6e0] bg-white text-[#3d3a45] hover:border-[#c9b8e6]"
    }`;

  const goToFaq = (id: string) => {
    const entry = FAQ.find((item) => item.id === id);
    if (!entry) return;
    setQuery("");
    setTopic(entry.category);
    setOpen(new Set([entry.id]));
    setJumpTo(entry.id);
  };

  return (
    <div className="h-full overflow-y-auto bg-[#f7f6fa]">
      <div className="border-b border-[#e6e4eb] bg-white px-5 py-6">
        <div className="mx-auto max-w-3xl">
          <h2 className="text-[22px] font-semibold text-[#1c1a22]">Frequently asked questions</h2>
          <p className="mt-1 text-[14px] leading-relaxed text-[#55525e]">
            Search for a topic or browse by section. Open any question for a clear answer, an example, or a next step.
          </p>
          <label className="mt-4 block">
            <span className="sr-only">Search the FAQ</span>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search topics like privacy, importing data, or patient lookup"
              className="w-full rounded-lg border border-[#d9d6e0] bg-white px-3.5 py-2.5 text-[14px] text-[#1c1a22] placeholder:text-[#8a8794] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            />
          </label>
          <div className="mt-4">
            <p className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-[#6b6875]">Quick answers</p>
            <div className="flex flex-wrap gap-2">
              {QUICK_ANSWERS.map(({ label, id }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => goToFaq(id)}
                  className="rounded-lg border border-[#e6e4eb] bg-[#faf9fc] px-3 py-2 text-[13px] font-medium text-[#3d3a45] hover:border-[#c9b8e6] hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Filter by topic">
            <button type="button" aria-pressed={topic === "all"} onClick={() => setTopic("all")} className={pill(topic === "all")}>
              All topics
            </button>
            {FAQ_CATEGORIES.map((category) => (
              <button
                key={category}
                type="button"
                aria-pressed={topic === category}
                onClick={() => setTopic(category)}
                className={pill(topic === category)}
              >
                {category}
                <span className={`ml-1.5 text-[12px] ${topic === category ? "text-white/80" : "text-[#6b6875]"}`}>{countIn(category)}</span>
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="mx-auto max-w-3xl px-5 py-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 text-[13px] text-[#6b6875]" aria-live="polite">
          <span>
            {results.closest
              ? `Closest match for “${query.trim()}”`
              : searching
                ? `${visible.length} ${visible.length === 1 ? "result" : "results"} for “${query.trim()}”`
              : `${visible.length} questions`}
            {searching && (
              <button type="button" onClick={() => setQuery("")} className="ml-2 font-medium text-[#4e2a84] hover:underline">
                Clear search
              </button>
            )}
          </span>
          {visible.length > 1 && (
            <button
              type="button"
              onClick={() => setOpen(allOpen ? new Set() : new Set(visible.map((entry) => entry.id)))}
              className="font-medium text-[#4e2a84] hover:underline"
            >
              {allOpen ? "Collapse all" : "Expand all"}
            </button>
          )}
        </div>

        {visible.length === 0 ? (
          <div className="rounded-lg border border-[#e6e4eb] bg-white px-4 py-5 text-[14px] text-[#55525e]">
            <p>Nothing matches “{query}”. Try a shorter term like “data”, “chart”, or “verify”, or browse all topics.</p>
            <button
              type="button"
              onClick={() => {
                setQuery("");
                setTopic("all");
              }}
              className="mt-3 font-medium text-[#4e2a84] hover:underline"
            >
              Clear search and show all topics
            </button>
          </div>
        ) : (
          <div className="space-y-8">
            {FAQ_CATEGORIES.map((category) => {
              const entries = visible.filter((entry) => entry.category === category);
              if (entries.length === 0) return null;
              return (
                <section key={category} aria-labelledby={`faq-${category}`}>
                  <h3 id={`faq-${category}`} className="mb-1 text-[13px] font-semibold uppercase tracking-wide text-[#6b6875]">
                    {category}
                  </h3>
                  <p className="mb-2 text-[13px] leading-relaxed text-[#6b6875]">{FAQ_CATEGORY_DESCRIPTIONS[category]}</p>
                  <div className="divide-y divide-[#eeebf3] rounded-lg border border-[#e6e4eb] bg-white">
                    {entries.map((entry) => (
                      <details
                        key={entry.id}
                        id={`faq-entry-${entry.id}`}
                        className="group px-4 py-3"
                        open={open.has(entry.id)}
                        onToggle={(event) => toggle(entry.id, event.currentTarget.open)}
                      >
                        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-[15px] font-medium text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] [&::-webkit-details-marker]:hidden">
                          {entry.question}
                          <span aria-hidden className="text-[18px] leading-none text-[#4e2a84] transition-transform group-open:rotate-45">
                            +
                          </span>
                        </summary>
                        <p className="mt-2 max-w-2xl text-[14px] leading-relaxed text-[#3d3a45]">{entry.answer}</p>
                      </details>
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
        )}

        <div className="mt-10 rounded-lg border border-[#e6e4eb] bg-white px-4 py-4">
          <h3 className="text-[14px] font-semibold text-[#1c1a22]">Didn&apos;t find your answer?</h3>
          <p className="mt-1 text-[13.5px] leading-relaxed text-[#55525e]">
            Ask your question in the Analysis Workspace. If an answer could not be verified, use &ldquo;Send to data team&rdquo; on it and
            the question is saved for follow-up.
          </p>
          <button
            type="button"
            onClick={() => setNav("workspace")}
            className="mt-3 rounded-lg bg-[#4e2a84] px-4 py-2 text-[13.5px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            Go to Analysis Workspace
          </button>
        </div>
      </div>
    </div>
  );
}
