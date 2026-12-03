export type ColumnKind = "continuous" | "categorical";

export type NavView =
  | "workspace"
  | "datasets"
  | "insights"
  | "dictionary"
  | "sandbox"
  | "patient"
  | "faq";

export type ChartKind =
  | "BAR"
  | "LINE"
  | "AREA"
  | "PIE"
  | "DONUT"
  | "SCATTER"
  | "STACKED_BAR"
  | "HORIZONTAL_BAR"
  | "HEATMAP"
  | "SANKEY"
  | "HISTOGRAM"
  | "KAPLAN_MEIER"
  | "FOREST";
export type ChartEngine = "echarts" | "plotly";

export interface ColumnMeta {
  name: string;
  kind: ColumnKind;
}

export interface DatasetRecord {
  [key: string]: string | number;
}

export interface Dataset {
  id: string;
  name: string;
  /** Original cohort filename from the user's machine (not a server path). */
  fileName: string;
  dictionaryFileName: string;
  /** Parsed codebook rows from the companion dictionary CSV. */
  dictionary: CodebookEntry[];
  rows: DatasetRecord[];
  columns: ColumnMeta[];
  /** When this cohort was mounted in the current browser session. */
  mountedAt: string;
  /** Whether the user reviewed any suggested data fixes for this cohort. */
  prepReviewed?: boolean;
  /** Kept in this browser (IndexedDB) across visits. Off by default; the rows are stored unencrypted. */
  remember?: boolean;
}

export interface PrepIssue {
  id: string;
  column: string;
  question: string;
  action: "set_missing" | "rename";
  detail: Record<string, unknown>;
}

export interface KpiCell {
  label: string;
  value: string;
  sub?: string;
}

/** Result of the backend's independent second check (separate from SQL verification). */
export interface CrossCheckMethod {
  name: string;
  kind: "sql_agent" | "pandas_check" | "pandas_writer" | "sql_check";
  outcome: "answered" | "failed";
  detail: string | null;
  unit: string | null;
  shape: "single value" | "table" | null;
  rows: number | null;
  columns_used: string[];
  assumptions: string[];
  /** The SQL or pandas code that ran. */
  code: string | null;
}

export interface CrossCheckRound {
  round: number;
  category: string;
  summary: string;
}

export interface CrossCheckResult {
  status: "agreed" | "disagreed" | "not_checked";
  reason: string | null;
  rounds: number;
  /** Everything below is only present when the answer could not be verified, and never holds result values. */
  category?: string | null;
  explanation?: string | null;
  methods?: CrossCheckMethod[];
  attempts?: CrossCheckRound[];
  suggestions?: string[];
  note?: string | null;
}

/** One chart panel; `AnalysisResult` may include several when the agent suggests multiple views. */
export interface ChartViewSpec {
  chartKind: ChartKind;
  compatibleCharts: ChartKind[];
  chartXKey: string;
  chartYKey: string;
  chartSeriesKey?: string;
  chartLowerKey?: string;
  chartUpperKey?: string;
  chartReferenceValue?: number;
  chartLogScale?: boolean;
  chartXLabel?: string;
  chartYLabel?: string;
  chartTitle?: string;
  chartDescription?: string;
  /** Backend chart spec, sent back (never code) when the Python tab runs the chart. */
}

/** How an answer was computed, written by the backend: the plan, the columns it read (as the dictionary describes them) and what it assumed. */
/** A verified answer that was stored earlier and reused without asking the models. */
export interface Reused {
  at: string;
  callsSaved: number | null;
  tokensSaved: number | null;
}

export interface HowComputed {
  method: "form" | "sql";
  checkedBy?: string;
  summary: string;
  steps: string[];
  columns: { name: string; meaning: string; level: string | null; usedFor: string }[];
  assumptions: string[];
}

/** One excerpt of the dataset documentation (a preparation notebook or the research paper) an answer was written from. */
export interface EvidenceItem {
  rank: number;
  sourceType: "notebook" | "research_paper" | string;
  sourceName: string;
  section: string;
  columns?: string;
  excerpt: string;
  /** The answer cites this excerpt by its number. */
  cited: boolean;
}

export interface AnalysisResult {
  id: string;
  question: string;
  headline: string;
  interpretation: string;
  /** The agent needs a detail from the user: the interpretation holds the question(s) as Markdown. */
  clarification?: boolean;
  /** What the agent assumed, kept apart from the summary so the reply can fold it away. */
  assumptions?: string[];
  kpis: [KpiCell, KpiCell, KpiCell, KpiCell];
  chartKind: ChartKind;
  chartData: Record<string, string | number | null>[];
  chartXKey: string;
  chartYKey: string;
  chartSeriesKey?: string;
  chartLowerKey?: string;
  chartUpperKey?: string;
  chartReferenceValue?: number;
  chartLogScale?: boolean;
  chartXLabel?: string;
  chartYLabel?: string;
  chartTitle?: string;
  chartDescription?: string;
  crossCheck?: CrossCheckResult | null;
  /** The answer's SQL on its own, for saving a verified example. */
  answerSql?: string | null;
  /** Server-side id of an answer both checks agreed on; needed to rate it. */
  answerId?: string | null;
  /** Plain-language account of how the answer was computed; absent for general or failed answers. */
  howComputed?: HowComputed;
  /** Set on an answer taken from the dataset documentation: the excerpts it was written from (it has no table). */
  evidence?: EvidenceItem[];
  /** Set when this answer came from the store of verified answers. */
  reused?: Reused;
  /** A question with several parts: each part is its own checked answer, shown below the main one. */
  parts?: AnalysisResult[];
  /** When set, inspector shows one chart per entry (same `chartData` as the parent). */
  chartViews?: ChartViewSpec[];
  taskType?: "both";
  tableColumns: string[];
  tableRows: Record<string, string | number>[];
  sql: string;
  methodology: {
    testName: string;
    testStatistic: string;
    degreesOfFreedom: string;
    variableRoles: string;
  };
  compatibleCharts: ChartKind[];
}

export interface EmpiricalProfile {
  /** Counted per patient (fixed within a patient) or per ICU day (one row). Unset when rows are not repeated. */
  basis?: "patients" | "days";
  kind: ColumnKind;
  n: number;
  missing: number;
  mean?: number;
  sd?: number;
  min?: number;
  q1?: number;
  median?: number;
  q3?: number;
  max?: number;
  iqr?: number;
  skewness?: number;
  ci95?: [number, number];
  outlierCount?: number;
  histogram?: { bin: string; count: number }[];
  categories?: { value: string; count: number; pct: number }[];
}

export interface CodebookEntry {
  variable: string;
  label: string;
  cdiscDomain: "DM" | "VS" | "LB" | "CE" | "SU" | "EX";
  terminology: string;
  unit: string;
  referenceRange: string;
  collectionMethod: string;
  validationRule: string;
  kind: ColumnKind;
  level?: string;
  dataType?: string;
  unitsOrValues?: string;
  description?: string;
}
