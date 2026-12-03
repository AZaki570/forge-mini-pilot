/** Pure state for the guided tour: where the person is, and whether they have seen or dismissed it. */

export const TOUR_STORAGE_KEY = "securequery.tour";

/** "done": finished once. "skipped": dismissed before the end. Absent: never seen. */
export type TourFlag = "done" | "skipped";

export interface TourState {
  open: boolean;
  index: number;
}

export type TourAction =
  | { type: "start" }
  | { type: "next" }
  | { type: "back" }
  | { type: "close" }
  | { type: "goto"; index: number };

export const TOUR_CLOSED: TourState = { open: false, index: 0 };

const clamp = (value: number, count: number) => Math.max(0, Math.min(value, Math.max(0, count - 1)));

/** `next` on the last step closes the tour; `back` on the first step stays put. */
export function tourReducer(state: TourState, action: TourAction, stepCount: number): TourState {
  switch (action.type) {
    case "start":
      return { open: true, index: 0 };
    case "next":
      if (!state.open) return state;
      return state.index >= stepCount - 1 ? TOUR_CLOSED : { open: true, index: state.index + 1 };
    case "back":
      return state.open ? { open: true, index: clamp(state.index - 1, stepCount) } : state;
    case "goto":
      return state.open ? { open: true, index: clamp(action.index, stepCount) } : state;
    case "close":
      return TOUR_CLOSED;
  }
}

type ReadableStorage = Pick<Storage, "getItem">;
type WritableStorage = Pick<Storage, "setItem">;

/** The saved flag, or null when nothing is saved or storage cannot be read. */
export function readTourFlag(storage: ReadableStorage | null | undefined): TourFlag | null {
  try {
    const value = storage?.getItem(TOUR_STORAGE_KEY);
    return value === "done" || value === "skipped" ? value : null;
  } catch {
    return null;
  }
}

/** Saves the flag. Returns false when storage is blocked; the tour works without it. */
export function writeTourFlag(storage: WritableStorage | null | undefined, flag: TourFlag): boolean {
  try {
    if (!storage) return false;
    storage.setItem(TOUR_STORAGE_KEY, flag);
    return true;
  } catch {
    return false;
  }
}

/** Browser storage, or null when it is blocked (private windows, strict settings). */
export function browserStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** A dismissed tour stays dismissed; finishing once is remembered over an earlier skip. */
export function nextFlag(current: TourFlag | null, outcome: TourFlag): TourFlag {
  return current === "done" ? "done" : outcome;
}
