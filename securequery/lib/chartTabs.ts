/** The tab to move to for an arrow key in a tab strip, wrapping at both ends; null for any other key. */
export function nextTab(current: number, key: string, count: number): number | null {
  if (count < 1) return null;
  if (key === "ArrowRight") return (current + 1) % count;
  if (key === "ArrowLeft") return (current - 1 + count) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}

/** A short, readable tab label: the chart's title, or "Chart N" when it has none. */
export function tabLabel(title: string | undefined | null, index: number): string {
  const text = (title ?? "").trim();
  return text || `Chart ${index + 1}`;
}
