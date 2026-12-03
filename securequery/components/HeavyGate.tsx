"use client";

import type { ReactNode } from "react";
import { useHeavyReady } from "@/lib/heavyCompute";
import type { Dataset } from "@/lib/types";

/** Shows a loading screen while a large dataset is prepared for a page, then the page itself. */
export function HeavyGate({
  name,
  dataset,
  prepare,
  title,
  children,
}: {
  name: string;
  dataset: Dataset;
  /** Stable (module-level) function that fills the caches the page reads. */
  prepare: (d: Dataset) => void;
  title: string;
  children: ReactNode;
}) {
  const ready = useHeavyReady(name, dataset, prepare);
  if (ready) return <>{children}</>;
  return <LoadingScreen title={title} rows={dataset.rows.length} columns={dataset.columns.length} />;
}

export function LoadingScreen({ title, rows, columns }: { title: string; rows: number; columns: number }) {
  return (
    <div role="status" aria-live="polite" className="flex h-full min-h-[320px] flex-col items-center justify-center gap-5 bg-[#f7f6fa] px-6 py-10 text-center">
      <span
        aria-hidden
        className="h-9 w-9 animate-spin rounded-full border-[3px] border-[#e6e4eb] border-t-[#4e2a84] motion-reduce:animate-none"
      />
      <div>
        <p className="text-[18px] font-semibold text-[#1c1a22]">{title}</p>
        <p className="mt-1 text-[14px] text-[#55525e]">
          Going through {rows.toLocaleString("en-US")} rows and {columns.toLocaleString("en-US")} variables.{" "}
          {rows > 300_000 ? "This is a very large file, so it can take 30 seconds or more." : "Large files can take a few seconds."}
        </p>
      </div>
      <div aria-hidden className="grid w-full max-w-xl grid-cols-3 gap-3">
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-16 rounded-lg border border-[#e6e4eb] bg-white motion-safe:animate-pulse" />
        ))}
      </div>
    </div>
  );
}
