import { reusedLine } from "@/lib/reused";
import type { Reused } from "@/lib/types";

/** One quiet line under an answer that came from the store, with a way to compute it again. */
export function ReusedNote({ reused, onRerun, busy }: { reused: Reused; onRerun: () => void; busy?: boolean }) {
  return (
    <p className="mb-2 text-[12px] text-[#6b6875]">
      {reusedLine(reused)}
      {" · "}
      <button
        type="button"
        onClick={onRerun}
        disabled={busy}
        aria-label="Re-run this question for a fresh answer"
        className="font-medium text-[#4e2a84] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] disabled:opacity-50"
      >
        Re-run
      </button>
    </p>
  );
}
