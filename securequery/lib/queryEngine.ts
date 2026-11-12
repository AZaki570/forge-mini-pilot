import { ageDecile, isHypertensive } from "./datasetUtils";
import {
  calcMean,
  calcStdDev,
  fmtNum,
  fmtP,
  oneWayAnova,
  pearsonCorrelation,
  welchTTest,
} from "./stats";
import { pickRecommendedCharts } from "./chartRecommendations";
import type { AnalysisResult, ChartKind, Dataset, KpiCell } from "./types";

export const SUGGESTED_PROMPTS = [
  "What is the average age of patients with diabetes?",
  "Compare blood pressure between male and female patients.",
  "Is there a statistically significant difference in cholesterol levels between treatment groups?",
  "Show the distribution of BMI across different age groups.",
  "Which variables are most strongly associated with hypertension?",
] as const;

function numCol(dataset: Dataset, col: string): number[] {
  return dataset.rows
    .map((r) => Number(r[col]))
    .filter((n) => Number.isFinite(n));
}

function rowsWhere(dataset: Dataset, pred: (r: (typeof dataset.rows)[0]) => boolean) {
  return dataset.rows.filter(pred);
}

function kpis(cells: [KpiCell, KpiCell, KpiCell, KpiCell]): AnalysisResult["kpis"] {
  return cells;
}

/** Re-rank the chart kinds from the result's own shape instead of a fixed default. */
function withBestChart(result: AnalysisResult): AnalysisResult {
  const ranked = pickRecommendedCharts({
    primaryKind: result.chartKind,
    chartData: result.chartData,
    chartXKey: result.chartXKey,
    chartYKey: result.chartYKey,
    chartSeriesKey: result.chartSeriesKey,
  });
  if (ranked.length === 0) return result;
  return { ...result, chartKind: ranked[0]!, compatibleCharts: ranked };
}

export function runDeterministicQuery(dataset: Dataset, question: string): AnalysisResult {
  return withBestChart(runQuery(dataset, question));
}

function runQuery(
  dataset: Dataset,
  question: string,
): AnalysisResult {
  const q = question.toLowerCase().trim();
  const id = `q-${Date.now()}`;

  if (q.includes("diabetes") && q.includes("age")) {
    const diabetic = rowsWhere(
      dataset,
      (r) => String(r.diabetes_status) === "Yes",
    );
    const ages = diabetic.map((r) => Number(r.age)).filter(Number.isFinite);
    const mean = calcMean(ages);
    const sd = calcStdDev(ages);
    const ci = mean - 1.96 * (sd / Math.sqrt(ages.length || 1));
    const ciHi = mean + 1.96 * (sd / Math.sqrt(ages.length || 1));
    return {
      id,
      question,
      headline: `Mean age among patients with diabetes: ${fmtNum(mean, 1)} years`,
      interpretation: `Descriptive cohort statistic (N=${ages.length} with diabetes_status = Yes). Mean age ${fmtNum(mean, 1)} ± ${fmtNum(sd, 1)} years; 95% CI ${fmtNum(ci, 1)}–${fmtNum(ciHi, 1)}. No inferential test applied — deterministic in-browser aggregation.`,
      kpis: kpis([
        { label: "N (diabetes)", value: String(ages.length), sub: "Yes" },
        { label: "Mean age", value: fmtNum(mean, 1), sub: "years" },
        { label: "SD", value: fmtNum(sd, 1), sub: "years" },
        { label: "Cohort N", value: String(dataset.rows.length), sub: "total" },
      ]),
      chartKind: "BAR",
      compatibleCharts: ["BAR", "LINE"],
      chartXKey: "metric",
      chartYKey: "value",
      chartData: [
        { metric: "Mean age", value: mean },
        { metric: "SD band +", value: mean + sd },
        { metric: "SD band −", value: mean - sd },
      ],
      tableColumns: ["diabetes_status", "n", "mean_age", "sd_age"],
      tableRows: [
        {
          diabetes_status: "Yes",
          n: ages.length,
          mean_age: fmtNum(mean, 1),
          sd_age: fmtNum(sd, 1),
        },
      ],
      sql: `SELECT diabetes_status, COUNT(*) AS n, AVG(age) AS mean_age, STDDEV_SAMP(age) AS sd_age\nFROM cohort\nWHERE diabetes_status = 'Yes'\nGROUP BY diabetes_status;`,
      methodology: {
        testName: "Descriptive mean (no hypothesis test)",
        testStatistic: fmtNum(mean, 2),
        degreesOfFreedom: "—",
        variableRoles: "Outcome: age; Filter: diabetes_status = Yes",
      },
    };
  }

  if (
    (q.includes("blood pressure") || q.includes("bp")) &&
    (q.includes("male") || q.includes("female") || q.includes("sex") || q.includes("gender"))
  ) {
    const maleSbp = rowsWhere(dataset, (r) => String(r.sex) === "Male").map(
      (r) => Number(r.systolic_bp),
    );
    const femaleSbp = rowsWhere(dataset, (r) => String(r.sex) === "Female").map(
      (r) => Number(r.systolic_bp),
    );
    const t = welchTTest(maleSbp, femaleSbp);
    return {
      id,
      question,
      headline: `Systolic BP differs by sex (Welch t = ${fmtNum(t.tStat, 2)}, p = ${fmtP(t.pValue)})`,
      interpretation: `Male mean SBP ${fmtNum(t.meanA, 1)} mmHg (n=${t.nA}) vs female ${fmtNum(t.meanB, 1)} mmHg (n=${t.nB}). Welch two-sample t = ${fmtNum(t.tStat, 3)}, df ≈ ${fmtNum(t.df, 1)}, two-tailed p = ${fmtP(t.pValue)} (normal CDF approximation).`,
      kpis: kpis([
        { label: "t", value: fmtNum(t.tStat, 3), sub: "Welch" },
        { label: "df", value: fmtNum(t.df, 1), sub: "approx" },
        { label: "p-value", value: fmtP(t.pValue), sub: "2-tail" },
        { label: "Δ mean SBP", value: fmtNum(t.meanA - t.meanB, 1), sub: "mmHg" },
      ]),
      chartKind: "BAR",
      compatibleCharts: ["BAR", "LINE", "SCATTER"],
      chartXKey: "sex",
      chartYKey: "mean_sbp",
      chartData: [
        { sex: "Male", mean_sbp: t.meanA, mean_dbp: calcMean(rowsWhere(dataset, (r) => String(r.sex) === "Male").map((r) => Number(r.diastolic_bp))) },
        { sex: "Female", mean_sbp: t.meanB, mean_dbp: calcMean(rowsWhere(dataset, (r) => String(r.sex) === "Female").map((r) => Number(r.diastolic_bp))) },
      ],
      tableColumns: ["sex", "n", "mean_sbp", "mean_dbp"],
      tableRows: [
        { sex: "Male", n: t.nA, mean_sbp: fmtNum(t.meanA, 1), mean_dbp: fmtNum(calcMean(rowsWhere(dataset, (r) => String(r.sex) === "Male").map((r) => Number(r.diastolic_bp))), 1) },
        { sex: "Female", n: t.nB, mean_sbp: fmtNum(t.meanB, 1), mean_dbp: fmtNum(calcMean(rowsWhere(dataset, (r) => String(r.sex) === "Female").map((r) => Number(r.diastolic_bp))), 1) },
      ],
      sql: `SELECT sex, COUNT(*) AS n, AVG(systolic_bp) AS mean_sbp, AVG(diastolic_bp) AS mean_dbp\nFROM cohort\nGROUP BY sex;`,
      methodology: {
        testName: "Welch two-sample t-test (systolic BP)",
        testStatistic: fmtNum(t.tStat, 4),
        degreesOfFreedom: fmtNum(t.df, 2),
        variableRoles: "Outcome: systolic_bp; Grouping: sex (Male vs Female)",
      },
    };
  }

  if (q.includes("cholesterol") && q.includes("treatment")) {
    const arms = [...new Set(dataset.rows.map((r) => String(r.treatment_group)))].sort();
    const groups = arms.map((label) => ({
      label,
      values: rowsWhere(dataset, (r) => String(r.treatment_group) === label).map(
        (r) => Number(r.cholesterol),
      ),
    }));
    const anova = oneWayAnova(groups);
    return {
      id,
      question,
      headline: `Cholesterol across treatment arms (one-way ANOVA F = ${fmtNum(anova.fStat, 2)}, p = ${fmtP(anova.pValue)})`,
      interpretation: `Compared total cholesterol between ${arms.length} protocol arms. F = ${fmtNum(anova.fStat, 3)} (df between = ${anova.dfBetween}, within = ${anova.dfWithin}), p = ${fmtP(anova.pValue)} via normal approximation on √F.`,
      kpis: kpis([
        { label: "F", value: fmtNum(anova.fStat, 3), sub: "ANOVA" },
        { label: "df (between)", value: String(anova.dfBetween), sub: "arms−1" },
        { label: "p-value", value: fmtP(anova.pValue), sub: "2-tail approx" },
        { label: "Arms", value: String(arms.length), sub: "treatment" },
      ]),
      chartKind: "BAR",
      compatibleCharts: ["BAR", "LINE", "PIE"],
      chartXKey: "arm",
      chartYKey: "mean_chol",
      chartData: anova.groupMeans.map((g) => ({
        arm: g.group,
        mean_chol: g.mean,
        n: g.n,
      })),
      tableColumns: ["treatment_group", "n", "mean_cholesterol", "sd"],
      tableRows: groups.map((g) => ({
        treatment_group: g.label,
        n: g.values.length,
        mean_cholesterol: fmtNum(calcMean(g.values), 1),
        sd: fmtNum(calcStdDev(g.values), 1),
      })),
      sql: `SELECT treatment_group, COUNT(*) AS n, AVG(cholesterol) AS mean_cholesterol\nFROM cohort\nGROUP BY treatment_group;`,
      methodology: {
        testName: "One-way ANOVA (cholesterol ~ treatment_group)",
        testStatistic: fmtNum(anova.fStat, 4),
        degreesOfFreedom: `${anova.dfBetween}, ${anova.dfWithin}`,
        variableRoles: "Outcome: cholesterol; Factor: treatment_group",
      },
    };
  }

  if (q.includes("bmi") && (q.includes("age") || q.includes("distribution"))) {
    const deciles = new Map<string, number[]>();
    for (const row of dataset.rows) {
      const bin = ageDecile(Number(row.age));
      if (!deciles.has(bin)) deciles.set(bin, []);
      deciles.get(bin)!.push(Number(row.bmi));
    }
    const tableRows = [...deciles.entries()]
      .sort((a, b) => parseInt(a[0], 10) - parseInt(b[0], 10))
      .map(([bin, vals]) => ({
        age_group: bin,
        n: vals.length,
        mean_bmi: fmtNum(calcMean(vals), 1),
        sd_bmi: fmtNum(calcStdDev(vals), 1),
      }));
    const chartData = tableRows.map((r) => ({
      age_group: r.age_group,
      mean_bmi: Number(r.mean_bmi),
    }));
    return {
      id,
      question,
      headline: "BMI distribution stratified by age decile",
      interpretation: `Deterministic stratified means of BMI across age deciles (Stage 2 hypertension rule not applied). Inspect bar chart for monotonic adiposity trends across older deciles.`,
      kpis: kpis([
        { label: "Strata", value: String(tableRows.length), sub: "age deciles" },
        { label: "Overall mean BMI", value: fmtNum(calcMean(numCol(dataset, "bmi")), 1), sub: "kg/m²" },
        { label: "Overall SD", value: fmtNum(calcStdDev(numCol(dataset, "bmi")), 1), sub: "kg/m²" },
        { label: "Cohort N", value: String(dataset.rows.length), sub: "records" },
      ]),
      chartKind: "BAR",
      compatibleCharts: ["BAR", "LINE", "SCATTER"],
      chartXKey: "age_group",
      chartYKey: "mean_bmi",
      chartData,
      tableColumns: ["age_group", "n", "mean_bmi", "sd_bmi"],
      tableRows,
      sql: `SELECT FLOOR(age/10)*10 AS age_decile, COUNT(*) AS n, AVG(bmi) AS mean_bmi\nFROM cohort\nGROUP BY age_decile\nORDER BY age_decile;`,
      methodology: {
        testName: "Stratified descriptive means (no global test)",
        testStatistic: "—",
        degreesOfFreedom: "—",
        variableRoles: "Outcome: bmi; Stratifier: age decile",
      },
    };
  }

  if (q.includes("hypertension") || q.includes("associated")) {
    const continuousVars = [
      "age",
      "bmi",
      "cholesterol",
      "hba1c",
      "systolic_bp",
      "diastolic_bp",
    ];
    const ht: number[] = dataset.rows.map((r) => (isHypertensive(r) ? 1 : 0));
    const correlations = continuousVars
      .map((v) => {
        const x = dataset.rows.map((r) => Number(r[v]));
        const pr = pearsonCorrelation(x, ht);
        return { variable: v, r: pr.r, p: pr.pValue };
      })
      .sort((a, b) => Math.abs(b.r) - Math.abs(a.r));
    const top = correlations[0]!;
    return {
      id,
      question,
      headline: `Strongest Pearson association with hypertension: ${top.variable} (r = ${fmtNum(top.r, 3)}, p = ${fmtP(top.p)})`,
      interpretation: `Hypertension defined as SBP ≥140 or DBP ≥90 mmHg. Ranked |r| against binary indicator. Top correlate ${top.variable}: r = ${fmtNum(top.r, 3)}, p = ${fmtP(top.p)} (t approximation).`,
      kpis: kpis([
        { label: "Top |r|", value: fmtNum(Math.abs(top.r), 3), sub: top.variable },
        { label: "p-value", value: fmtP(top.p), sub: "2-tail" },
        { label: "HTN prevalence", value: fmtNum((ht.reduce((a, b) => a + b, 0) / ht.length) * 100, 1), sub: "%" },
        { label: "Vars scanned", value: String(continuousVars.length), sub: "continuous" },
      ]),
      chartKind: "BAR",
      compatibleCharts: ["BAR", "SCATTER", "LINE"],
      chartXKey: "variable",
      chartYKey: "abs_r",
      chartData: correlations.map((c) => ({
        variable: c.variable,
        abs_r: Math.abs(c.r),
        r: c.r,
      })),
      tableColumns: ["variable", "pearson_r", "p_value"],
      tableRows: correlations.map((c) => ({
        variable: c.variable,
        pearson_r: fmtNum(c.r, 3),
        p_value: fmtP(c.p),
      })),
      sql: `-- Hypertension indicator computed per row\nSELECT variable, CORR(value, htn_flag) AS pearson_r\nFROM unpivot(cohort)\nGROUP BY variable;`,
      methodology: {
        testName: "Pearson correlation with binary hypertension flag",
        testStatistic: fmtNum(top.r, 4),
        degreesOfFreedom: String(dataset.rows.length - 2),
        variableRoles: "Outcome: hypertension (SBP/DBP threshold); Predictors: continuous vitals/labs",
      },
    };
  }

  return fallbackQuery(dataset, question, id);
}

function fallbackQuery(dataset: Dataset, question: string, id: string): AnalysisResult {
  const ages = numCol(dataset, "age");
  const mean = calcMean(ages);
  const sd = calcStdDev(ages);
  return {
    id,
    question,
    headline: "Cohort descriptive snapshot (unmatched query pattern)",
    interpretation: `No specialized parser branch matched. Showing deterministic cohort age summary. Try a suggested clinical prompt. Mean age ${fmtNum(mean, 1)} ± ${fmtNum(sd, 1)} years across N=${dataset.rows.length}.`,
    kpis: kpis([
      { label: "Mean age", value: fmtNum(mean, 1), sub: "years" },
      { label: "SD age", value: fmtNum(sd, 1), sub: "years" },
      { label: "Variables", value: String(dataset.columns.length), sub: "columns" },
      { label: "Records", value: String(dataset.rows.length), sub: "N" },
    ]),
    chartKind: "BAR",
    compatibleCharts: ["BAR", "LINE"],
    chartXKey: "metric",
    chartYKey: "value",
    chartData: [{ metric: "Mean age", value: mean }],
    tableColumns: ["metric", "value"],
    tableRows: [{ metric: "mean_age", value: fmtNum(mean, 2) }],
    sql: `SELECT AVG(age) AS mean_age, STDDEV_SAMP(age) AS sd_age FROM cohort;`,
    methodology: {
      testName: "Descriptive fallback",
      testStatistic: fmtNum(mean, 2),
      degreesOfFreedom: "—",
      variableRoles: "Outcome: age (default)",
    },
  };
}

export function pickChartKind(
  result: Pick<AnalysisResult, "compatibleCharts" | "chartKind">,
  selected: ChartKind,
): ChartKind {
  if (result.compatibleCharts.includes(selected)) return selected;
  return result.chartKind;
}
