import { describe, expect, it } from "vitest";
import { applyDescriptions, composeText, dictionaryMode, dictionaryNeedsChoice, norm, proposeDictionary, toStandardCsv } from "@/lib/dictionaryDetect";
import { readTable } from "@/lib/tableParse";

const cohort = ["patient_id", "age_years", "bmi"];
const kinds = { patient_id: "categorical", age_years: "continuous", bmi: "continuous" } as const;
const propose = (text: string | null, options = {}) =>
  proposeDictionary(text === null ? null : readTable(text), cohort, { ...kinds }, options);

describe("suggesting columns by header name only", () => {
  it("accepts the standard variable,description layout as is", () => {
    const d = propose("variable,description\npatient_id,Unique patient\nage_years,Age in years\nbmi,Body mass index\n");
    expect(d.variableColumn).toBe("variable");
    expect(d.suggestedColumn).toBe("description");
    expect(d.includedColumns).toEqual(["description"]);
    expect(d.extraColumns).toBe(false);
    expect(d.entries.map((e) => [e.variable, e.description])).toEqual([
      ["patient_id", "Unique patient"], ["age_years", "Age in years"], ["bmi", "Body mass index"],
    ]);
  });
  it("recognises common header names and leaves the other columns out by default", () => {
    const d = propose("Field Name,Definition,Data Type,Unit\nPatient ID,The patient,string,\nAge Years,Age in years,integer,years\nBMI,Body mass index,float,kg/m2\n");
    expect(d.variableColumn).toBe("Field Name");
    expect(d.includedColumns).toEqual(["Definition"]);
    expect(d.extraColumns).toBe(true);
    expect(d.entries[1]).toMatchObject({ variable: "age_years", description: "Age in years" });
  });
  it("uses a label column only when no header says description", () => {
    expect(propose("variable,label\nage_years,Age at admission\n").suggestedColumn).toBe("label");
    expect(propose("variable,label,description\nage_years,Age,Age at admission\n").suggestedColumn).toBe("description");
  });
  it("never looks at cell contents to suggest a column", () => {
    const d = propose("Heading A,Heading B\nage_years,Age in whole years on the first ICU day\nbmi,Body mass index\n");
    expect(d.variableColumn).toBeNull();
    expect(d.suggestedColumn).toBeNull();
    expect(d.entries).toEqual([]);
  });
  it("suggests nothing to include when only the variable column is recognised", () => {
    const d = propose("variable,units,type\nage_years,years,integer\n");
    expect(d.variableColumn).toBe("variable");
    expect(d.includedColumns).toEqual([]);
    expect(d.entries[0]!.description).toBeUndefined();
  });
  it("treats a one-column file as usable columns, and only a missing file or no columns as nothing to choose from", () => {
    const d = propose("variable\nage_years\nbmi\n");
    expect(d.noColumns).toBe(false);
    expect(d.variableColumn).toBe("variable");
    expect(d.entries.map((e) => e.variable)).toEqual(["age_years", "bmi"]);
    expect(propose(null).noColumns).toBe(true);
  });
  it("asks the person to say what a one-column file holds when its header does not say", () => {
    const d = propose("Notes\nage_years: age in whole years\nbmi: body mass index\n");
    expect(d.variableColumn).toBeNull();
    expect(d.warnings.join(" ")).toMatch(/one column/);
    expect(d.entries).toEqual([]);
  });
  it("uses a one-column file as free text: lines that start with a variable name describe it", () => {
    const text = "Notes\nage_years: age in whole years\nBMI - body mass index\nBMI also differs by site\nunrelated line\n";
    const d = propose(text, { includeColumns: ["Notes"] });
    expect(d.variableColumn).toBeNull();
    expect(d.includedColumns).toEqual(["Notes"]);
    expect(d.entries.map((e) => [e.variable, e.description])).toEqual([
      ["age_years", "age_years: age in whole years"],
      ["bmi", "BMI - body mass index BMI also differs by site"],
    ]);
    expect(d.warnings.join(" ")).toMatch(/1 line\(s\) do not start with a variable name/);
  });
  it("prefers the longest variable name a line starts with", () => {
    const d = proposeDictionary(readTable("Notes\nage_years_at_admission: x\nage_years: y\n"), ["age", "age_years", "age_years_at_admission"], {}, { includeColumns: ["Notes"] });
    expect(d.entries.map((e) => e.variable).sort()).toEqual(["age_years", "age_years_at_admission"]);
  });
  it("reads semicolon files, quoted text with commas, and a title line", () => {
    const d = propose('My dictionary\n\nvariable;description\nage_years;"Age, in whole years"\nbmi;Body mass index\n');
    expect(d.entries[0]!.description).toBe("Age, in whole years");
  });
  it("reports variables not in the cohort, repeats, and cohort columns the dictionary lacks", () => {
    const d = propose("variable,description\nage_years,x\nage_years,y\nghost,z\n");
    expect(d.unmatchedVariables).toEqual(["ghost"]);
    expect(d.undocumented).toEqual(["patient_id", "bmi"]);
    expect(d.warnings.join(" ")).toMatch(/more than once/);
  });
  it("norm ignores case, spaces and punctuation", () => {
    expect(norm("Age (Years)")).toBe(norm("age_years"));
  });
});

describe("the columns the person includes are what the model gets", () => {
  const text = "Heading A,Meaning,Units,Type\nage_years,Age in whole years,years,integer\nbmi,Body mass index,kg/m2,\n";

  it("passes one included column as plain text", () => {
    const d = propose(text, { variableColumn: "Heading A", includeColumns: ["Meaning"] });
    expect(d.entries[0]!.description).toBe("Age in whole years");
    expect(d.includedColumns).toEqual(["Meaning"]);
  });
  it("names each value by its column when several are included, and leaves blank cells out", () => {
    const d = propose(text, { variableColumn: "Heading A", includeColumns: ["Meaning", "Units", "Type"] });
    expect(d.entries[0]!.description).toBe("Meaning: Age in whole years · Units: years · Type: integer");
    expect(d.entries[1]!.description).toBe("Meaning: Body mass index · Units: kg/m2");
    expect(d.extraColumns).toBe(false);
  });
  it("includes exactly the choice, so an empty choice means variable names only", () => {
    const d = propose(text, { variableColumn: "Heading A", includeColumns: [] });
    expect(d.entries[0]!.description).toBeUndefined();
    expect(d.warnings.join(" ")).toMatch(/variable names only/);
  });
  it("never includes the variable-name column itself or an unknown column", () => {
    const d = propose(text, { variableColumn: "Heading A", includeColumns: ["Heading A", "Nope", "Units"] });
    expect(d.includedColumns).toEqual(["Units"]);
  });
  it("composeText joins named values", () => {
    expect(composeText(["a", "b", "c"], ["x", "1", ""], [1, 2])).toBe("b: 1");
    expect(composeText(["a", "b"], ["x", "1"], [1])).toBe("1");
    expect(composeText(["a", "b"], ["x", ""], [1])).toBe("");
  });
});

describe("toStandardCsv", () => {
  it("writes variable,description with quoting", () => {
    const d = propose('variable,description\nage_years,"Age, in years"\nbmi,Body mass index\n');
    expect(toStandardCsv(d.entries)).toBe('variable,description\nage_years,"Age, in years"\nbmi,Body mass index\n');
  });
});

describe("applyDescriptions", () => {
  const base = propose("variable,units\nage_years,years\n").entries;

  it("writes descriptions for dictionary variables and adds the ones the dictionary lacked", () => {
    const out = applyDescriptions(base, { age_years: " Age in whole years ", bmi: "Body mass index" }, { ...kinds });
    expect(out.find((e) => e.variable === "age_years")!.description).toBe("Age in whole years");
    expect(out.find((e) => e.variable === "bmi")).toMatchObject({ description: "Body mass index", kind: "continuous" });
  });
  it("ignores blank text and names that are not cohort columns, and does not change the input", () => {
    const out = applyDescriptions(base, { age_years: "  ", ghost: "nope" }, { ...kinds });
    expect(out).toEqual(base);
    expect(base[0]!.description).toBeUndefined();
  });
  it("matches variable names case-insensitively", () => {
    expect(applyDescriptions(base, { AGE_YEARS: "x" }, { ...kinds, AGE_YEARS: "continuous" }).length).toBe(1);
  });
});

describe("choosing between columns and writing descriptions", () => {
  const recognised = propose("variable,description\nage_years,Age\n");
  const unrecognised = propose("A,B\nage_years,Age\n");
  const oneColumn = propose("variable\nage_years\n");
  const namesOnly = propose("variable,units\nage_years,years\n");
  const open = { skipped: false, includeChosen: false };

  it("uses the columns when the headers make it obvious, and otherwise leaves the choice to the person", () => {
    expect(dictionaryMode(recognised, null)).toBe("columns");
    expect(dictionaryMode(unrecognised, null)).toBeNull();
    expect(dictionaryMode(namesOnly, null)).toBeNull();
  });
  it("always respects the person's own choice", () => {
    expect(dictionaryMode(recognised, "write")).toBe("write");
    expect(dictionaryMode(unrecognised, "columns")).toBe("columns");
  });
  it("offers columns even for a one-column file, and forces writing only when there are no columns", () => {
    expect(dictionaryMode(oneColumn, "columns")).toBe("columns");
    expect(dictionaryMode(propose(null), null)).toBe("write");
    expect(dictionaryMode(propose(null), "columns")).toBe("write");
  });
  it("a one-column file used as free text needs no separate variable column", () => {
    const notes = propose("Notes\nage_years: age\n", { includeColumns: ["Notes"] });
    expect(dictionaryNeedsChoice(notes, "columns", { skipped: false, includeChosen: true })).toBe(false);
    expect(dictionaryNeedsChoice(propose("Notes\nage_years: age\n"), "columns", open)).toBe(true);
  });
  it("needs a choice until the person decides, but never when writing is optional", () => {
    expect(dictionaryNeedsChoice(unrecognised, null, open)).toBe(true);
    expect(dictionaryNeedsChoice(unrecognised, "write", open)).toBe(false);
    expect(dictionaryNeedsChoice(recognised, "columns", open)).toBe(false);
  });
  it("in columns mode needs the names column and at least one included column, unless chosen or skipped", () => {
    expect(dictionaryNeedsChoice(unrecognised, "columns", open)).toBe(true);
    expect(dictionaryNeedsChoice(namesOnly, "columns", open)).toBe(true);
    expect(dictionaryNeedsChoice(namesOnly, "columns", { ...open, includeChosen: true })).toBe(false);
    expect(dictionaryNeedsChoice(unrecognised, "columns", { ...open, skipped: true })).toBe(false);
    expect(dictionaryNeedsChoice(null, null, open)).toBe(false);
  });
});

describe("repeated variables", () => {
  it("warns once per variable, however often it repeats", () => {
    const d = propose("variable,description\nbmi,a\nbmi,b\nbmi,c\nage_years,x\nage_years,y\n");
    const dup = d.warnings.filter((w) => w.includes("listed"));
    expect(dup).toHaveLength(2);
    expect(new Set(dup).size).toBe(2);
    expect(dup.find((w) => w.includes("bmi"))).toContain("3 times");
  });
});
