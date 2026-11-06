import type { ColumnMeta, DatasetRecord } from "./types";

export function ageDecile(age: number): string {
  const d = Math.min(9, Math.floor(age / 10) * 10);
  return `${d}-${d + 9}`;
}

export function isHypertensive(
  row: DatasetRecord,
  sbpKey = "systolic_bp",
  dbpKey = "diastolic_bp",
): boolean {
  const sbp = Number(row[sbpKey]);
  const dbp = Number(row[dbpKey]);
  return (
    (Number.isFinite(sbp) && sbp >= 140) ||
    (Number.isFinite(dbp) && dbp >= 90)
  );
}

export function pickColumn(
  columns: ColumnMeta[],
  aliases: string[],
): string | null {
  for (const alias of aliases) {
    const hit = columns.find(
      (c) => c.name.toLowerCase() === alias.toLowerCase(),
    );
    if (hit) return hit.name;
  }
  return null;
}

export function numericColumnValues(
  rows: DatasetRecord[],
  column: string | null,
): number[] {
  if (!column) return [];
  return rows.map((r) => Number(r[column])).filter(Number.isFinite);
}
