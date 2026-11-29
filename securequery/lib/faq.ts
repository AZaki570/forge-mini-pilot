/** FAQ content for the SecureQuery site: written in advance, no model involved. */
export const FAQ_CATEGORIES = ["About SecureQuery", "Getting started", "Answers you can trust", "Privacy and data", "Tools and pages"] as const;
export type FaqCategory = (typeof FAQ_CATEGORIES)[number];

export const FAQ_CATEGORY_DESCRIPTIONS: Record<FaqCategory, string> = {
  "About SecureQuery": "A quick overview of what SecureQuery does and who it helps.",
  "Getting started": "Prepare your data and ask clear questions with useful results.",
  "Answers you can trust": "Learn how answers are checked and what to do when checks disagree.",
  "Privacy and data": "See what is stored, what reaches the model, and which model is available.",
  "Tools and pages": "Find guidance for patient lookup, charts, SQL, and saved questions.",
};

export interface FaqEntry {
  id: string;
  category: FaqCategory;
  question: string;
  answer: string;
  /** Extra words that should also match this entry in free-text questions. */
  keywords: string[];
}

export const FAQ: FaqEntry[] = [
  {
    id: "what-is",
    category: "About SecureQuery",
    question: "What is SecureQuery?",
    answer:
      "SecureQuery is a workbench for asking questions about clinical data in plain English. You import a patient cohort, type a question such as \"What is the average age by sex?\", and get back an answer, a table or chart, and the exact SQL that produced it. No SQL knowledge is needed, and every answer can be inspected.",
    keywords: ["what", "securequery", "about", "overview", "purpose", "tool", "workbench"],
  },
  {
    id: "who-for",
    category: "About SecureQuery",
    question: "Who is it for?",
    answer:
      "Clinicians, researchers and analysts who work with patient data (built around ICU patient-day data) and want quick, checkable answers without writing queries or waiting for a data team.",
    keywords: ["who", "users", "clinician", "researcher", "analyst", "audience", "icu"],
  },
  {
    id: "offers",
    category: "About SecureQuery",
    question: "What can I do with it?",
    answer:
      "Ask questions in chat and get checked answers; browse Dataset Insights (automatic charts, missing-data and distribution summaries); read the Variable Dictionary; look up a single patient; write your own read-only SQL in the SQL Sandbox; turn results into charts and Python code; and pin the questions you ask often.",
    keywords: ["features", "offers", "do", "capabilities", "insights", "dictionary", "sandbox", "lookup", "pin"],
  },
  {
    id: "import",
    category: "Getting started",
    question: "How do I import a cohort?",
    answer:
      "Use Import Cohort + Dictionary in the header or on the Datasets page. You need two CSV files: the cohort data and a data dictionary describing each variable. SecureQuery can suggest fixes to the data (for example inconsistent labels) and you review them before the dataset is mounted.",
    keywords: ["import", "upload", "csv", "dictionary", "file", "mount", "load", "start"],
  },
  {
    id: "dictionary-needed",
    category: "Getting started",
    question: "Why does it need a data dictionary?",
    answer:
      "The dictionary tells the system what each column means, its type and allowed values, and whether it describes the patient, the ICU stay or a single ICU day. That is how questions like \"average age\" are answered per patient instead of per row. A good dictionary directly improves answer quality.",
    keywords: ["dictionary", "codebook", "columns", "meaning", "level", "variables", "needed"],
  },
  {
    id: "row-meaning",
    category: "Getting started",
    question: "Is each row a patient?",
    answer:
      "In the ICU patient-day layout, no: each row is one day in the ICU for one patient, so a patient appears on many rows. SecureQuery accounts for this. Counting people uses distinct patient IDs, and patient-level averages and percentages are calculated once per patient, not once per day.",
    keywords: ["row", "patient", "day", "icu", "grain", "distinct", "count", "duplicate"],
  },
  {
    id: "ask-well",
    category: "Getting started",
    question: "How should I phrase a question?",
    answer:
      "Be specific about the measure and the group. \"What is the average BMI by sex?\" returns one row per sex; \"Is age related to BMI?\" returns one overall number. Say whether you mean patients or ICU days if it matters. Follow-up questions such as \"now only for ventilated patients\" work too.",
    keywords: ["ask", "phrase", "question", "tips", "follow", "example", "write", "wording"],
  },
  {
    id: "two-checks",
    category: "Answers you can trust",
    question: "How do I know an answer is correct?",
    answer:
      "For data questions, SecureQuery normally compares the SQL agent's result with a separate checker that uses a different method. When they agree, the answer is marked as checked. You can open the Verification inspector to review the SQL and checking details. If checking is turned off on the server, the answer is labeled \"Not checked.\"",
    keywords: ["verify", "check", "correct", "trust", "accurate", "referee", "two", "independent", "badge"],
  },
  {
    id: "disagree",
    category: "Answers you can trust",
    question: "Why did I get \"I couldn't verify this answer\"?",
    answer:
      "The SQL agent and checker did not agree within the allowed attempts, so SecureQuery does not mark the answer as verified. Try clarifying the measure or saying whether you want one overall result or a breakdown. You can also send the question to the data team.",
    keywords: ["verify", "disagree", "cannot", "couldn", "failed", "rounds", "rephrase", "data team", "withheld"],
  },
  {
    id: "speed",
    category: "Answers you can trust",
    question: "Why can an answer take a minute?",
    answer:
      "Answer time depends on the question, the size of the data being queried, and the connection to the AI service. SecureQuery also checks results; when the first two methods disagree, it may take extra attempts to resolve the difference.",
    keywords: ["slow", "time", "long", "wait", "speed", "fast", "minute", "performance", "rounds"],
  },
  {
    id: "clinical-use",
    category: "Answers you can trust",
    question: "Can I use an answer to make clinical decisions?",
    answer:
      "No. SecureQuery is for exploring and understanding a cohort. Two agreeing methods make a wrong answer less likely, but they can share the same misreading of your question. Read the SQL and assumptions, and confirm anything important before acting on it.",
    keywords: ["clinical", "decision", "medical", "safe", "rely", "diagnosis", "treatment", "reliable", "limits"],
  },
  {
    id: "which-data",
    category: "Getting started",
    question: "What kind of data works best?",
    answer:
      "Any cohort CSV with a matching data dictionary. It is tuned for ICU patient-day data, where one patient has a row for each ICU day and a patient ID column links the rows. Other layouts work, but the dictionary then needs to say clearly what a row represents.",
    keywords: ["data", "format", "dataset", "layout", "csv", "icu", "supported", "columns", "file"],
  },
  {
    id: "rate",
    category: "Answers you can trust",
    question: "What do the thumbs up and thumbs down do?",
    answer:
      "They record whether a checked answer was right. A thumbs up saves the question and its SQL as a verified example that can guide similar future questions; a thumbs down records that the answer was not right. Only answers that passed both checks can be rated.",
    keywords: ["feedback", "thumbs", "rate", "helpful", "right", "examples", "like"],
  },
  {
    id: "model-sees",
    category: "Privacy and data",
    question: "What can the AI model see?",
    answer:
      "The model receives your question and dataset details such as column names, types, and relevant dictionary notes. Raw patient rows are not sent directly to the model; generated SQL runs on the server against your data. For follow-ups, SecureQuery may also send earlier questions, answer summaries, and SQL as context, which can include values from a previous result.",
    keywords: ["privacy", "data", "patient", "rows", "see", "private", "send", "model", "sent"],
  },
  {
    id: "storage",
    category: "Privacy and data",
    question: "Where is my data stored?",
    answer:
      "Imported files are parsed in your browser and kept for the session. If you turn on Remember on this device for a dataset (Datasets page), it is stored unencrypted in this browser, with its conversation and pinned questions, until you turn it off or remove it. Do not enable it on a shared computer.",
    keywords: ["store", "stored", "save", "saved", "remember", "browser", "persist", "keep", "delete", "device"],
  },
  {
    id: "models",
    category: "Privacy and data",
    question: "Which AI model does SecureQuery use?",
    answer:
      "Azure OpenAI is the only model available in SecureQuery. Its deployment is configured on the agent API, so there is no model choice to make in the app. If the connection is unavailable, start or check the agent API and use Retry API connection.",
    keywords: ["azure", "provider", "openai", "deployment", "connection", "model"],
  },
  {
    id: "insights",
    category: "Tools and pages",
    question: "What is Dataset Insights?",
    answer:
      "An automatic overview of the mounted cohort: how complete each variable is, distributions, relationships between variables and patient-level versus per-day summaries, with charts chosen to fit the data. Large datasets show a loading screen while the summaries are prepared.",
    keywords: ["insights", "overview", "summary", "missing", "heatmap", "distribution", "profile", "explore"],
  },
  {
    id: "charts",
    category: "Tools and pages",
    question: "Can I change a chart or export it?",
    answer:
      "Yes. In the Chart tab you can switch chart types and the renderer (ECharts or Plotly) and export a PNG. The Python tab shows a script for the chart you are viewing and can render it on the server using synthetic data only.",
    keywords: ["chart", "graph", "plot", "export", "png", "python", "plotly", "seaborn"],
  },
  {
    id: "sandbox",
    category: "Tools and pages",
    question: "Can I write or edit the SQL myself?",
    answer:
      "Yes. Edit in sandbox opens the SQL Sandbox with the query loaded. It accepts SELECT queries only, so it cannot change your data. Results can be charted and exported as CSV.",
    keywords: ["sandbox", "edit", "query", "write", "select", "run", "csv", "sql"],
  },
  {
    id: "lookup",
    category: "Tools and pages",
    question: "Can I look at one patient?",
    answer:
      "Yes. Patient Lookup shares Analysis Workspace's query pipeline, with one key difference: before analysis, the server filters the cohort to that patient's rows. By default, the SQL agent answers and a separate checker reviews the result, so it is not SQL-only. Patient questions skip AI chart selection. Server settings can choose the experimental writer and checker or turn checking off; unchecked answers are labeled \"Not checked.\"",
    keywords: ["patient", "lookup", "single", "individual", "scope", "timeline", "id", "agent", "checker"],
  },
  {
    id: "pins",
    category: "Tools and pages",
    question: "Can I save questions I ask often?",
    answer:
      "Yes. Pin a question from the chat and it appears above the message box for one-click reuse on the same dataset.",
    keywords: ["pin", "save", "favorite", "reuse", "shortcut", "repeat"],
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
