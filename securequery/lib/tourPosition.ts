/** Where the tour card goes: next to the anchor, kept inside the viewport, or a sheet on a phone. */

export interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
}

export interface Size {
  width: number;
  height: number;
}

export type Side = "right" | "left" | "below" | "above";
export type Placement = Side | "center" | "sheet-top" | "sheet-bottom";

export interface Placed {
  top: number;
  left: number;
  width: number;
  placement: Placement;
}

export const PHONE_WIDTH = 640;
export const CARD_WIDTH = 360;
const GAP = 14;
const MARGIN = 12;

export function expand(rect: Rect, by: number): Rect {
  return { top: rect.top - by, left: rect.left - by, width: rect.width + by * 2, height: rect.height + by * 2 };
}

export function sameRect(a: Rect | null, b: Rect | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.top === b.top && a.left === b.left && a.width === b.width && a.height === b.height;
}

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(value, Math.max(low, high)));

function around(anchor: Rect, size: Size, view: Size, side: Side): Placed | null {
  let top: number;
  let left: number;
  if (side === "right") {
    left = anchor.left + anchor.width + GAP;
    top = anchor.top;
  } else if (side === "left") {
    left = anchor.left - GAP - size.width;
    top = anchor.top;
  } else if (side === "below") {
    top = anchor.top + anchor.height + GAP;
    left = anchor.left;
  } else {
    top = anchor.top - GAP - size.height;
    left = anchor.left;
  }
  const fits =
    left >= MARGIN &&
    top >= MARGIN &&
    left + size.width <= view.width - MARGIN &&
    top + size.height <= view.height - MARGIN;
  // Along the anchor's edge the card may slide to stay on screen; across it, it must fit as is.
  const slides = side === "right" || side === "left" ? fits || (left >= MARGIN && left + size.width <= view.width - MARGIN) : fits || (top >= MARGIN && top + size.height <= view.height - MARGIN);
  if (!slides) return null;
  return {
    top: clamp(top, MARGIN, view.height - size.height - MARGIN),
    left: clamp(left, MARGIN, view.width - size.width - MARGIN),
    width: size.width,
    placement: side,
  };
}

const OPPOSITE: Record<Side, Side> = { right: "left", left: "right", below: "above", above: "below" };

/**
 * Picks the card position. A phone gets a sheet at the top or bottom, whichever half the anchor is not in.
 * Otherwise the preferred side, then the opposite side, then the other sides; the centre when nothing fits.
 */
export function placeCard(anchor: Rect | null, size: Size, view: Size, prefer: Side = "right"): Placed {
  if (view.width < PHONE_WIDTH) {
    const width = view.width - MARGIN * 2;
    const inLowerHalf = anchor ? anchor.top + anchor.height / 2 > view.height / 2 : false;
    return inLowerHalf
      ? { top: MARGIN, left: MARGIN, width, placement: "sheet-top" }
      : { top: Math.max(MARGIN, view.height - size.height - MARGIN), left: MARGIN, width, placement: "sheet-bottom" };
  }
  const width = Math.min(size.width, view.width - MARGIN * 2);
  const sized = { width, height: size.height };
  if (anchor) {
    const order: Side[] = [prefer, OPPOSITE[prefer], "below", "above", "right", "left"];
    for (const side of order) {
      const placed = around(anchor, sized, view, side);
      if (placed) return placed;
    }
  }
  return {
    top: clamp((view.height - size.height) / 2, MARGIN, view.height - size.height - MARGIN),
    left: clamp((view.width - width) / 2, MARGIN, view.width - width - MARGIN),
    width,
    placement: "center",
  };
}

/** The element to focus next when Tab is pressed inside the tour: wraps at both ends. */
export function nextTabTarget<T>(items: readonly T[], current: T | null, backwards: boolean): T | null {
  if (items.length === 0) return null;
  const at = current === null ? -1 : items.indexOf(current);
  if (at === -1) return backwards ? items[items.length - 1] : items[0];
  const step = backwards ? -1 : 1;
  return items[(at + step + items.length) % items.length];
}
