"use client";

import { Check, ChevronDown, FileText, Upload, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
import type { PrepIssue } from "@/lib/types";
import { DictionaryNotes } from "@/components/DictionaryNotes";
import {
  DATA_DICTIONARY_TEMPLATE_CSV,
} from "@/lib/dataDictionary";
import { downloadTextFile, parseCsvText } from "@/lib/csv";
import {
  dictionaryMode,
  dictionaryNeedsChoice,
  proposeDictionary,
  toStandardCsv,
  type DictionaryMode,
  type DictionaryProposal,
} from "@/lib/dictionaryDetect";
import { readFileHead, readFileText, readTable, type ParsedTable } from "@/lib/tableParse";

interface DictHint {
  proposal: DictionaryProposal | null;
  problem: string | null;
  /** The dictionary exactly as read, for the reference panel. */
  table: ParsedTable | null;
  cohortColumns: string[];
}

export function ImportDatasetModal() {
  const { importModalOpen, closeImportModal, importDatasetPair } = useDataset();
  const [cohortFile, setCohortFile] = useState<File | null>(null);
  const [dictFile, setDictFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [readProgress, setReadProgress] = useState<number | null>(null);
  const [pendingImport, setPendingImport] = useState<{
    cohortText: string;
    cohortFileName: string;
    dictionaryText: string;
    dictionaryFileName: string;
    dictionaryVariableColumn?: string;
    dictionaryIncludeColumns?: string[];
    dictionaryDescriptions?: Record<string, string>;
    datasetId: string;
    issues: PrepIssue[];
  } | null>(null);
  // What was found in the dictionary, shown before mounting so a wrong guess can be corrected.
  const [dictHint, setDictHint] = useState<DictHint | null>(null);
  // Descriptions the user wrote themselves, with the original dictionary open beside them for reference.
  const [editing, setEditing] = useState(false);
  const [skipDictionary, setSkipDictionary] = useState(false);
  // How the dictionary is supplied: from columns of the file, or described by the person. null = not chosen yet.
  const [dictMode, setDictMode] = useState<DictionaryMode | null>(null);
  const [written, setWritten] = useState<Record<string, string>>({});
  const [dictColumn, setDictColumn] = useState("");
  // Dictionary columns the person ticked for the model. null = use the one suggested from header names.
  const [dictInclude, setDictInclude] = useState<string[] | null>(null);
  const [acceptedIssueIds, setAcceptedIssueIds] = useState<string[]>([]);
  // What the dictionary leaves unsaid: shown beside the data checks, or after a clean mount when there is something to say.
  const [dictionaryNotes, setDictionaryNotes] = useState<string[]>([]);
  const [mountedNotes, setMountedNotes] = useState<string[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!importModalOpen || !cohortFile || !dictFile) {
      Promise.resolve().then(() => !cancelled && setDictHint(null));
      return () => {
        cancelled = true;
      };
    }
    void (async () => {
      try {
        // The first rows are enough to know the cohort's column names and kinds: read a slice, not a huge file.
        const [headText, dictionaryText] = await Promise.all([readFileHead(cohortFile, HEAD_BYTES), readFileText(dictFile)]);
        const lines = headText.split(/\r?\n/);
        const cohort = parseCsvText(lines.slice(0, 500).join("\n"), cohortFile.name);
        const table = readTable(dictionaryText);
        const proposal = proposeDictionary(
          table,
          cohort.columns.map((c) => c.name),
          Object.fromEntries(cohort.columns.map((c) => [c.name, c.kind])),
          {
            variableColumn: dictColumn || undefined,
            includeColumns: dictInclude ?? undefined,
          },
        );
        if (!cancelled) {
          setDictHint({ proposal, problem: null, table, cohortColumns: cohort.columns.map((c) => c.name) });
        }
      } catch (e) {
        if (!cancelled) setDictHint({ proposal: null, problem: e instanceof Error ? e.message : "The dictionary could not be read.", table: null, cohortColumns: [] });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [importModalOpen, cohortFile, dictFile, dictColumn, dictInclude]);

  useEffect(() => {
    if (!importModalOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeImportModal();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [importModalOpen, closeImportModal]);

  if (!importModalOpen) return null;

  const reset = () => {
    setCohortFile(null);
    setDictFile(null);
    setError(null);
    setNotice(null);
    setPendingImport(null);
    setAcceptedIssueIds([]);
    setDictHint(null);
    setDictColumn("");
    setDictInclude(null);
    setEditing(false);
    setWritten({});
    setSkipDictionary(false);
    setDictMode(null);
    setDictionaryNotes([]);
    setMountedNotes(null);
  };

  const onClose = () => {
    reset();
    closeImportModal();
  };

  const readFile = (file: File) =>
    new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ""));
      reader.onerror = () => reject(new Error("Could not read file."));
      reader.readAsText(file);
    });

  const onMount = async () => {
    setError(null);
    setNotice(null);
    if (!pendingImport && (!cohortFile || !dictFile)) {
      setError("Select both a cohort CSV and a data dictionary CSV.");
      return;
    }
    setBusy(true);
    setReadProgress(null);
    try {
      const source = pendingImport ?? {
        cohortText: await readFile(cohortFile!),
        cohortFileName: cohortFile!.name,
        dictionaryText: await readFileText(dictFile!),
        dictionaryVariableColumn: dictColumn || undefined,
        // In write mode only the person's own descriptions are used; in columns mode only the chosen columns.
        dictionaryIncludeColumns: mode === "write" ? [] : dictInclude ?? undefined,
        dictionaryDescriptions: mode === "write" ? written : {},
        dictionaryFileName: dictFile!.name,
      };
      const result = await importDatasetPair({
        cohortText: source.cohortText,
        cohortFileName: source.cohortFileName,
        dictionaryText: source.dictionaryText,
        dictionaryFileName: source.dictionaryFileName,
        datasetId: "datasetId" in source ? source.datasetId : undefined,
        confirmIssues: Boolean(pendingImport),
        acceptedIssueIds: pendingImport ? acceptedIssueIds : [],
        dictionaryVariableColumn: source.dictionaryVariableColumn,
        dictionaryIncludeColumns: source.dictionaryIncludeColumns,
        dictionaryDescriptions: source.dictionaryDescriptions,
        onProgress: (f) => setReadProgress(f),
      });
      if (result.confirmationRequired) {
        setPendingImport({
          ...source,
          datasetId: result.datasetId,
          issues: result.issues,
        });
        setAcceptedIssueIds([]);
        setDictionaryNotes(result.dictionaryNotes);
        setNotice("Review the suggested fixes below. Unselected items will remain unchanged.");
        return;
      }
      if (result.dictionaryNotes.length > 0) {
        // Mounted. The dictionary leaves things unsaid: say so before closing, so it can be completed.
        setMountedNotes(result.dictionaryNotes);
        return;
      }
      reset();
      closeImportModal();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed.");
    } finally {
      setBusy(false);
      setReadProgress(null);
    }
  };

  const step = pendingImport ? 3 : !cohortFile ? 1 : !dictFile ? 2 : 3;
  const writtenCount = Object.values(written).filter((t) => t.trim()).length;
  const proposal = dictHint?.proposal ?? null;
  // An unreadable file leaves only writing the descriptions.
  const mode: DictionaryMode | null = dictHint?.problem ? "write" : dictionaryMode(proposal, dictMode);
  // The person still has to decide how the dictionary is supplied (or finish choosing its columns).
  const needsChoice = dictionaryNeedsChoice(proposal, mode, { skipped: skipDictionary, includeChosen: dictInclude !== null });
  const canMount = Boolean(pendingImport) || (Boolean(cohortFile && dictFile) && !needsChoice);
  const footerHint = editing
    ? "Write descriptions, then press Done"
    : needsChoice
      ? "Choose how to supply the dictionary above to continue"
    : mountedNotes
      ? "Mounted"
    : pendingImport
      ? `${acceptedIssueIds.length} of ${pendingImport.issues.length} fixes selected`
    : !cohortFile
      ? "Start with the cohort CSV"
      : !dictFile
        ? "Add the dictionary to continue"
        : "Ready to mount";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(28,20,44,0.45)] p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-title"
        className={`w-full ${editing ? "max-w-[1000px]" : "max-w-[580px]"} flex max-h-[calc(100dvh-2rem)] flex-col overflow-hidden rounded-lg bg-white shadow-[0_24px_60px_rgba(28,20,44,0.35)]`}
      >
        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-[#eeebf3] px-6 pb-4 pt-5">
          <div>
            <h2 id="import-title" className="text-[20px] font-bold text-[#1c1a22]">
              {mountedNotes ? "Dataset Mounted" : pendingImport ? "Review Data Checks" : "Mount Cohort + Data Dictionary"}
            </h2>
            <p className="mt-1 text-[14px] text-[#55525e]">
              {mountedNotes
                ? "The dataset is ready. The data dictionary leaves a few things unsaid."
                : pendingImport
                ? "Choose which suggested fixes to apply before analysis."
                : "Both files are required. Then click Mount dataset."}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#f7f6fa] text-[#55525e] hover:bg-[#eeebf3]"
          >
            <X className="h-[18px] w-[18px]" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto overscroll-contain px-6 py-5">
          <StepTracker step={mountedNotes ? 4 : step} working={busy} />

          {mountedNotes ? (
            <DictionaryNotes notes={mountedNotes} />
          ) : pendingImport ? (
            <>
              {notice && (
                <p
                  className="rounded-lg border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[13px] leading-relaxed text-[#78350f]"
                  role="status"
                >
                  {notice}
                </p>
              )}
              <DictionaryNotes notes={dictionaryNotes} />
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold text-[#1c1a22]">
                  {pendingImport.issues.length} suggested{" "}
                  {pendingImport.issues.length === 1 ? "fix" : "fixes"}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    setAcceptedIssueIds(
                      acceptedIssueIds.length === pendingImport.issues.length
                        ? []
                        : pendingImport.issues.map((issue) => issue.id),
                    )
                  }
                  className="text-[13px] font-semibold text-[#4e2a84] hover:underline"
                >
                  {acceptedIssueIds.length === pendingImport.issues.length
                    ? "Clear all"
                    : "Select all"}
                </button>
              </div>
              <div className="max-h-72 space-y-2 overflow-y-auto overscroll-contain pr-1">
                {pendingImport.issues.map((issue) => {
                  const checked = acceptedIssueIds.includes(issue.id);
                  return (
                    <label
                      key={issue.id}
                      className={`flex cursor-pointer gap-3 rounded-lg p-3.5 text-[14px] leading-snug text-[#1c1a22] ${
                        checked
                          ? "border-2 border-[#4e2a84] bg-[#f7f6fa]"
                          : "border border-[#e6e4eb] bg-white hover:border-[#c9b8e6]"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(event) =>
                          setAcceptedIssueIds((current) =>
                            event.target.checked
                              ? [...current, issue.id]
                              : current.filter((id) => id !== issue.id),
                          )
                        }
                        className="mt-0.5 h-[18px] w-[18px] shrink-0 accent-[#4e2a84]"
                      />
                      <span className="flex flex-col gap-1.5">
                        <span>{issue.question}</span>
                        <span
                          className={`self-start rounded-full px-2 py-0.5 text-[12px] font-semibold ${
                            checked ? "bg-[#f1ecf8] text-[#4e2a84]" : "bg-[#eeebf3] text-[#55525e]"
                          }`}
                        >
                          {issue.action === "rename" ? "Combine values" : "Set to missing"}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </>
          ) : editing && dictHint ? (
            <DescriptionEditor
              hint={dictHint}
              written={written}
              onChange={setWritten}
              onDone={() => setEditing(false)}
              variableColumn={dictHint.proposal?.variableColumn ?? null}
            />
          ) : (
            <>
              <FilePick
                label="Cohort CSV"
                hint="Patient-level or record-level rows"
                file={cohortFile}
                onFile={setCohortFile}
                accept=".csv"
              />
              <FilePick
                label="Data dictionary"
                hint="Choose which columns the model gets: the variable names plus any columns that describe them."
                file={dictFile}
                onFile={(f) => {
                  setDictFile(f);
                  setDictColumn("");
                  setDictInclude(null);
                  setSkipDictionary(false);
                  setDictMode(null);
                  setWritten({});
                }}
                accept=".csv,.tsv,.txt,.tab,text/csv,text/plain"
                extra={
                  <button
                    type="button"
                    onClick={(event) => {
                      event.preventDefault();
                      downloadTextFile(
                        "securequery_data_dictionary_template.csv",
                        DATA_DICTIONARY_TEMPLATE_CSV,
                      );
                    }}
                    className="text-[13px] text-[#4e2a84] underline underline-offset-2"
                  >
                    Need a dictionary? Download the template
                  </button>
                }
              />

              {dictHint && (
                <DictionaryPanel
                  hint={dictHint}
                  mode={mode}
                  onMode={setDictMode}
                  onVariable={(h) => {
                    setDictColumn(h);
                    // The variable-name column cannot also be an included column.
                    setDictInclude((current) => (current ? current.filter((c) => c !== h) : current));
                  }}
                  onInclude={(next) => setDictInclude(next)}
                  writtenCount={writtenCount}
                  onWrite={() => setEditing(true)}
                  needsChoice={needsChoice}
                  skipped={skipDictionary}
                  onSkip={setSkipDictionary}
                />
              )}

              <details className="group rounded-lg bg-[#f7f6fa] px-3.5 py-3">
                <summary className="flex cursor-pointer list-none items-center gap-2 text-[14px] font-medium text-[#1c1a22]">
                  Where is my data stored?
                  <ChevronDown className="ml-auto h-4 w-4 transition-transform group-open:rotate-180" />
                </summary>
                <p className="mt-2 text-[13px] leading-relaxed text-[#3d3a45]">
                  The CSVs are sent to the configured FastAPI service and held in its
                  memory while it runs. The browser keeps the mounted dataset in this
                  tab&apos;s session storage so it can reconnect after a refresh. The agent
                  receives the question, schema, and relevant dictionary entries,
                  not raw rows. Use the approved Azure model configuration
                  for real patient data.
                </p>
              </details>

              {notice && (
                <p className="text-[14px] text-amber-800" role="status">
                  {notice}
                </p>
              )}
            </>
          )}

          {error && (
            <p className="text-[14px] text-red-700" role="alert">
              {error}
            </p>
          )}
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-[#eeebf3] bg-[#f7f6fa] px-6 py-4">
          <span className="text-[13px] text-[#6b6875]">{footerHint}</span>
          <div className="flex gap-2.5">
            {mountedNotes ? (
              <button
                type="button"
                onClick={onClose}
                className="h-[42px] rounded-lg bg-[#4e2a84] px-[18px] text-[14px] font-semibold text-white hover:bg-[#3b1f66]"
              >
                Done
              </button>
            ) : (
              <>
            <button
              type="button"
              onClick={onClose}
              className="h-[42px] rounded-lg border border-[#d4d0dd] bg-white px-4 text-[14px] text-[#3d3a45] hover:bg-[#f7f6fa]"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={busy || !canMount}
              onClick={onMount}
              className="flex h-[42px] items-center gap-2 rounded-lg bg-[#4e2a84] px-[18px] text-[14px] font-semibold text-white hover:bg-[#3b1f66] disabled:cursor-not-allowed disabled:opacity-45"
            >
              {pendingImport ? <Check className="h-4 w-4" /> : <Upload className="h-4 w-4" />}
              {busy ? (readProgress !== null && readProgress < 1 ? `Reading file\u2026 ${Math.round(readProgress * 100)}%` : "Mounting\u2026") : pendingImport ? "Confirm and Mount" : "Mount Dataset"}
            </button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/** Enough of a cohort file to read its column names and kinds. */
const HEAD_BYTES = 256 * 1024;

const STEPS = ["Cohort", "Dictionary", "Mount"] as const;

function StepTracker({ step, working }: { step: number; working: boolean }) {
  return (
    <ol aria-label="Import progress" className="flex items-center gap-2.5">
      {STEPS.map((label, stepIndex) => {
        const number = stepIndex + 1;
        const done = number < step;
        const current = number === step;
        return (
          <li key={label} className="contents">
            {stepIndex > 0 && (
              <span
                aria-hidden
                className={`h-0.5 flex-1 ${done || current ? "bg-[#15803d]" : "bg-[#e6e4eb]"}`}
              />
            )}
            <span
              aria-current={current ? "step" : undefined}
              className={`flex items-center gap-2 text-[13px] ${
                done
                  ? "font-semibold text-[#15803d]"
                  : current
                    ? "font-bold text-[#4e2a84]"
                    : "text-[#6b6875]"
              }`}
            >
              <span
                className={`flex h-6 w-6 items-center justify-center rounded-full text-[12px] ${
                  done
                    ? "bg-[#15803d] text-white"
                    : current
                      ? `bg-[#4e2a84] text-white ${working ? "animate-pulse" : ""}`
                      : "bg-[#eeebf3] text-[#6b6875]"
                }`}
              >
                {done ? <Check className="h-3 w-3" strokeWidth={3} /> : number}
              </span>
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function FilePick({
  label,
  hint,
  file,
  onFile,
  accept,
  extra,
}: {
  label: string;
  hint: string;
  file: File | null;
  onFile: (f: File | null) => void;
  accept: string;
  extra?: React.ReactNode;
}) {
  const [dragOver, setDragOver] = useState(false);

  if (file) {
    return (
      <label className="flex cursor-pointer items-center gap-3.5 rounded-lg border border-[#bbf7d0] bg-[#f0fdf4] p-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#15803d] text-white">
          <Check className="h-5 w-5" strokeWidth={2.5} />
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="text-[13px] font-semibold text-[#15803d]">{label}</span>
          <span className="truncate text-[15px] font-semibold text-[#1c1a22]">{file.name}</span>
          <span className="text-[12px] text-[#55525e]">{hint}</span>
        </span>
        <span className="flex h-[34px] items-center rounded-lg border border-[#bbf7d0] bg-white px-3 text-[13px] font-semibold text-[#15803d]">
          Change
        </span>
        <input
          type="file"
          accept={accept}
          className="hidden"
          onChange={(e) => onFile(e.target.files?.[0] ?? null)}
        />
      </label>
    );
  }

  return (
    <div>
    <label
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        const dropped = e.dataTransfer.files?.[0];
        if (dropped) onFile(dropped);
      }}
      className={`flex cursor-pointer flex-col items-center gap-2 rounded-lg border-2 border-dashed px-4 py-5 text-center ${
        dragOver ? "border-[#4e2a84] bg-[#f1ecf8]" : "border-[#c9b8e6] bg-[#f7f6fa] hover:border-[#4e2a84]"
      }`}
    >
      <span className="flex h-11 w-11 items-center justify-center rounded-lg bg-[#f1ecf8] text-[#4e2a84]">
        <FileText className="h-[22px] w-[22px]" />
      </span>
      <span className="text-[14px] font-semibold text-[#4e2a84]">{label}</span>
      <span className="text-[15px] font-semibold text-[#1c1a22]">
        Drop the file here or <span className="text-[#4e2a84] underline">browse</span>
      </span>
      <span className="text-[13px] text-[#55525e]">{hint}</span>
      <input
        type="file"
        accept={accept}
        className="hidden"
        onChange={(e) => onFile(e.target.files?.[0] ?? null)}
      />
    </label>
    {extra && <div className="mt-1.5 text-center">{extra}</div>}
    </div>
  );
}

const MAX_PREVIEW_ROWS = 4;

/**
 * The "use columns from my file" half: click Names under the variable-name column and tick Include under every other
 * column the model should get. The model sees exactly those columns.
 */
function ColumnsPicker({
  proposal,
  table,
  onVariable,
  onInclude,
  needsChoice,
  skipped,
  onSkip,
}: {
  proposal: DictionaryProposal;
  table: ParsedTable;
  onVariable: (value: string) => void;
  onInclude: (columns: string[]) => void;
  needsChoice: boolean;
  skipped: boolean;
  onSkip: (value: boolean) => void;
}) {
  const included = proposal.includedColumns;
  const others = table.headers.filter((h) => h !== proposal.variableColumn);
  const oneColumn = table.headers.length === 1;
  // A single column used as free text needs no separate variable-name column.
  const missingVariable = !proposal.variableColumn && !(oneColumn && proposal.includedColumns.length > 0);
  const missingIncluded = included.length === 0;
  const rows = table.rows.slice(0, MAX_PREVIEW_ROWS);
  const ring = needsChoice ? "border-[#e0b04a] bg-[#fffaf0]" : "border-[#e6e4eb] bg-[#f7f6fa]";
  const toggle = (h: string) => onInclude(included.includes(h) ? included.filter((c) => c !== h) : [...included, h]);
  const sample = proposal.entries.slice(0, 3);

  return (
    <section aria-label="Choose the dictionary columns" className={`space-y-2.5 rounded-lg border px-3.5 py-3 text-[13px] text-[#3d3a45] ${ring}`}>
      {needsChoice ? (
        <div role="alert" className="space-y-0.5">
          <p className="font-semibold text-[#6b4a0a]">Action needed: choose what the model gets from your dictionary</p>
          {oneColumn && missingVariable && missingIncluded && (
            <p className="text-[#6b4a0a]">
              This file has one column. Click <span className="font-semibold">Names</span> if it lists the variable names, or
              tick <span className="font-semibold">Include</span> if it holds descriptions (each line that starts with a variable
              name is attached to that variable).
            </p>
          )}
          {!oneColumn && missingVariable && (
            <p className="text-[#6b4a0a]">
              1. Click <span className="font-semibold">Names</span> under the column that lists the variable names.
            </p>
          )}
          {!oneColumn && missingIncluded && (
            <p className="text-[#6b4a0a]">
              {missingVariable ? "2" : "1"}. Tick <span className="font-semibold">Include</span> under each column the model should
              use as the data dictionary (descriptions, units, allowed values...).
            </p>
          )}
        </div>
      ) : (
        <p className="font-semibold text-[#1c1a22]">
          {oneColumn && !proposal.variableColumn
            ? "The model will get each line that starts with a variable name"
            : `The model will get the variable names plus ${included.length === 0 ? "no other columns" : `${included.length} column${included.length === 1 ? "" : "s"}`}`}
        </p>
      )}

      <div className="overflow-x-auto rounded-md border border-[#e6e4eb] bg-white">
        <table className="w-full text-left text-[12px]">
          <thead>
            <tr>
              {table.headers.map((h) => {
                const isName = h === proposal.variableColumn;
                const isIncluded = included.includes(h);
                return (
                  <th key={h} scope="col" className={`min-w-[8.5rem] border-b border-[#e6e4eb] px-2.5 py-2 align-top ${isName || isIncluded ? "bg-[#f4f0fa]" : "bg-[#faf9fc]"}`}>
                    <span className="block truncate font-semibold text-[#1c1a22]">{h}</span>
                    <span className="mt-1 flex items-center gap-2">
                      <button
                        type="button"
                        aria-pressed={isName}
                        aria-label={`Use column ${h} for the variable names`}
                        onClick={() => onVariable(h)}
                        className={`rounded px-1.5 py-0.5 text-[11px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] ${
                          isName ? "bg-[#4e2a84] text-white" : "border border-[#d4d0dd] bg-white text-[#3d3a45] hover:border-[#4e2a84]"
                        }`}
                      >
                        {isName ? "✓ Names" : "Names"}
                      </button>
                      {!isName && (
                        <label className="flex cursor-pointer items-center gap-1 text-[11px] font-semibold text-[#3d3a45]">
                          <input
                            type="checkbox"
                            checked={isIncluded}
                            onChange={() => toggle(h)}
                            aria-label={`Include column ${h}`}
                            className="h-3.5 w-3.5 accent-[#4e2a84]"
                          />
                          Include
                        </label>
                      )}
                    </span>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-[#f1eef6]">
                {r.map((c, j) => {
                  const h = table.headers[j]!;
                  const used = h === proposal.variableColumn || included.includes(h);
                  return (
                    <td key={j} className={`max-w-[12rem] truncate px-2.5 py-1.5 ${used ? "text-[#1c1a22]" : "text-[#9a97a3]"}`}>
                      {c || "—"}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[12px] text-[#6b6875]">
        <span>{table.rows.length > MAX_PREVIEW_ROWS ? `Showing ${MAX_PREVIEW_ROWS} of ${table.rows.length} rows. ` : ""}Greyed columns are not given to the model.</span>
        <span className="flex gap-3">
          <button type="button" onClick={() => onInclude(others)} className="text-[#4e2a84] underline underline-offset-2">
            Include all columns
          </button>
          <button type="button" onClick={() => onInclude([])} className="text-[#4e2a84] underline underline-offset-2">
            Include none
          </button>
        </span>
      </div>

      {sample.length > 0 && (
        <div className="rounded-md bg-white px-3 py-2">
          <p className="text-[12px] font-semibold text-[#1c1a22]">What the model will see</p>
          <ul className="mt-0.5 space-y-0.5 text-[12px]" aria-label="What the model will see">
            {sample.map((e) => (
              <li key={e.variable} className="truncate">
                <span className="font-mono text-[#1c1a22]">{e.variable}</span>
                <span className="text-[#6b6875]"> — {e.description ?? "no description"}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {proposal.variableColumn && missingIncluded && needsChoice && (
          <button type="button" onClick={() => onInclude([])} className="text-[12px] text-[#6b6875] underline underline-offset-2">
            Use variable names only
          </button>
        )}
        {proposal.variableColumn && included.length > 0 && (
          <button
            type="button"
            onClick={() => downloadTextFile("data_dictionary_variable_description.csv", toStandardCsv(proposal.entries))}
            className="text-[12px] text-[#4e2a84] underline underline-offset-2"
          >
            Download what the model gets
          </button>
        )}
        {needsChoice && (
          <button type="button" onClick={() => onSkip(true)} className="text-[12px] text-[#6b6875] underline underline-offset-2">
            Continue without the dictionary
          </button>
        )}
        {skipped && (
          <button type="button" onClick={() => onSkip(false)} className="text-[12px] text-[#4e2a84] underline underline-offset-2">
            Use the dictionary after all
          </button>
        )}
      </div>

      {proposal.warnings.length > 0 && !needsChoice && (
        <ul className="list-disc space-y-0.5 pl-4 text-[12px] text-[#6b4a0a]">
          {proposal.warnings.slice(0, 3).map((w, i) => (
            <li key={`${i}-${w}`}>{w}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The first thing asked about a new dictionary: use columns from the file, or write the descriptions yourself. */
function DictionaryPanel({
  hint,
  mode,
  onMode,
  onVariable,
  onInclude,
  writtenCount,
  onWrite,
  needsChoice,
  skipped,
  onSkip,
}: {
  hint: DictHint;
  mode: DictionaryMode | null;
  onMode: (value: DictionaryMode) => void;
  onVariable: (value: string) => void;
  onInclude: (columns: string[]) => void;
  writtenCount: number;
  onWrite: () => void;
  needsChoice: boolean;
  skipped: boolean;
  onSkip: (value: boolean) => void;
}) {
  const { proposal, problem, table } = hint;
  const unreadable = Boolean(problem) || !proposal || !table;
  const noColumns = Boolean(proposal?.noColumns);
  const columnsAvailable = !unreadable && !noColumns;
  const options: { id: DictionaryMode; title: string; text: string; disabled: boolean }[] = [
    {
      id: "columns",
      title: "Use columns from my file",
      text: columnsAvailable
        ? "You pick which columns the model gets as the data dictionary."
        : noColumns
          ? "Not available: the file has no columns."
          : "Not available: the file could not be read.",
      disabled: !columnsAvailable,
    },
    {
      id: "write",
      title: "Write the descriptions myself",
      text: "Optional. Describe each variable in your own words, with your file open beside you.",
      disabled: false,
    },
  ];
  return (
    <section aria-label="Data dictionary options" className="space-y-2.5">
      {problem && (
        <p className="rounded-lg border border-[#f0d9a8] bg-[#fdf3e1] px-3.5 py-2.5 text-[13px] text-[#6b4a0a]" role="status">
          {problem}
        </p>
      )}
      <div role="radiogroup" aria-label="How should the model get the data dictionary?" className="grid gap-2 sm:grid-cols-2">
        {options.map((o) => {
          const selected = mode === o.id;
          return (
            <button
              key={o.id}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={o.disabled}
              onClick={() => onMode(o.id)}
              className={`rounded-lg border px-3 py-2.5 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] disabled:cursor-not-allowed disabled:opacity-55 ${
                selected ? "border-2 border-[#4e2a84] bg-[#f4f0fa]" : "border-[#e6e4eb] bg-white hover:border-[#c9b8e6]"
              }`}
            >
              <span className="flex items-center gap-2 text-[13px] font-semibold text-[#1c1a22]">
                <span aria-hidden className={`flex h-4 w-4 items-center justify-center rounded-full border ${selected ? "border-[#4e2a84]" : "border-[#b9b5c4]"}`}>
                  {selected && <span className="h-2 w-2 rounded-full bg-[#4e2a84]" />}
                </span>
                {o.title}
              </span>
              <span className="mt-0.5 block text-[12px] text-[#55525e]">{o.text}</span>
            </button>
          );
        })}
      </div>

      {mode === null && (
        <p role="alert" className="rounded-lg border border-[#e0b04a] bg-[#fffaf0] px-3.5 py-2.5 text-[13px] font-semibold text-[#6b4a0a]">
          Action needed: choose one of the two options above.
        </p>
      )}

      {mode === "columns" && columnsAvailable && proposal && table && (
        <ColumnsPicker
          proposal={proposal}
          table={table}
          onVariable={onVariable}
          onInclude={onInclude}
          needsChoice={needsChoice}
          skipped={skipped}
          onSkip={onSkip}
        />
      )}

      {mode === "write" && (
        <div className="space-y-1.5 rounded-lg bg-[#f7f6fa] px-3.5 py-3 text-[13px] text-[#3d3a45]">
          <p>
            {writtenCount > 0
              ? `${writtenCount} description${writtenCount === 1 ? "" : "s"} written. The model gets these and nothing else from your file.`
              : "You can write descriptions now, or mount with variable names only. Nothing is required."}
          </p>
          <button type="button" onClick={onWrite} className="h-8 rounded-lg bg-[#4e2a84] px-3 text-[13px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]">
            {writtenCount > 0 ? "Edit descriptions" : "Write descriptions"}
          </button>
        </div>
      )}
    </section>
  );
}

const norm = (v: string) => v.toLowerCase().replace(/[^a-z0-9]/g, "");

/**
 * Write a description for each cohort column. The dictionary stays open beside it: the row for the variable you are
 * typing in is highlighted, each field shows what the dictionary says about that variable, and a column can be copied
 * into all the blank fields at once.
 */
function DescriptionEditor({
  hint,
  written,
  onChange,
  onDone,
  variableColumn,
}: {
  hint: DictHint;
  written: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  onDone: () => void;
  variableColumn: string | null;
}) {
  const [filter, setFilter] = useState("");
  const [onlyBlank, setOnlyBlank] = useState(false);
  const [focused, setFocused] = useState<string | null>(null);
  const [fillFrom, setFillFrom] = useState("");
  const refPanel = useRef<HTMLDivElement>(null);
  const table = hint.table;
  const variables = hint.cohortColumns;
  const done = variables.filter((v) => (written[v] ?? "").trim()).length;
  const q = filter.trim().toLowerCase();

  // The dictionary row for each variable (matched by comparing cell text only to find the row to show; no column is chosen from it).
  const rowFor = (variable: string) => table?.rows.find((r) => r.some((c) => norm(c) === norm(variable))) ?? null;
  const facts = (variable: string): string => {
    const row = rowFor(variable);
    if (!row || !table) return "";
    return table.headers
      .map((h, i) => ({ h, v: (row[i] ?? "").trim() }))
      .filter(({ h, v }) => v && norm(v) !== norm(variable) && h !== variableColumn)
      .slice(0, 3)
      .map(({ h, v }) => `${h}: ${v}`)
      .join(" · ");
  };
  const shown = variables.filter((v) => (!q || v.toLowerCase().includes(q)) && (!onlyBlank || !(written[v] ?? "").trim()));
  const fillable = table ? table.headers.filter((h) => h !== variableColumn) : [];

  const fillBlanks = () => {
    if (!table || !fillFrom) return;
    const index = table.headers.indexOf(fillFrom);
    const next = { ...written };
    for (const v of variables) {
      if ((next[v] ?? "").trim()) continue;
      const row = rowFor(v);
      const text = row ? (row[index] ?? "").trim() : "";
      if (text) next[v] = text;
    }
    onChange(next);
  };

  // Keep the highlighted dictionary row in view while moving through the fields.
  useEffect(() => {
    if (!focused) return;
    refPanel.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
  }, [focused]);

  const moveToNext = (from: number) => {
    const inputs = document.querySelectorAll<HTMLInputElement>("[data-description-input]");
    inputs[from + 1]?.focus();
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="text-[15px] font-semibold text-[#1c1a22]">Describe each variable</h3>
          <p className="text-[12px] text-[#6b6875]">
            Type a short description for each one. Press Enter to go to the next. Your dictionary is on the right to help.
          </p>
        </div>
        <button
          type="button"
          onClick={onDone}
          className="h-9 rounded-lg bg-[#4e2a84] px-4 text-[13px] font-semibold text-white hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
        >
          Done
        </button>
      </div>

      <div>
        <div className="mb-1 flex items-center justify-between text-[12px] text-[#55525e]">
          <span>
            <span className="font-semibold text-[#1c1a22]">{done}</span> of {variables.length} described
          </span>
          {done > 0 && (
            <button type="button" onClick={() => onChange({})} className="text-[#6b6875] underline underline-offset-2">
              Clear all
            </button>
          )}
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-[#eeebf3]" role="progressbar" aria-valuemin={0} aria-valuemax={variables.length} aria-valuenow={done} aria-label="Descriptions written">
          <div className="h-full rounded-full bg-[#4e2a84] motion-safe:transition-[width]" style={{ width: `${variables.length ? (done / variables.length) * 100 : 0}%` }} />
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <section aria-label="Write descriptions" className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Find a variable"
              aria-label="Find a variable"
              className="h-8 min-w-0 flex-1 rounded-md border border-[#d4d0dd] bg-white px-2 text-[12px] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]"
            />
            <label className="flex items-center gap-1.5 text-[12px] text-[#3d3a45]">
              <input type="checkbox" checked={onlyBlank} onChange={(e) => setOnlyBlank(e.target.checked)} className="accent-[#4e2a84]" />
              Only blanks
            </label>
          </div>
          {fillable.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-md bg-[#f7f6fa] px-2.5 py-2 text-[12px] text-[#3d3a45]">
              <span>Fill blanks from the dictionary column</span>
              <select
                value={fillFrom}
                onChange={(e) => setFillFrom(e.target.value)}
                aria-label="Dictionary column to copy into blank descriptions"
                className="h-7 min-w-0 flex-1 rounded border border-[#d4d0dd] bg-white px-1.5 text-[12px]"
              >
                <option value="">Choose a column…</option>
                {fillable.map((h) => (
                  <option key={h} value={h}>
                    {h}
                  </option>
                ))}
              </select>
              <button type="button" onClick={fillBlanks} disabled={!fillFrom} className="h-7 rounded border border-[#4e2a84] px-2 font-semibold text-[#4e2a84] hover:bg-[#f4f0fa] disabled:opacity-40">
                Fill
              </button>
            </div>
          )}
          <div className="max-h-[44vh] space-y-2.5 overflow-y-auto overscroll-contain pr-1">
            {shown.map((name, index) => (
              <label key={name} className="block">
                <span className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-[12px] font-semibold text-[#1c1a22]">{name}</span>
                  {(written[name] ?? "").trim() && <span className="text-[11px] text-[#15803d]">✓</span>}
                </span>
                <input
                  type="text"
                  data-description-input
                  value={written[name] ?? ""}
                  onChange={(e) => onChange({ ...written, [name]: e.target.value })}
                  onFocus={() => setFocused(name)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      moveToNext(index);
                    }
                  }}
                  placeholder="Description"
                  aria-label={`Description of ${name}`}
                  className="mt-0.5 h-9 w-full rounded-md border border-[#d4d0dd] bg-white px-2.5 text-[13px] text-[#1c1a22] placeholder:text-[#6b6875] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]"
                />
                {facts(name) && <span className="mt-0.5 block truncate text-[11px] text-[#6b6875]">In your dictionary — {facts(name)}</span>}
              </label>
            ))}
            {shown.length === 0 && <p className="text-[12px] text-[#6b6875]">{onlyBlank && !q ? "Every variable has a description." : "No variables match."}</p>}
          </div>
        </section>

        <section aria-label="Your data dictionary, for reference" className="min-w-0">
          <h3 className="mb-1.5 text-[13px] font-semibold text-[#1c1a22]">Your data dictionary</h3>
          {table ? (
            <div ref={refPanel} className="max-h-[52vh] overflow-auto overscroll-contain rounded-md border border-[#e6e4eb]">
              <table className="w-full text-left text-[12px]">
                <thead className="sticky top-0 bg-[#f7f6fa]">
                  <tr>
                    {table.headers.map((h) => (
                      <th key={h} scope="col" className="whitespace-nowrap px-2.5 py-1.5 font-semibold text-[#55525e]">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {table.rows.map((r, i) => {
                    const active = Boolean(focused) && r.some((c) => norm(c) === norm(focused!));
                    return (
                      <tr key={i} data-active={active} className={`border-t border-[#f1eef6] align-top ${active ? "bg-[#f4f0fa]" : ""}`}>
                        {r.map((c, j) => (
                          <td key={j} className={`px-2.5 py-1.5 text-[#1c1a22] ${active ? "font-medium" : ""}`}>
                            {c}
                          </td>
                        ))}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-[12px] text-[#6b6875]">The dictionary could not be shown.</p>
          )}
        </section>
      </div>
    </div>
  );
}
