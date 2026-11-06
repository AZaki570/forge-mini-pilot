"use client";

import { FileText, Upload, X } from "lucide-react";
import { useState } from "react";
import { useDataset } from "@/context/DatasetProvider";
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

  if (!importModalOpen) return null;

  const reset = () => {
    setCohortFile(null);
    setDictFile(null);
    setError(null);
    setNotice(null);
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
    if (!cohortFile || !dictFile) {
      setError("Select both a cohort CSV and a data dictionary CSV.");
      return;
    }
    setBusy(true);
    try {
      const cohortText = await readFile(cohortFile);
      const dictionaryText = await readFile(dictFile);
      const { warnings } = importDatasetPair({
        cohortText,
        cohortFileName: cohortFile.name,
        dictionaryText,
        dictionaryFileName: dictFile.name,
      });
      if (warnings.length) {
        setNotice(warnings.join(" "));
      }
      reset();
      closeImportModal();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
      <div
        role="dialog"
        aria-labelledby="import-title"
        className="w-full max-w-lg border border-[#e5e7eb] bg-white shadow-sm"
      >
        <div className="flex items-center justify-between border-b border-[#e5e7eb] px-5 py-4">
          <div>
            <h2 id="import-title" className="text-[16px] font-semibold text-[#111827]">
              Mount cohort + data dictionary
            </h2>
            <p className="mt-1 text-[14px] text-[#6b7280]">
              Both files are required. Upload sends the CSVs to the configured API.
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close">
            <X className="h-5 w-5 text-[#6b7280]" />
          </button>
        </div>

        <div className="space-y-4 px-5 py-4">
          <FilePick
            label="1. Cohort CSV"
            hint="Patient-level or record-level rows"
            file={cohortFile}
            onFile={setCohortFile}
            accept=".csv"
          />
          <FilePick
            label="2. Data dictionary CSV"
            hint='Must include a "variable" column (see template)'
            file={dictFile}
            onFile={setDictFile}
            accept=".csv"
          />

          <div className="border border-[#e5e7eb] bg-[#f8f9fa] p-3 text-[13px] leading-relaxed text-[#4b5563]">
            <strong className="text-[#111827]">Where is my data stored?</strong>{" "}
            The CSVs are sent to the configured FastAPI service and held in its
            memory while it runs. The agents receive the dataset summary and
            dictionary, not raw rows. Use the approved Azure model configuration
            for real patient data.
          </div>

          <button
            type="button"
            onClick={() =>
              downloadTextFile(
                "securequery_data_dictionary_template.csv",
                DATA_DICTIONARY_TEMPLATE_CSV,
              )
            }
            className="text-[14px] text-[#111827] underline underline-offset-2"
          >
            Download dictionary template (.csv)
          </button>

          {error && (
            <p className="text-[14px] text-red-700" role="alert">
              {error}
            </p>
          )}
          {notice && (
            <p className="text-[14px] text-amber-800" role="status">
              {notice}
            </p>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-[#e5e7eb] px-5 py-4">
          <button
            type="button"
            onClick={onClose}
            className="h-10 border border-[#e5e7eb] px-4 text-[14px] text-[#374151]"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={onMount}
            className="flex h-10 items-center gap-2 border border-[#111827] bg-[#111827] px-4 text-[14px] text-white disabled:opacity-50"
          >
            <Upload className="h-4 w-4" />
            Mount dataset
          </button>
        </div>
      </div>
    </div>
  );
}

function FilePick({
  label,
  hint,
  file,
  onFile,
  accept,
}: {
  label: string;
  hint: string;
  file: File | null;
  onFile: (f: File | null) => void;
  accept: string;
}) {
  return (
    <label className="block cursor-pointer border border-[#e5e7eb] p-4 hover:border-[#111827]">
      <div className="flex items-start gap-3">
        <FileText className="mt-0.5 h-5 w-5 text-[#111827]" />
        <div className="min-w-0 flex-1">
          <div className="text-[15px] font-medium text-[#111827]">{label}</div>
          <div className="text-[13px] text-[#6b7280]">{hint}</div>
          <div className="mt-2 truncate font-mono text-[13px] text-[#374151]">
            {file ? file.name : "Click to choose file…"}
          </div>
        </div>
      </div>
      <input
        type="file"
        accept={accept}
        className="hidden"
        onChange={(e) => onFile(e.target.files?.[0] ?? null)}
      />
    </label>
  );
}
