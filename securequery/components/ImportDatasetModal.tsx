"use client";

import { Check, ChevronDown, FileText, Upload, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
import type { PrepIssue } from "@/lib/types";
import {
  DATA_DICTIONARY_TEMPLATE_CSV,
} from "@/lib/dataDictionary";
import { downloadTextFile } from "@/lib/csv";

export function ImportDatasetModal() {
  const { importModalOpen, closeImportModal, importDatasetPair } = useDataset();
  const [cohortFile, setCohortFile] = useState<File | null>(null);
  const [dictFile, setDictFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pendingImport, setPendingImport] = useState<{
    cohortText: string;
    cohortFileName: string;
    dictionaryText: string;
    dictionaryFileName: string;
    datasetId: string;
    issues: PrepIssue[];
  } | null>(null);
  const [acceptedIssueIds, setAcceptedIssueIds] = useState<string[]>([]);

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
    try {
      const source = pendingImport ?? {
        cohortText: await readFile(cohortFile!),
        cohortFileName: cohortFile!.name,
        dictionaryText: await readFile(dictFile!),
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
      });
      if (result.confirmationRequired) {
        setPendingImport({
          ...source,
          datasetId: result.datasetId,
          issues: result.issues,
        });
        setAcceptedIssueIds([]);
        setNotice("Review the suggested fixes below. Unselected items will remain unchanged.");
        return;
      }
      reset();
      closeImportModal();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed.");
    } finally {
      setBusy(false);
    }
  };

  const step = pendingImport ? 3 : !cohortFile ? 1 : !dictFile ? 2 : 3;
  const canMount = Boolean(pendingImport) || Boolean(cohortFile && dictFile);
  const footerHint = pendingImport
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
        className="w-full max-w-[580px] overflow-hidden rounded-lg bg-white shadow-[0_24px_60px_rgba(28,20,44,0.35)]"
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#eeebf3] px-6 pb-4 pt-5">
          <div>
            <h2 id="import-title" className="text-[20px] font-bold text-[#1c1a22]">
              {pendingImport ? "Review Data Checks" : "Mount Cohort + Data Dictionary"}
            </h2>
            <p className="mt-1 text-[14px] text-[#55525e]">
              {pendingImport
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

        <div className="space-y-3.5 px-6 py-5">
          <StepTracker step={step} working={busy} />

          {pendingImport ? (
            <>
              {notice && (
                <p
                  className="rounded-lg border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[13px] leading-relaxed text-[#78350f]"
                  role="status"
                >
                  {notice}
                </p>
              )}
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
                label="Data dictionary CSV"
                hint='Must include a "variable" column.'
                file={dictFile}
                onFile={setDictFile}
                accept=".csv"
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

        <div className="flex items-center justify-between gap-3 border-t border-[#eeebf3] bg-[#f7f6fa] px-6 py-4">
          <span className="text-[13px] text-[#6b6875]">{footerHint}</span>
          <div className="flex gap-2.5">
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
              {busy ? "Mounting\u2026" : pendingImport ? "Confirm and Mount" : "Mount Dataset"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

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
