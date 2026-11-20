/** Placeholder FAQ content: written in advance, no model involved. */
export interface FaqEntry {
  id: string;
  question: string;
  answer: string;
  /** Extra words that should also match this entry in free-text questions. */
  keywords: string[];
}

export const FAQ: FaqEntry[] = [
  {
    id: "model-sees",
    question: "What can the AI model see?",
    answer:
      "Only your question and the schema (column names and types). Patient rows are never sent to the model. Answers come from SQL that is run on your cohort inside the app's own database.",
    keywords: ["privacy", "data", "patient", "rows", "see", "private", "send", "model"],
  },
  {
    id: "verify-sql",
    question: "How do I check an answer is correct?",
    answer:
      "Open the Verification inspector next to the chat. The SQL Query tab shows the exact query that produced the answer, and the Methodology tab explains the approach. Queries are validated and read-only before they run.",
    keywords: ["verify", "check", "correct", "trust", "sql", "inspector", "methodology", "accurate"],
  },
  {
    id: "storage",
    question: "Where is my data stored?",
    answer:
      "Imported files are parsed in your browser and kept in this tab for the session. If you turn on Remember on this device for a dataset (Datasets page), it is stored unencrypted in this browser, with its conversation and pinned questions, until you turn it off or remove it.",
    keywords: ["store", "stored", "save", "saved", "remember", "browser", "persist", "keep", "delete"],
  },
  {
    id: "import",
    question: "How do I import a cohort?",
    answer:
      "Use Import Cohort + Dictionary in the header or on the Datasets page. You need two CSV files: the cohort data and a data dictionary describing its variables. You can review suggested fixes to the data before it is mounted.",
    keywords: ["import", "upload", "csv", "dictionary", "file", "mount", "load"],
  },
  {
    id: "models",
    question: "Which model providers are supported?",
    answer:
      "Azure OpenAI and a local llama.cpp Gemma 4 E2B model. Switch between them in the Model provider card in the sidebar and test the connection first. Use the local model with synthetic data only; real patient data uses the approved Azure configuration.",
    keywords: ["azure", "gemma", "llama", "provider", "openai", "local", "switch"],
  },
  {
    id: "charts",
    question: "Can I change a chart or export it?",
    answer:
      "Yes. In the Chart tab you can switch chart types and the renderer (ECharts or Plotly), and export a PNG. The Python tab shows a script for the chart you are viewing and can render it on the server.",
    keywords: ["chart", "graph", "plot", "export", "png", "python", "plotly", "seaborn"],
  },
  {
    id: "sandbox",
    question: "Can I edit the SQL myself?",
    answer:
      "Yes. Edit in sandbox opens the SQL Sandbox with the query loaded. It is read-only (SELECT queries), so it cannot change your data. Results can be charted and exported as CSV.",
    keywords: ["sandbox", "edit", "query", "write", "select", "run", "csv"],
  },
];

const STOP = new Set(["what", "the", "and", "can", "how", "does", "for", "with", "this", "that", "are", "you", "your", "from", "where", "which", "who", "why", "when", "into", "have", "has", "was", "were", "not"]);
const words = (text: string) => (text.toLowerCase().match(/[a-z0-9]+/g) ?? []).filter((w) => !STOP.has(w));

/** The best matching entry for a free-text question, or null when nothing fits. Plain word overlap. */
export function matchFaq(text: string): FaqEntry | null {
  const asked = new Set(words(text));
  let best: FaqEntry | null = null;
  let bestScore = 0;
  for (const entry of FAQ) {
    const pool = new Set([...words(entry.question), ...entry.keywords]);
    let score = 0;
    for (const w of asked) if (w.length > 2 && pool.has(w)) score += 1;
    if (score > bestScore) {
      best = entry;
      bestScore = score;
    }
  }
  return best;
}
