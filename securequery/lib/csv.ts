import type { ColumnMeta, Dataset, DatasetRecord } from "./types";
import { codebookForDataset } from "./codebook";

function escapeCsvCell(value: string | number): string {
  const s = String(value ?? "");
  if (/[",\n\r]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

/** Re-serialize a mounted dataset for the SQL agent API. */
export function serializeDatasetToCsv(dataset: Dataset): string {
  const headers = dataset.columns.map((c) => c.name);
  const lines = [headers.map(escapeCsvCell).join(",")];
  for (const row of dataset.rows) {
    lines.push(
      headers.map((h) => escapeCsvCell(row[h] ?? "")).join(","),
    );
  }
  return lines.join("\n");
}

/** Re-serialize codebook rows for agent dictionary ingest. */
export function serializeDictionaryToCsv(dataset: Dataset): string {
  const entries = codebookForDataset(dataset);
  const header = [
    "variable",
    "level",
    "type",
    "units_or_values",
    "description",
    "label",
    "cdisc_domain",
    "terminology",
    "unit",
    "reference_range",
    "collection_method",
    "validation_rule",
    "kind",
  ].join(",");
  const lines = entries.map((e) =>
    [
      escapeCsvCell(e.variable),
      escapeCsvCell(e.level ?? ""),
      escapeCsvCell(e.dataType ?? (e.kind === "continuous" ? "numeric" : "categorical")),
      escapeCsvCell(
        e.unitsOrValues ??
          [e.unit, e.referenceRange]
            .filter((value) => Boolean(value) && value !== "—" && value !== "-")
            .join(" "),
      ),
      escapeCsvCell(e.description ?? e.label),
      escapeCsvCell(e.label),
      escapeCsvCell(e.cdiscDomain),
      escapeCsvCell(e.terminology),
      escapeCsvCell(e.unit),
      escapeCsvCell(e.referenceRange),
      escapeCsvCell(e.collectionMethod),
      escapeCsvCell(e.validationRule),
      escapeCsvCell(e.kind),
    ].join(","),
  );
  return [header, ...lines].join("\n");
}

export { parseCsvText, parseCsvTextAsync } from "./csvFast";

export function filterRowsBySearch(
  rows: DatasetRecord[],
  columns: ColumnMeta[],
  query: string,
): DatasetRecord[] {
  const q = query.trim().toLowerCase();
  if (!q) return rows;
  return rows.filter((row) =>
    columns.some((c) => String(row[c.name] ?? "").toLowerCase().includes(q)),
  );
}

export function downloadTextFile(filename: string, content: string, mime = "text/csv;charset=utf-8;") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
