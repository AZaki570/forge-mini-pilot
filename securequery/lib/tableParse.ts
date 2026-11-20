/**
 * Tolerant reader for delimited text: any common separator, quoted fields (with separators and newlines inside),
 * a byte-order mark, title lines above the header, and blank or repeated header names.
 * Pure code, no network: nothing here leaves the browser.
 */

export interface ParsedTable {
  /** Cleaned, unique header names. */
  headers: string[];
  /** Data rows, padded or trimmed to the header width; blank rows removed. */
  rows: string[][];
  delimiter: string;
  /** Zero-based index (among the non-blank rows) of the row used as the header. */
  headerRow: number;
  warnings: string[];
}

const DELIMITERS = [",", ";", "\t", "|"] as const;

/** Splits text into rows of cells with a quote-aware state machine. */
export function parseDelimited(text: string, delimiter: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let inQuotes = false;
  const pushCell = () => {
    row.push(cell);
    cell = "";
  };
  const pushRow = () => {
    pushCell();
    rows.push(row);
    row = [];
  };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!;
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
    } else if (ch === '"' && cell.length === 0) {
      inQuotes = true;
    } else if (ch === delimiter) {
      pushCell();
    } else if (ch === "\n") {
      pushRow();
    } else if (ch === "\r") {
      if (text[i + 1] === "\n") i++;
      pushRow();
    } else {
      cell += ch;
    }
  }
  if (cell.length > 0 || row.length > 0) pushRow();
  return rows;
}

/** Picks the delimiter that gives the most consistent column count over the first lines. */
export function detectDelimiter(text: string): string {
  // Sample whole lines only, so a quoted field is not cut in half.
  const sample = text.slice(0, 64_000);
  const cut = sample.length < text.length ? sample.lastIndexOf("\n") : sample.length;
  const body = cut > 0 ? sample.slice(0, cut) : sample;
  let best = ",";
  let bestScore = -1;
  for (const d of DELIMITERS) {
    const rows = parseDelimited(body, d).filter((r) => r.some((c) => c.trim() !== "")).slice(0, 60);
    if (rows.length === 0) continue;
    const counts = new Map<number, number>();
    for (const r of rows) counts.set(r.length, (counts.get(r.length) ?? 0) + 1);
    const [width, hits] = [...counts.entries()].sort((a, b) => b[1] - a[1] || b[0] - a[0])[0]!;
    if (width < 2) continue;
    // Consistency first, then width; the comma wins an exact tie.
    const score = (hits / rows.length) * 1000 + Math.min(width, 100);
    if (score > bestScore + (d === "," ? -0.5 : 0)) {
      best = d;
      bestScore = score;
    }
  }
  return best;
}

function cleanHeaders(raw: string[]): { headers: string[]; warnings: string[] } {
  const warnings: string[] = [];
  const seen = new Map<string, number>();
  const headers = raw.map((h, i) => {
    let name = h.replace(/^﻿/, "").trim();
    if (!name) {
      name = `column_${i + 1}`;
      warnings.push(`Column ${i + 1} had no name and was called "${name}".`);
    }
    const key = name.toLowerCase();
    const count = (seen.get(key) ?? 0) + 1;
    seen.set(key, count);
    if (count > 1) {
      const renamed = `${name}_${count}`;
      warnings.push(`"${name}" appears more than once; the repeat was renamed "${renamed}".`);
      seen.set(renamed.toLowerCase(), 1);
      return renamed;
    }
    return name;
  });
  return { headers, warnings };
}

/** Reads text into headers and rows, finding the header row and the delimiter itself. */
export function readTable(text: string): ParsedTable {
  const clean = text.replace(/^﻿/, "");
  const delimiter = detectDelimiter(clean);
  const raw = parseDelimited(clean, delimiter).filter((r) => r.some((c) => c.trim() !== ""));
  if (raw.length < 2) {
    throw new Error("The file needs a header row and at least one data row.");
  }
  // The header is the first row as wide as the table's usual row; shorter rows above it are titles or notes.
  const widths = new Map<number, number>();
  for (const r of raw.slice(0, 200)) widths.set(r.length, (widths.get(r.length) ?? 0) + 1);
  // Most common width; on a tie, the one seen first (Map keeps insertion order, sort is stable).
  const usual = [...widths.entries()].sort((a, b) => b[1] - a[1])[0]![0];
  const headerRow = Math.max(0, raw.findIndex((r) => r.length === usual));
  const { headers, warnings } = cleanHeaders(raw[headerRow]!.slice(0, usual));
  if (headerRow > 0) warnings.unshift(`Skipped ${headerRow} line(s) above the header.`);
  const rows = raw.slice(headerRow + 1).map((r) => {
    const cells = r.slice(0, headers.length).map((c) => c.trim());
    while (cells.length < headers.length) cells.push("");
    return cells;
  });
  if (rows.length === 0) throw new Error("The file has a header but no data rows.");
  return { headers, rows, delimiter, headerRow, warnings };
}

/** Reads a File as text, handling UTF-8 (with or without BOM), UTF-16 and a Windows-1252 fallback. */
export async function readFileText(file: Blob): Promise<string> {
  return decodeBytes(new Uint8Array(await file.arrayBuffer()));
}

/** The start of a file as text, cut at a line break so a split multi-byte character can't garble it. */
export async function readFileHead(file: File, maxBytes: number): Promise<string> {
  if (file.size <= maxBytes) return readFileText(file);
  const bytes = new Uint8Array(await file.slice(0, maxBytes).arrayBuffer());
  let end = bytes.length;
  while (end > 0 && bytes[end - 1] !== 0x0a) end--; // a newline byte never occurs inside a UTF-8 character
  return decodeBytes(end > 0 ? bytes.subarray(0, end) : bytes);
}

function decodeBytes(bytes: Uint8Array): string {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder("utf-16le").decode(bytes);
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder("utf-16be").decode(bytes);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}
