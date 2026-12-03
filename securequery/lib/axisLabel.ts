/** Shortens a long column name from the middle so both its start and its end stay readable. */
export function shortName(name: string, max = 18): string {
  if (name.length <= max) return name;
  const keep = max - 1;
  const head = Math.ceil(keep * 0.6);
  const tail = keep - head;
  return `${name.slice(0, head)}…${tail > 0 ? name.slice(name.length - tail) : ""}`;
}
