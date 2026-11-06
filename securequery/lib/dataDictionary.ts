import type { CodebookEntry, ColumnKind } from "./types";

const DOMAINS = new Set(["DM", "VS", "LB", "CE", "SU", "EX"]);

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

function normHeader(h: string): string {
  return h.trim().toLowerCase().replace(/\s+/g, "_");
}

function parseKind(raw: string | undefined, fallback: ColumnKind): ColumnKind {
  const v = (raw ?? "").toLowerCase();
  if (v === "continuous" || v === "float" || v === "integer" || v === "numeric") {
    return "continuous";
  }
  if (v === "categorical" || v === "category" || v === "text") {
    return "categorical";
  }
  return fallback;
}

function parseDomain(raw: string): CodebookEntry["cdiscDomain"] {
  const d = raw.trim().toUpperCase();
  if (DOMAINS.has(d)) return d as CodebookEntry["cdiscDomain"];
  return "DM";
}

/**
 * Parse a data dictionary CSV. Required column: `variable`.
 * Optional: label, cdisc_domain, terminology, unit, reference_range,
 * collection_method, validation_rule, kind.
 */
export function parseDataDictionaryCsv(text: string): CodebookEntry[] {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) {
    throw new Error(
      "Data dictionary CSV must include a header row and at least one variable row.",
    );
  }

  const headers = parseCsvLine(lines[0]!).map(normHeader);
  const idx = (name: string) => headers.indexOf(name);

  const varIdx = idx("variable");
  if (varIdx === -1) {
    throw new Error('Data dictionary must include a "variable" column.');
  }

  const labelIdx = idx("label");
  const domainIdx = idx("cdisc_domain");
  const termIdx = idx("terminology");
  const unitIdx = idx("unit");
  const refIdx = idx("reference_range");
  const collectIdx = idx("collection_method");
  const ruleIdx = idx("validation_rule");
  const kindIdx = idx("kind") >= 0 ? idx("kind") : idx("type");
  const levelIdx = idx("level");
  const typeIdx = idx("type");
  const valuesIdx = idx("units_or_values");
  const descriptionIdx = idx("description");

  const entries: CodebookEntry[] = [];

  for (const line of lines.slice(1)) {
    const cells = parseCsvLine(line);
    const variable = cells[varIdx]?.trim();
    if (!variable) continue;

    entries.push({
      variable,
      label: labelIdx >= 0 ? (cells[labelIdx] ?? variable) : variable,
      cdiscDomain: parseDomain(
        domainIdx >= 0 ? (cells[domainIdx] ?? "DM") : "DM",
      ),
      terminology: termIdx >= 0 ? (cells[termIdx] ?? "—") : "—",
      unit: unitIdx >= 0 ? (cells[unitIdx] ?? "—") : "—",
      referenceRange: refIdx >= 0 ? (cells[refIdx] ?? "—") : "—",
      collectionMethod:
        collectIdx >= 0 ? (cells[collectIdx] ?? "—") : "—",
      validationRule: ruleIdx >= 0 ? (cells[ruleIdx] ?? "—") : "—",
      kind: parseKind(kindIdx >= 0 ? cells[kindIdx] : undefined, "categorical"),
      level: levelIdx >= 0 ? cells[levelIdx] : undefined,
      dataType: typeIdx >= 0 ? cells[typeIdx] : undefined,
      unitsOrValues: valuesIdx >= 0 ? cells[valuesIdx] : undefined,
      description: descriptionIdx >= 0 ? cells[descriptionIdx] : undefined,
    });
  }

  if (entries.length === 0) {
    throw new Error("Data dictionary contained no variable rows.");
  }

  return entries;
}

export const DATA_DICTIONARY_TEMPLATE_CSV = `variable,label,cdisc_domain,terminology,unit,reference_range,collection_method,validation_rule,kind
patient_id,Subject Identifier,DM,CDISC SDTM USUBJID,—,Unique per subject,eCRF,Required,categorical
age,Age at Screening,DM,LOINC 30525-0,years,18–90,Demographics eCRF,Integer 18–90,continuous
`;

export function validateDictionaryAgainstColumns(
  dictionary: CodebookEntry[],
  columnNames: string[],
): { missingInDictionary: string[]; extraInDictionary: string[] } {
  const dictVars = new Set(dictionary.map((d) => d.variable));
  const cols = new Set(columnNames);
  return {
    missingInDictionary: columnNames.filter((c) => !dictVars.has(c)),
    extraInDictionary: dictionary
      .map((d) => d.variable)
      .filter((v) => !cols.has(v)),
  };
}
