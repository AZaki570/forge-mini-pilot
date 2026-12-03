import { Check, Cloud, FileText, LockKeyhole, Upload } from "lucide-react";
import type { TourPreview as TourPreviewKind } from "@/lib/tourSteps";

const shell = "overflow-hidden rounded-lg border border-[#ded9e7] bg-white shadow-[0_2px_8px_rgba(28,26,34,0.06)]";
const label = "text-[10px] font-semibold uppercase tracking-[0.12em] text-[#777381]";

/** Static sample screens for the guided tour. Nothing in this component reads or changes app data. */
export function TourPreview({ kind }: { kind: TourPreviewKind }) {
  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className={label}>Screen preview</span>
        <span className="inline-flex items-center gap-1 rounded-full bg-[#f1ecf8] px-2 py-0.5 text-[10px] font-semibold text-[#4e2a84]">
          <LockKeyhole className="h-3 w-3" aria-hidden /> Mock only
        </span>
      </div>
      <div className={`${shell} text-[#1c1a22]`} role="group" aria-label="Illustrative mock screen">
        {kind === "model" && <ModelPreview />}
        {kind === "import" && <ImportPreview />}
        {kind === "checks" && <ChecksPreview />}
        {kind === "datasets" && <DatasetsPreview />}
        {kind === "insights" && <InsightsPreview />}
        {kind === "dictionary" && <DictionaryPreview />}
        {kind === "other-views" && <OtherViewsPreview />}
        {kind === "ask" && <AskPreview />}
        {kind === "answer" && <AnswerPreview />}
        {kind === "inspector" && <InspectorPreview />}
      </div>
      <p className="text-[12px] leading-snug text-[#6b6875]">Example only. The tour does not upload files or run a query.</p>
    </div>
  );
}

function PreviewHeading({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="border-b border-[#eeebf3] px-3.5 py-2.5">
      <p className="text-[12px] font-semibold">{title}</p>
      <p className="mt-0.5 text-[10.5px] text-[#777381]">{detail}</p>
    </div>
  );
}

function ModelPreview() {
  return (
    <>
      <PreviewHeading title="AI model" detail="Azure OpenAI is the only supported model" />
      <div className="space-y-2.5 p-3">
        <div className="flex items-start gap-2.5 rounded-md border-2 border-[#4e2a84] bg-[#f4f0fa] p-3">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-white text-[#4e2a84]">
            <Cloud className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[13px] font-semibold">Azure OpenAI</p>
            <p className="mt-1 text-[12px] leading-relaxed text-[#55525e]">
              Uses the Azure deployment configured for the SecureQuery agent API.
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-white px-2 py-1 text-[12px] font-medium text-[#3d3a45]">Selected</span>
        </div>
        <div className="flex items-start gap-2 rounded-md border border-[#bbf7d0] bg-[#f0fdf4] px-3 py-2.5 text-[12px] leading-relaxed text-[#166534]">
          <Check className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2.5} aria-hidden />
          <span><strong>Connected</strong> means the model is ready for questions.</span>
        </div>
        <p className="text-[12px] leading-relaxed text-[#55525e]">
          The connection test sends a short check without cohort records.
        </p>
      </div>
    </>
  );
}

function ImportPreview() {
  return (
    <>
      <PreviewHeading title="Mount cohort + data dictionary" detail="Both files describe one dataset together" />
      <div className="grid gap-2 p-3 sm:grid-cols-2">
        {[
          ["Cohort CSV", "icu_cohort.csv", "Patient and visit records"],
          ["Data dictionary CSV", "column_definitions.csv", "Names, meaning, units, and level"],
        ].map(([title, file, detail]) => (
          <div key={title} className="rounded-md border border-dashed border-[#c9b8e6] bg-[#faf8fd] p-2.5">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold text-[#4e2a84]"><FileText className="h-3 w-3" aria-hidden />{title}</p>
            <p className="mt-1 truncate text-[11px] font-medium">{file}</p>
            <p className="mt-0.5 text-[10px] text-[#777381]">{detail}</p>
          </div>
        ))}
      </div>
      <div className="flex items-center justify-between border-t border-[#eeebf3] px-3 py-2">
        <span className="text-[10px] text-[#777381]">Example only</span>
        <button type="button" disabled className="inline-flex items-center gap-1 rounded-md bg-[#d8d4df] px-2.5 py-1 text-[10px] font-semibold text-white" title="Disabled in the tour">
          <Upload className="h-3 w-3" aria-hidden /> Mount dataset
        </button>
      </div>
    </>
  );
}

function ChecksPreview() {
  return (
    <>
      <PreviewHeading title="Review suggested checks" detail="Choose which proposed changes to accept" />
      <div className="space-y-2 p-3">
        {[
          ["age_years", "One value is outside the expected range", "Set to missing"],
          ["diagnosis", "Two labels look like the same category", "Combine values"],
        ].map(([column, issue, action]) => (
          <div key={column} className="flex items-start gap-2 rounded-md border border-[#eeebf3] p-2">
            <span aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded border border-[#b9b5c4] bg-white" />
            <span className="min-w-0 flex-1">
              <span className="font-mono text-[10px] font-semibold text-[#4e2a84]">{column}</span>
              <span className="ml-1 text-[10.5px] text-[#4d4a55]">{issue}</span>
            </span>
            <span className="shrink-0 rounded bg-[#f7f6fa] px-1.5 py-0.5 text-[9px] text-[#6b6875]">{action}</span>
          </div>
        ))}
      </div>
      <div className="border-t border-[#eeebf3] px-3 py-2 text-[10px] text-[#777381]">No changes selected · review before mounting</div>
    </>
  );
}

function DatasetsPreview() {
  return (
    <>
      <PreviewHeading title="Mounted datasets" detail="Choose one cohort to use throughout the app" />
      <div className="p-3">
        <div className="rounded-md border-2 border-[#4e2a84] bg-white p-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold">icu_cohort.csv</span>
            <span className="rounded-full bg-[#f1ecf8] px-1.5 py-0.5 text-[9px] font-semibold text-[#4e2a84]">Active · example</span>
          </div>
          <p className="mt-1 text-[9px] text-[#777381]">1,680 rows · 18 variables · 240 patients</p>
          <div className="mt-2 grid grid-cols-3 gap-1 border-t border-[#eeebf3] pt-2 text-[8px] text-[#6b6875]">
            <span className="font-mono">patient_id</span><span className="font-mono">icu_day</span><span className="font-mono">age_years</span>
            <span>PT-001</span><span>1</span><span>67</span>
          </div>
        </div>
        <p className="mt-2 text-[9px] text-[#777381]">Example preview only · this cohort is not mounted</p>
      </div>
    </>
  );
}

function InsightsPreview() {
  const bars = [72, 49, 34, 19];
  return (
    <>
      <PreviewHeading title="Dataset Insights" detail="A quick overview before you ask" />
      <div className="grid grid-cols-3 gap-1.5 p-2.5 pb-1.5">
        {[["Patients", "240"], ["ICU days", "1,680"], ["Variables", "18"]].map(([name, value]) => (
          <div key={name} className="rounded-md bg-[#f7f6fa] px-2 py-1.5">
            <p className="text-[9px] text-[#777381]">{name}</p><p className="text-[13px] font-semibold tabular-nums">{value}</p>
          </div>
        ))}
      </div>
      <div className="grid gap-2 p-2.5 pt-1 sm:grid-cols-2">
        <div className="rounded-md border border-[#eeebf3] p-2">
          <p className="mb-1.5 text-[10px] font-semibold">Missing values</p>
          {[ ["bmi", 72], ["race", 49], ["sofa", 34] ].map(([name, width]) => (
            <div key={name} className="mb-1 flex items-center gap-1.5 text-[9px] text-[#6b6875]">
              <span className="w-7">{name}</span><span className="h-1.5 flex-1 rounded-full bg-[#f0eef4]"><span className="block h-full rounded-full bg-[#8b6ab1]" style={{ width: `${width}%` }} /></span>
            </div>
          ))}
        </div>
        <div className="rounded-md border border-[#eeebf3] p-2">
          <p className="mb-1.5 text-[10px] font-semibold">Stay length distribution</p>
          <div className="flex h-12 items-end gap-1 border-b border-l border-[#e6e4eb] px-1">
            {bars.map((height, i) => <span key={i} className="flex-1 rounded-t-sm bg-[#8b6ab1]" style={{ height: `${height}%` }} />)}
          </div>
          <p className="mt-1 text-right text-[8px] text-[#777381]">Synthetic example</p>
        </div>
      </div>
    </>
  );
}

function DictionaryPreview() {
  return (
    <>
      <PreviewHeading title="Variable Dictionary" detail="Definitions and profiles help explain each column" />
      <div className="grid grid-cols-[0.85fr_1.4fr] divide-x divide-[#eeebf3]">
        <div className="space-y-1 p-2">
          {["age_years", "sex", "admission_sofa_score"].map((name, index) => (
            <div key={name} className={`rounded px-1.5 py-1 font-mono text-[9px] ${index === 2 ? "bg-[#f1ecf8] font-semibold text-[#4e2a84]" : "text-[#514e59]"}`}>{name}</div>
          ))}
        </div>
        <div className="p-2.5">
          <p className="font-mono text-[11px] font-semibold text-[#4e2a84]">admission_sofa_score</p>
          <p className="mt-1 text-[10px] leading-snug text-[#4d4a55]">Severity score recorded when the patient enters the ICU.</p>
          <div className="mt-2 flex flex-wrap gap-1">
            {["Continuous", "Points", "Per ICU stay"].map((tag) => <span key={tag} className="rounded bg-[#f7f6fa] px-1.5 py-0.5 text-[9px] text-[#6b6875]">{tag}</span>)}
          </div>
          <div className="mt-2 rounded-md border border-[#eeebf3] bg-[#fcfbfd] px-2 py-1.5 text-[9px] text-[#777381]">Profile preview · median <strong className="text-[#3d3a45]">5</strong> · 12 missing</div>
        </div>
      </div>
    </>
  );
}

function OtherViewsPreview() {
  const cards = [
    ["Patient Lookup", "View one patient’s fixed details and day-by-day measurements."],
    ["SQL Sandbox", "Run a custom read-only query; Python is available when enabled."],
    ["FAQ", "Learn about privacy, data checks, and chart options."],
  ];
  return (
    <>
      <PreviewHeading title="More ways to explore" detail="Choose a page from the left navigation" />
      <div className="space-y-1.5 p-2.5">
        {cards.map(([title, detail], i) => (
          <div key={title} className="flex items-center gap-2 rounded-md border border-[#eeebf3] px-2 py-1.5">
            <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-[#f1ecf8] text-[9px] font-bold text-[#4e2a84]">{i + 1}</span>
            <span><span className="block text-[10px] font-semibold">{title}</span><span className="block text-[9px] text-[#777381]">{detail}</span></span>
          </div>
        ))}
      </div>
    </>
  );
}

function AskPreview() {
  return (
    <>
      <PreviewHeading title="Analysis Workspace" detail="Ask about the active cohort" />
      <div className="space-y-2 p-3">
        <p className="ml-auto max-w-[90%] rounded-lg rounded-br-sm bg-[#4e2a84] px-2.5 py-2 text-[10px] leading-snug text-white">What is the average ICU stay by diagnosis?</p>
        <div className="rounded-lg border border-[#eeebf3] bg-[#faf9fc] px-2.5 py-2 text-[10px] text-[#777381]">A checked answer and its SQL will appear here.</div>
        <div className="flex items-center gap-2 rounded-lg border border-[#d4d0dd] px-2 py-1.5">
          <span className="flex-1 text-[10px] text-[#9a97a3]">Example question · not submitted</span>
          <button type="button" disabled className="h-5 w-5 rounded bg-[#d8d4df] text-[10px] font-bold text-white" aria-label="Disabled sample send button">↑</button>
        </div>
      </div>
    </>
  );
}

function AnswerPreview() {
  return (
    <>
      <PreviewHeading title="Example answer" detail="Made-up figures, shown to explain the layout" />
      <div className="space-y-2.5 p-3">
        <span className="inline-flex items-center gap-1 rounded-full border border-[#bbf7d0] bg-[#f0fdf4] px-2 py-0.5 text-[9px] font-medium text-[#166534]"><Check className="h-2.5 w-2.5" strokeWidth={3} aria-hidden /> Example: two methods agree</span>
        <p className="text-[11px] font-semibold">Average ICU stay by diagnosis</p>
        <div className="overflow-hidden rounded-md border border-[#e6e4eb]">
          <table className="w-full text-left text-[9px]">
            <thead className="bg-[#f7f6fa] text-[#6b6875]"><tr><th className="px-2 py-1 font-semibold">Diagnosis</th><th className="px-2 py-1 text-right font-semibold">Mean stay</th></tr></thead>
            <tbody>{[["Respiratory", "5.8 days"], ["Sepsis", "8.1 days"]].map(([name, value]) => <tr key={name} className="border-t border-[#eeebf3]"><td className="px-2 py-1">{name}</td><td className="px-2 py-1 text-right tabular-nums">{value}</td></tr>)}</tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function InspectorPreview() {
  return (
    <>
      <PreviewHeading title="Verification Inspector" detail="Switch views to see how an answer was produced" />
      <div className="flex gap-0 border-b border-[#eeebf3] px-2">
        {[["Chart", false], ["Data Table", false], ["SQL Query", true], ["Methodology", false]].map(([name, active]) => (
          <span key={String(name)} className={`border-b-2 px-1.5 py-1.5 text-[9px] ${active ? "border-[#4e2a84] font-semibold text-[#4e2a84]" : "border-transparent text-[#777381]"}`}>{name}</span>
        ))}
      </div>
      <div className="space-y-2 p-3">
        <div className="rounded-md bg-[#24212b] p-2.5 font-mono text-[9px] leading-relaxed text-[#f4effa]">
          <div><span className="text-[#c6a9ec]">SELECT</span> diagnosis, <span className="text-[#c6a9ec]">AVG</span>(stay_days)</div>
          <div><span className="text-[#c6a9ec]">FROM</span> patients</div>
          <div><span className="text-[#c6a9ec]">GROUP BY</span> diagnosis;</div>
        </div>
        <p className="text-[9px] text-[#777381]">Example SQL only · the real query is available after a real analysis.</p>
      </div>
    </>
  );
}
