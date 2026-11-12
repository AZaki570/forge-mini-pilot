import type { ColumnKind, ColumnMeta, Dataset, DatasetRecord } from "./types";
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

function parseCsvLine(line: string): string[] {
  const out: string[] = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]!;
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === "," && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

function inferKind(values: (string | number)[]): ColumnKind {
  let numeric = 0;
  let total = 0;
  for (const v of values) {
    if (v === "" || v === null || v === undefined) continue;
    total++;
    const n = typeof v === "number" ? v : Number(v);
    if (!Number.isNaN(n) && String(v).trim() !== "") numeric++;
  }
  if (total === 0) return "categorical";
  return numeric / total >= 0.85 ? "continuous" : "categorical";
}

export function parseCsvText(text: string, fileName: string): Dataset {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) {
    throw new Error("CSV must include a header and at least one data row.");
  }
  const headers = parseCsvLine(lines[0]!);
  const rawRows: string[][] = lines.slice(1).map(parseCsvLine);

  const rows: DatasetRecord[] = rawRows.map((cells) => {
    const rec: DatasetRecord = {};
    headers.forEach((h, i) => {
      rec[h] = cells[i] ?? "";
    });
    return rec;
  });

  const columns: ColumnMeta[] = headers.map((name) => {
    const colValues = rows.map((r) => r[name] ?? "");
    const kind = inferKind(colValues);
    const coerced = rows.map((r) => {
      const v = r[name];
      if (kind === "continuous") {
        // Keep blank cells blank. Number("") is 0, which used to turn
        // missing lab values into fake zeros.
        if (v === "" || v === null || v === undefined) return "";
        const n = Number(v);
        return Number.isNaN(n) ? "" : n;
      }
      return String(v ?? "");
    });
    rows.forEach((r, idx) => {
      r[name] = coerced[idx] as string | number;
    });
    return { name, kind };
  });

  const id = `upload-${Date.now()}`;
  return {
    id,
    name: fileName.replace(/\.csv$/i, ""),
    fileName,
    dictionaryFileName: "",
    dictionary: [],
    rows,
    columns,
    mountedAt: new Date().toISOString(),
  };
}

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
