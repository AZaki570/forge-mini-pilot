import type { ChartChoices } from "@/lib/customChart";
import type { ChartViewSpec } from "@/lib/types";

// A switcher reads as part of the sentence, not as a form field: no box, a dotted underline and a small chevron. The
// custom chart's picker is the boxed form, so the two never look alike.
const CHEVRON =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' fill='none' stroke='%236b6875' stroke-width='1.5'%3E%3Cpath d='M1 1l4 4 4-4'/%3E%3C/svg%3E\")";
const picker =
  "cursor-pointer appearance-none rounded-sm bg-transparent bg-no-repeat py-0.5 pl-0 pr-4 text-[12.5px] font-medium text-[#3d3a45] underline decoration-[#c9b8e6] decoration-dotted underline-offset-4 hover:text-[#4e2a84]";

function Pick({
  name,
  value,
  options,
  label,
  onPick,
}: {
  name: string;
  value: string;
  options: string[];
  label: (key: string) => string;
  onPick: (key: string) => void;
}) {
  const choices = options.includes(value) ? options : [value, ...options];
  return (
    <div className="flex items-center gap-1.5">
      <dt>{name}</dt>
      <dd>
        {choices.length > 1 ? (
          <select
            aria-label={`${name}: change the column`}
            className={picker}
            style={{ backgroundImage: CHEVRON, backgroundPosition: "right 2px center" }}
            value={value}
            onChange={(e) => onPick(e.target.value)}
          >
            {choices.map((key) => (
              <option key={key} value={key}>{label(key)}</option>
            ))}
          </select>
        ) : (
          <span className="font-medium text-[#3d3a45]">{label(value)}</span>
        )}
      </dd>
    </div>
  );
}

/**
 * What the chart on show is: its title, how to read it, and which columns of the answer table it draws. The measure (and
 * the category across, or for a scatter both axes) can be switched here, so another column is one choice away without
 * building a custom chart.
 */
export function ChartSummary({
  panel,
  custom,
  label,
  choices,
  onSwap,
}: {
  panel: ChartViewSpec;
  custom: boolean;
  label: (key: string) => string;
  choices?: ChartChoices;
  onSwap?: (patch: { x?: string; y?: string }) => void;
}) {
  const live = !custom && choices && onSwap;
  const nameOf = (key: string, fallback?: string) => fallback || label(key);
  return (
    <div className="min-w-0 flex-1 basis-64 space-y-1">
      <h3 className="text-[15px] font-semibold leading-snug text-[#1c1a22]">
        {panel.chartTitle || (custom ? "Custom chart" : "Chart of the answer")}
      </h3>
      {panel.chartDescription ? (
        <p className="max-w-[60ch] text-[13px] leading-relaxed text-[#55525e]">{panel.chartDescription}</p>
      ) : null}
      <dl className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] text-[#6b6875]">
        {live && choices.across.length > 1 ? (
          <Pick name="Across" value={panel.chartXKey} options={choices.across.filter((k) => k !== panel.chartYKey || panel.chartKind !== "SCATTER")} label={label} onPick={(x) => onSwap({ x })} />
        ) : (
          <div className="flex gap-1.5">
            <dt>Across</dt>
            <dd className="font-medium text-[#3d3a45]">{nameOf(panel.chartXKey, panel.chartXLabel)}</dd>
          </div>
        )}
        {live && choices.measures.length > 1 ? (
          <Pick name="Measure" value={panel.chartYKey} options={choices.measures.filter((k) => k !== panel.chartXKey || panel.chartKind !== "SCATTER")} label={label} onPick={(y) => onSwap({ y })} />
        ) : (
          <div className="flex gap-1.5">
            <dt>Measure</dt>
            <dd className="font-medium text-[#3d3a45]">{nameOf(panel.chartYKey, panel.chartYLabel)}</dd>
          </div>
        )}
        {panel.chartSeriesKey ? (
          <div className="flex gap-1.5">
            <dt>Split by</dt>
            <dd className="font-medium text-[#3d3a45]">{label(panel.chartSeriesKey)}</dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}
