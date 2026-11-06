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
    <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-4 bg-[#f8f9fa] p-8 text-center">
      <p className="max-w-md text-[16px] font-medium text-[#111827]">{title}</p>
      {description && (
        <p className="max-w-lg text-[15px] leading-relaxed text-[#6b7280]">
          {description}
        </p>
      )}
      <button
        type="button"
        onClick={openImportModal}
        className="flex h-11 items-center gap-2 border border-[#111827] bg-white px-5 text-[15px] text-[#111827] hover:bg-[#fcfcfc]"
      >
        <Upload className="h-4 w-4" />
        Import cohort + dictionary
      </button>
    </div>
  );
}
