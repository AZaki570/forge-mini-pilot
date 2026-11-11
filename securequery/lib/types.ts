export type ColumnKind = "continuous" | "categorical";

export type NavView =
  | "workspace"
  | "datasets"
  | "insights"
  | "dictionary";

export type ChartKind = "BAR" | "LINE" | "PIE" | "SCATTER";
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
export interface CrossCheckResult {
  status: "agreed" | "disagreed" | "not_checked";
  reason: string | null;
  rounds: number;
}

export interface AnalysisResult {
  id: string;
  question: string;
  headline: string;
  interpretation: string;
  kpis: [KpiCell, KpiCell, KpiCell, KpiCell];
  chartKind: ChartKind;
  chartData: Record<string, string | number | null>[];
  chartXKey: string;
  chartYKey: string;
  chartSeriesKey?: string;
  chartXLabel?: string;
  chartYLabel?: string;
  chartTitle?: string;
  chartDescription?: string;
  taskType?: "sql_only" | "visualization_only" | "both";
  tableColumns: string[];
  tableRows: Record<string, string | number>[];
  sql: string;
  crossCheck?: CrossCheckResult | null;
  /** The answer's SQL on its own, for saving a verified example. */
  answerSql?: string | null;
  /** Server-side id of an answer both checks agreed on; needed to rate it. */
  answerId?: string | null;
  methodology: {
    testName: string;
    testStatistic: string;
    degreesOfFreedom: string;
    variableRoles: string;
  };
  compatibleCharts: ChartKind[];
}

export interface EmpiricalProfile {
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
