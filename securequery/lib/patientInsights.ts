import {
  buildSpotlightKpis,
  type CategoricalBreakdown,
  type ContinuousSummary,
  type DatasetInsightBundle,
  type MissingnessRow,
} from "./datasetInsights";
import type { PatientView } from "./patientLevel";
import type { Dataset } from "./types";

/**
 * Rows are ICU days, so a patient-level variable (age, sex, an outcome) repeats on every day of a stay. Summarising it
 * over rows would count long stays more. For columns that are fixed within a patient, take the numbers from the
 * one-row-per-patient view instead; daily measurements stay per ICU day. Each item says which one it is.
 */
export function applyPatientLevel(
  dataset: Dataset,
  base: DatasetInsightBundle,
  perPatient: DatasetInsightBundle,
  view: PatientView,
): DatasetInsightBundle {
  const patientSummary = new Map(perPatient.continuousSummaries.map((c) => [c.variable, c]));
  const patientBreakdown = new Map(perPatient.categoricalBreakdowns.map((c) => [c.variable, c]));
  const patientMissing = new Map(perPatient.missingness.map((m) => [m.variable, m]));

  const continuousSummaries: ContinuousSummary[] = base.continuousSummaries.map((c) => {
    const patient = view.fixed.has(c.variable) ? patientSummary.get(c.variable) : undefined;
    return patient ? { ...patient, basis: "patients" } : { ...c, basis: "days" };
  });
  const categoricalBreakdowns: CategoricalBreakdown[] = base.categoricalBreakdowns.map((c) => {
    const patient = view.fixed.has(c.variable) ? patientBreakdown.get(c.variable) : undefined;
    return patient ? { ...patient, basis: "patients" } : { ...c, basis: "days" };
  });
  const missingness: MissingnessRow[] = base.missingness
    .map((m) => {
      const patient = view.fixed.has(m.variable) ? patientMissing.get(m.variable) : undefined;
      return patient ? { ...patient, basis: "patients" as const } : { ...m, basis: "days" as const };
    })
    .sort((a, b) => b.missingPct - a.missingPct);

  return {
    ...base,
    continuousSummaries,
    categoricalBreakdowns,
    missingness,
    spotlightKpis: buildSpotlightKpis(dataset, continuousSummaries, categoricalBreakdowns),
  };
}
