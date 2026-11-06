import { mountAgentDataset } from "@/lib/agentClient";
import {
  serializeDatasetToCsv,
  serializeDictionaryToCsv,
} from "@/lib/csv";
import type { Dataset } from "@/lib/types";

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Retry while Next BFF or FastAPI is still starting (avoids race on first paint). */
export async function syncDatasetToSqlAgent(
  dataset: Dataset,
  files?: { cohortCsv: string; dictionaryCsv: string },
): Promise<void> {
  const payload = {
    datasetId: dataset.id,
    cohortFileName: dataset.fileName,
    dictionaryFileName: dataset.dictionaryFileName,
    cohortCsv: files?.cohortCsv ?? serializeDatasetToCsv(dataset),
    dictionaryCsv: files?.dictionaryCsv ?? serializeDictionaryToCsv(dataset),
  };

  const maxAttempts = 12;
  let lastError: unknown;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      await mountAgentDataset(payload);
      return;
    } catch (err) {
      lastError = err;
      const isLast = attempt === maxAttempts - 1;
      if (isLast) break;
      await sleep(Math.min(400 * 2 ** attempt, 8000));
    }
  }

  throw lastError instanceof Error
    ? lastError
    : new Error("SQL agent dataset sync failed");
}
