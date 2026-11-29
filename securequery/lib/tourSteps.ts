import type { NavView } from "@/lib/types";
import type { Side } from "@/lib/tourPosition";

/** The `data-tour` names the real elements carry. Keep this list in sync with the app shell. */
export const TOUR_ANCHORS = [
  "model-selector",
  "import-button",
  "sidebar-nav",
  "nav-datasets",
  "nav-insights",
  "nav-dictionary",
  "nav-workspace",
  "composer",
  "conversation",
  "answer",
  "inspector",
] as const;
export type TourAnchor = (typeof TOUR_ANCHORS)[number];

/** Visual-only sample screen shown inside a tour step. */
export type TourPreview =
  | "model"
  | "import"
  | "checks"
  | "datasets"
  | "insights"
  | "dictionary"
  | "other-views"
  | "ask"
  | "answer"
  | "inspector";

export type StepKind = "info" | "finish";

export interface TourStep {
  id: string;
  kind: StepKind;
  title: string;
  body: readonly string[];
  preview?: TourPreview;
  /** The element to point at. If it is missing, the tour uses its fallback anchor or centres. */
  anchor?: TourAnchor;
  /** Which side of the anchor the card prefers. */
  side?: Side;
  /** Navigation label this step is introducing. The tour does not navigate or change app state. */
  view?: NavView;
}

export const TOUR_STEPS: readonly TourStep[] = [
  {
    id: "welcome",
    kind: "info",
    title: "Welcome to SecureQuery",
    body: [
      "This tour walks through setting up SecureQuery, exploring a patient dataset, asking a question, and reviewing the result.",
      "All examples use made-up data. The tour does not upload files or run an analysis. Press Esc or choose Skip tour to close it.",
    ],
  },
  {
    id: "model",
    kind: "info",
    title: "Check the Azure model connection",
    anchor: "model-selector",
    side: "left",
    preview: "model",
    body: [
      "SecureQuery uses the Azure OpenAI deployment configured for its agent API. Azure OpenAI is the only model available in the app.",
      "Check the status before asking a question. If setup is needed, the panel lists the missing settings. The connection test sends a short check without cohort records.",
    ],
  },
  {
    id: "import",
    kind: "info",
    title: "Import two matching CSV files",
    anchor: "import-button",
    side: "below",
    preview: "import",
    body: [
      "Select Import CSV in the top bar when you are ready to add a dataset.",
      "Choose two matching files: a cohort CSV with patient records and a data dictionary that explains each column, its units, and whether a row describes a patient or a visit/day. Both files are needed.",
    ],
  },
  {
    id: "checks",
    kind: "info",
    title: "Review suggested data changes",
    anchor: "import-button",
    side: "below",
    preview: "checks",
    body: [
      "Before adding a dataset, SecureQuery checks for values that may be unusual or inconsistent, such as an age outside the expected range.",
      "Review each suggestion and select only the changes you want. Nothing changes until you confirm them.",
    ],
  },
  {
    id: "datasets",
    kind: "info",
    title: "Choose an active dataset",
    anchor: "nav-datasets",
    side: "right",
    preview: "datasets",
    view: "datasets",
    body: [
      "Datasets lists the files you have added and previews their first rows.",
      "Choose one active dataset. Insights, the Variable Dictionary, and Analysis Workspace will all use that same dataset.",
    ],
  },
  {
    id: "insights",
    kind: "info",
    title: "Get to know the data in Insights",
    anchor: "nav-insights",
    side: "right",
    preview: "insights",
    view: "insights",
    body: [
      "Open Dataset Insights for a quick overview before asking a question.",
      "Review row counts, missing values, value ranges, and distributions to spot patterns or data issues. The preview uses made-up values.",
    ],
  },
  {
    id: "dictionary",
    kind: "info",
    title: "Understand each variable",
    anchor: "nav-dictionary",
    side: "right",
    preview: "dictionary",
    view: "dictionary",
    body: [
      "The Variable Dictionary explains what each column means, its type and units, and whether it describes a patient or a visit/day.",
      "Check the definitions and notes for variables you plan to use. Clear descriptions help SecureQuery choose the right columns and counting rules.",
    ],
  },
  {
    id: "other-views",
    kind: "info",
    title: "Find the other tools",
    anchor: "sidebar-nav",
    side: "right",
    preview: "other-views",
    body: [
      "Patient Lookup shows one patient’s details and measurements over time.",
      "SQL Sandbox lets you run your own read-only SQL queries. FAQ explains privacy, importing, and data checks.",
    ],
  },
  {
    id: "ask",
    kind: "info",
    title: "Ask one clear question",
    anchor: "nav-workspace",
    side: "right",
    preview: "ask",
    view: "workspace",
    body: [
      "In Analysis Workspace, name the measurement and how you want to group it. For example: “What was the average ICU stay for each diagnosis?”",
      "The example question is only a preview. This tour never sends a question to the model.",
    ],
  },
  {
    id: "answer",
    kind: "info",
    title: "Read the result and its check",
    anchor: "answer",
    side: "right",
    preview: "answer",
    view: "workspace",
    body: [
      "An answer includes a short explanation and a result table or chart. A green check means both validation methods agreed.",
      "If the checks disagree, SecureQuery flags the result instead of presenting it as verified. The values shown here are made up.",
    ],
  },
  {
    id: "inspector",
    kind: "info",
    title: "Check how the answer was made",
    anchor: "inspector",
    side: "left",
    preview: "inspector",
    view: "workspace",
    body: [
      "Use the inspector tabs to view the chart, result table, SQL query, and methodology behind an answer.",
      "Review the query and assumptions to see how SecureQuery produced the result. The code and numbers here are examples only.",
    ],
  },
  {
    id: "done",
    kind: "finish",
    title: "Ready to try it?",
    anchor: "nav-workspace",
    side: "right",
    body: [
      "To get started, confirm Azure OpenAI is connected, import both dataset files, and choose the active dataset. Then explore it, ask a question, and review the answer.",
      "Open Guided tour from the sidebar whenever you want a refresher.",
    ],
  },
];

/** Position of the step with this id, or -1. */
export function stepIndex(id: TourStep["id"]): number {
  return TOUR_STEPS.findIndex((step) => step.id === id);
}
