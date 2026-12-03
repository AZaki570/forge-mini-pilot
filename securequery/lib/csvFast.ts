/**
 * Fast CSV reading for large files. One pass builds the rows and counts, per column, how many cells are numbers;
 * a second pass turns the numeric columns into numbers. The work is a generator, so it can run all at once
 * (`parseCsvText`) or in slices with progress and a breath for the page between them (`parseCsvTextAsync`).
 *
 * Same results as the original line-by-line reader for ordinary files: cells are trimmed, blank lines are skipped,
 * short rows are padded and long rows cut to the header's width, and a column is numeric when at least 85% of its
 * non-empty cells are numbers (blank numeric cells stay blank, never 0).
 */
import { parseDelimited } from "./tableParse";
import type { ColumnKind, ColumnMeta, Dataset, DatasetRecord } from "./types";

const SLICE_ROWS = 20_000;
const NUMERIC_SHARE = 0.85;

type Cells = string[];

/** Yields a progress fraction after each slice of rows, and returns the finished dataset. */
export function* parseCsvJob(text: string, fileName: string): Generator<number, Dataset, void> {
  const next = rowReader(text);
  const first = next();
  if (!first) throw new Error("CSV must include a header and at least one data row.");
  const headers = first.cells.map((c) => c.trim());
  const width = headers.length;
  const total = new Int32Array(width);
  const numeric = new Int32Array(width);
  const rows: DatasetRecord[] = [];

  for (let row = next(); row; row = next()) {
    const rec: DatasetRecord = {};
    const cells = row.cells;
    for (let j = 0; j < width; j++) {
      const raw = cells[j];
      const v = raw === undefined ? "" : raw.trim();
      rec[headers[j]!] = v;
      if (v !== "") {
        total[j]!++;
        if (!Number.isNaN(Number(v))) numeric[j]!++;
      }
    }
    rows.push(rec);
    if (rows.length % SLICE_ROWS === 0) yield Math.min(0.85, row.progress * 0.85);
  }
  if (rows.length === 0) throw new Error("CSV must include a header and at least one data row.");

  const columns: ColumnMeta[] = headers.map((name, j) => {
    const kind: ColumnKind = total[j]! > 0 && numeric[j]! / total[j]! >= NUMERIC_SHARE ? "continuous" : "categorical";
    return { name, kind };
  });

  // Turn the numeric columns into numbers. A blank or non-numeric cell stays blank: Number("") is 0, which would
  // turn a missing lab value into a fake zero.
  const continuous = columns.filter((c) => c.kind === "continuous").map((c) => c.name);
  for (let start = 0; start < rows.length; start += SLICE_ROWS) {
    const end = Math.min(rows.length, start + SLICE_ROWS);
    for (let i = start; i < end; i++) {
      const rec = rows[i]!;
      for (const name of continuous) {
        const v = rec[name] as string;
        if (v === "") continue;
        const n = Number(v);
        rec[name] = Number.isNaN(n) ? "" : n;
      }
    }
    yield 0.85 + 0.15 * (end / rows.length);
  }

  return {
    id: `upload-${Date.now()}`,
    name: fileName.replace(/\.csv$/i, ""),
    fileName,
    dictionaryFileName: "",
    dictionary: [],
    rows,
    columns,
    mountedAt: new Date().toISOString(),
  };
}

/**
 * Returns the next non-blank row and how far through the text it is. Text without quotes is scanned line by line;
 * text with quotes goes through the quote-aware reader, which also handles line breaks inside a quoted cell.
 */
function rowReader(text: string): () => { cells: Cells; progress: number } | null {
  if (text.includes('"')) {
    const table = parseDelimited(text, ",");
    let i = 0;
    return () => {
      while (i < table.length) {
        const cells = table[i++]!;
        if (cells.some((c) => c.trim() !== "")) return { cells, progress: i / table.length };
      }
      return null;
    };
  }
  const length = text.length;
  let pos = 0;
  return () => {
    while (pos < length) {
      let end = text.indexOf("\n", pos);
      if (end === -1) end = length;
      let line = text.slice(pos, end);
      pos = end + 1;
      if (line.charCodeAt(line.length - 1) === 13) line = line.slice(0, -1); // CRLF
      if (line.trim() === "") continue;
      return { cells: line.split(","), progress: Math.min(1, pos / length) };
    }
    return null;
  };
}

/** Reads the whole text at once. */
export function parseCsvText(text: string, fileName: string): Dataset {
  const job = parseCsvJob(text, fileName);
  for (;;) {
    const step = job.next();
    if (step.done) return step.value;
  }
}

const breathe = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

/** Reads the text in slices so the page stays responsive, reporting progress from 0 to 1. */
export async function parseCsvTextAsync(
  text: string,
  fileName: string,
  onProgress?: (fraction: number) => void,
): Promise<Dataset> {
  const job = parseCsvJob(text, fileName);
  for (;;) {
    const step = job.next();
    if (step.done) {
      onProgress?.(1);
      return step.value;
    }
    onProgress?.(step.value);
    await breathe();
  }
}
