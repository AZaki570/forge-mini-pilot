export type ColumnKind = "continuous" | "categorical";

export type NavView =
  | "workspace"
  | "datasets"
  | "insights"
  | "dictionary"
  | "sandbox"
  | "patient";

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
  /** Standalone Plotly script for the kind in `pythonKind` (backend-generated). */
  pythonCode?: string;
  pythonCodeSeaborn?: string;
  pythonKind?: ChartKind;
  /** Backend chart spec, sent back (never code) when the Python tab runs the chart. */
  presentationSpec?: Record<string, unknown>;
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
  chartLowerKey?: string;
  chartUpperKey?: string;
  chartReferenceValue?: number;
  chartLogScale?: boolean;
  chartXLabel?: string;
  chartYLabel?: string;
  chartTitle?: string;
  chartDescription?: string;
  pythonCode?: string;
  pythonCodeSeaborn?: string;
  pythonKind?: ChartKind;
  presentationSpec?: Record<string, unknown>;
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
