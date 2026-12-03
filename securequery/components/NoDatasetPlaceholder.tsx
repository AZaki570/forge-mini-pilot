"use client";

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
    <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-3 bg-[#f7f6fa] px-10 py-8 text-center">
      <p className="max-w-md text-[18px] font-semibold text-[#1c1a22]">{title}</p>
      {description && (
        <p className="max-w-lg text-[15px] leading-relaxed text-[#55525e]">
          {description}
        </p>
      )}
      <button
        type="button"
        onClick={openImportModal}
        className="mt-1 h-10 rounded-lg bg-[#4e2a84] px-4 text-[15px] font-medium text-white hover:bg-[#3b1f66]"
      >
        Import Cohort + Dictionary
      </button>
    </div>
  );
}
