"use client";

import { Upload } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";

export function NoDatasetPlaceholder({
  title,
  description,
}: {
  title: string;
  description?: string;
}) {
  const { openImportModal } = useDataset();

  return (
    <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-4 bg-[#fafafb] p-8 text-center">
      <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-[#f1ecf8] text-[#4e2a84]">
        <Upload className="h-6 w-6" />
      </span>
      <p className="max-w-md text-[20px] font-bold text-[#1c1a22]">{title}</p>
      {description && (
        <p className="max-w-lg text-[15px] leading-relaxed text-[#55525e]">
          {description}
        </p>
      )}
      <button
        type="button"
        onClick={openImportModal}
        className="flex h-11 items-center gap-2 rounded-[10px] bg-[#4e2a84] px-5 text-[15px] font-semibold text-white hover:bg-[#3b1f66]"
      >
        <Upload className="h-4 w-4" />
        Import cohort + dictionary
      </button>
    </div>
  );
}
