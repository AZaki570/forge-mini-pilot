import { autoChartSteps, type AutoChartSpec } from "./autoCharts";
import { cached, drain } from "./heavyCompute";
import {
  computeDatasetInsights,
  correlationMatrix,
  type CorrelationMatrix,
  type DatasetInsightBundle,
} from "./datasetInsights";
import { buildFindings, type Finding } from "./insightFindings";
import { buildInsightPlan, extrasFindings, orderSections, planFindings, type InsightPlan } from "./insightPlan";
import { insightExtrasSteps, type InsightExtras } from "./insightExtras";
import { applyPatientLevel } from "./patientInsights";
import { getPatientView } from "./patientLevel";
import type { Dataset } from "./types";

export interface InsightPage {
  insights: DatasetInsightBundle;
  autoCharts: AutoChartSpec[];
  matrix: CorrelationMatrix;
  /** Same heatmap with more variables, when the dataset has more to show. */
  matrixMore: CorrelationMatrix | null;
  findings: Finding[];
  plan: InsightPlan;
  extras: InsightExtras;
}

/** The page's work in stages: a background run takes one stage per idle moment, so no single stretch freezes the page. */
export function* insightSteps(dataset: Dataset): Generator<void, InsightPage> {
  const view = getPatientView(dataset);
  yield;
  const rowInsights = computeDatasetInsights(dataset);
  yield;
  const insights = view ? applyPatientLevel(dataset, rowInsights, computeDatasetInsights(view.dataset), view) : rowInsights;
  yield;
  const autoCharts = yield* autoChartSteps(dataset, view);
  yield;
  const matrix = correlationMatrix(dataset, insights.topCorrelations);
  const more = insights.moreCorrelations ?? insights.topCorrelations;
  yield;
  const wide = correlationMatrix(dataset, more, 16);
  const matrixMore = wide.variables.length > matrix.variables.length ? wide : null;
  const plan = buildInsightPlan(dataset, insights, autoCharts.length > 0);
  yield;
  const extras = yield* insightExtrasSteps(dataset, insights, plan, view);
  yield;
  plan.sections = orderSections(plan, insights, extras, autoCharts.length > 0);
  const all = [...buildFindings(insights), ...planFindings(plan, insights), ...extrasFindings(extras, plan)];
  // Things to check first, then notes; keep the list short enough to scan.
  const findings = [...all.filter((f) => f.tone === "attention"), ...all.filter((f) => f.tone === "note")].slice(0, 8);
  return { insights, autoCharts, matrix, matrixMore, findings, plan, extras };
}

/** Everything the Dataset Insights page shows, computed once per dataset. */
export function getInsightPage(dataset: Dataset): InsightPage {
  return cached("insight-page", dataset, (d) => drain(insightSteps(d)));
}
