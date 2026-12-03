"use client";

import { useEffect } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { isCached, isHeavy, seed } from "@/lib/heavyCompute";
import { insightSteps } from "@/lib/insightBundle";
import { profileSteps } from "@/components/views/VariableDictionaryView";

type IdleHandle = { cancel: () => void };

/** Runs `task` when the browser is idle (or soon after, where there is no idle callback). */
function whenIdle(task: () => void): IdleHandle {
  if (typeof window.requestIdleCallback === "function") {
    const id = window.requestIdleCallback(task, { timeout: 4_000 });
    return { cancel: () => window.cancelIdleCallback(id) };
  }
  const id = window.setTimeout(task, 1_000);
  return { cancel: () => window.clearTimeout(id) };
}

/**
 * Prepares the Variable Dictionary and Dataset Insights for the loaded dataset in the background, in small steps and
 * only when the browser is idle, so opening either page finds its work done instead of showing a loading screen and
 * nothing here blocks typing or scrolling for long. A page opened meanwhile computes its own copy (`seed` keeps it).
 * Renders nothing.
 */
export function BackgroundWarmUp() {
  const { activeDataset } = useDataset();

  useEffect(() => {
    if (!activeDataset) return;
    let cancelled = false;
    let handle: IdleHandle | null = null;
    const jobs: { name: string; steps: Generator<void, unknown> }[] = [
      { name: "dict-profiles", steps: profileSteps(activeDataset) },
      { name: "insight-page", steps: insightSteps(activeDataset) },
    ]
      // Insights on a large dataset has stretches of seconds that cannot be split finely enough to run behind the
      // user's back: it is computed when the page is opened, behind that page's loading screen.
      .filter((job) => !(job.name === "insight-page" && isHeavy(activeDataset)))
      .filter((job) => !isCached(`${job.name}:gate`, activeDataset));

    const next = () => {
      if (cancelled || jobs.length === 0) return;
      handle = whenIdle(() => {
        if (cancelled) return;
        const job = jobs[0]!;
        try {
          const step = job.steps.next();
          if (step.done) {
            seed(job.name, activeDataset, step.value);
            seed(`${job.name}:gate`, activeDataset, true);
            jobs.shift();
          }
        } catch (err) {
          // A page that cannot be prepared shows its own error when opened; the rest still warms.
          console.warn("Background preparation failed:", err);
          jobs.shift();
        }
        next();
      });
    };
    // Let the page load and take its first clicks before any preparation starts.
    const start = window.setTimeout(next, 3_000);
    return () => {
      cancelled = true;
      window.clearTimeout(start);
      handle?.cancel();
    };
  }, [activeDataset]);

  return null;
}
