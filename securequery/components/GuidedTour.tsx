"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { ArrowLeft, ArrowRight, Check, X } from "lucide-react";
import { TourPreview } from "@/components/TourPreview";
import { CARD_WIDTH, expand, nextTabTarget, placeCard, sameRect, type Placed, type Rect } from "@/lib/tourPosition";
import { TOUR_STEPS } from "@/lib/tourSteps";
import { browserStorage, nextFlag, readTourFlag, writeTourFlag, type TourAction, type TourFlag, type TourState } from "@/lib/tourState";

/** A visual onboarding tour. It never invokes dataset import or analysis actions. */
export function GuidedTour({
  state,
  dispatch,
  onExit,
}: {
  state: TourState;
  dispatch: (action: TourAction) => void;
  onExit: (outcome: TourFlag) => void;
}) {
  const step = TOUR_STEPS[state.index] ?? TOUR_STEPS[0]!;
  const cardRef = useRef<HTMLElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const [target, setTarget] = useState<Rect | null>(null);
  const [placed, setPlaced] = useState<Placed | null>(null);

  const findAnchor = useCallback(() => {
    if (typeof document === "undefined") return null;
    const candidates = step.anchor
      ? [step.anchor, step.view ? `nav-${step.view}` : null].filter((value): value is string => Boolean(value))
      : [step.view ? `nav-${step.view}` : null, "nav-workspace", "import-button"].filter(
          (value): value is string => Boolean(value),
        );
    for (const name of candidates) {
      const element = document.querySelector<HTMLElement>(`[data-tour="${name}"]`);
      if (!element) continue;
      const rect = element.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) return rect;
    }
    return null;
  }, [step.anchor, step.view]);

  const updatePlacement = useCallback(() => {
    const anchor = findAnchor();
    const nextTarget = anchor
      ? { top: anchor.top, left: anchor.left, width: anchor.width, height: anchor.height }
      : null;
    setTarget((current) => (sameRect(current, nextTarget) ? current : nextTarget));

    const card = cardRef.current;
    if (!card) return;
    const cardRect = card.getBoundingClientRect();
    const next = placeCard(
      anchor ? { top: anchor.top, left: anchor.left, width: anchor.width, height: anchor.height } : null,
      { width: CARD_WIDTH + 40, height: cardRect.height || 520 },
      { width: window.innerWidth, height: window.innerHeight },
      step.side ?? "right",
    );
    setPlaced((current) =>
      current && current.top === next.top && current.left === next.left && current.width === next.width && current.placement === next.placement
        ? current
        : next,
    );
  }, [findAnchor, step.side]);

  useLayoutEffect(() => {
    if (!previousFocus.current) {
      previousFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    updatePlacement();
    const onResize = () => updatePlacement();
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onResize, true);
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(onResize);
    if (cardRef.current) observer?.observe(cardRef.current);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onResize, true);
    };
  }, [findAnchor, updatePlacement]);

  useEffect(() => {
    const id = window.setTimeout(() => {
      cardRef.current?.querySelector<HTMLButtonElement>("[data-tour-autofocus]")?.focus();
    }, 0);
    return () => window.clearTimeout(id);
  }, [state.index]);

  const exit = (outcome: TourFlag) => {
    const storage = browserStorage();
    const saved = readTourFlag(storage);
    writeTourFlag(storage, nextFlag(saved, outcome));
    onExit(outcome);
    window.requestAnimationFrame(() => previousFocus.current?.focus());
  };

  const skip = () => exit("skipped");
  const advance = () => {
    if (state.index >= TOUR_STEPS.length - 1) {
      exit("done");
      return;
    }
    dispatch({ type: "next" });
  };

  const onKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      skip();
      return;
    }
    if (event.key !== "Tab" || !cardRef.current) return;
    const focusable = Array.from(
      cardRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    const next = nextTabTarget(focusable, document.activeElement as HTMLElement | null, event.shiftKey);
    if (!next) return;
    event.preventDefault();
    next.focus();
  };

  const highlight = target ? expand(target, 7) : null;
  const cardStyle = placed
    ? { top: placed.top, left: placed.left, width: placed.width }
    : { top: "50%", left: "50%", width: `min(${CARD_WIDTH + 40}px, calc(100vw - 24px))`, transform: "translate(-50%, -50%)" };

  return (
    <>
      {highlight ? (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed z-[81] rounded-xl border border-[#c9b8e6] [box-shadow:0_0_0_100vmax_rgba(28,26,34,0.62)]"
          style={{ top: highlight.top, left: highlight.left, width: highlight.width, height: highlight.height }}
        />
      ) : (
        <div aria-hidden="true" className="fixed inset-0 z-[80] bg-[rgba(28,26,34,0.62)]" />
      )}

      <section
        ref={cardRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="guided-tour-title"
        aria-describedby="guided-tour-description"
        onKeyDown={onKeyDown}
        className={`fixed z-[82] flex max-h-[calc(100dvh-24px)] flex-col overflow-hidden rounded-xl border border-[#e6e4eb] bg-white shadow-[0_20px_70px_rgba(18,12,28,0.30)] ${
          placed?.placement === "sheet-top" || placed?.placement === "sheet-bottom" ? "max-w-none" : "max-w-[calc(100vw-24px)]"
        }`}
        style={cardStyle}
      >
        <header className="flex shrink-0 items-start justify-between gap-3 border-b border-[#eeebf3] px-5 pb-3.5 pt-4">
          <div className="min-w-0 flex-1">
            <div className="mb-2 flex items-center gap-2">
              <span className="rounded-full bg-[#f1ecf8] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-[#4e2a84]">Guided tour</span>
              <span className="text-[11px] tabular-nums text-[#777381]">{state.index + 1} of {TOUR_STEPS.length}</span>
            </div>
            <div
              className="h-1 overflow-hidden rounded-full bg-[#eeebf3]"
              role="progressbar"
              aria-label="Tour progress"
              aria-valuemin={1}
              aria-valuemax={TOUR_STEPS.length}
              aria-valuenow={state.index + 1}
            >
              <div className="h-full rounded-full bg-[#4e2a84] transition-[width] duration-200" style={{ width: `${((state.index + 1) / TOUR_STEPS.length) * 100}%` }} />
            </div>
          </div>
          <button
            type="button"
            onClick={skip}
            aria-label="Skip tour"
            title="Skip tour"
            className="-mr-1 -mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[#6b6875] hover:bg-[#f7f6fa] hover:text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </header>

        <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto overscroll-contain px-5 py-4">
          <div>
            <h2 id="guided-tour-title" aria-live="polite" className="text-[19px] font-semibold leading-tight text-[#1c1a22]">{step.title}</h2>
            <div id="guided-tour-description" className="mt-2 space-y-2 text-[13px] leading-relaxed text-[#4d4a55]">
              {step.body.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
            </div>
          </div>
          {step.preview && <TourPreview kind={step.preview} />}
        </div>

        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-[#eeebf3] bg-[#fcfbfd] px-5 py-3">
          <button
            type="button"
            onClick={skip}
            className="rounded-lg px-2 py-1.5 text-[12px] font-medium text-[#6b6875] underline-offset-2 hover:text-[#1c1a22] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            Skip tour
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => dispatch({ type: "back" })}
              disabled={state.index === 0}
              className="inline-flex h-9 items-center gap-1 rounded-lg border border-[#d4d0dd] bg-white px-3 text-[12px] font-semibold text-[#3d3a45] hover:border-[#9f8ab9] disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden /> Back
            </button>
            <button
              type="button"
              data-tour-autofocus
              onClick={advance}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#4e2a84] px-3.5 text-[12px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            >
            {step.kind === "finish" ? <><Check className="h-3.5 w-3.5" aria-hidden /> Done</> : <>{state.index === 0 ? "Start tour" : "Next"} <ArrowRight className="h-3.5 w-3.5" aria-hidden /></>}
            </button>
          </div>
        </footer>
      </section>
    </>
  );
}
