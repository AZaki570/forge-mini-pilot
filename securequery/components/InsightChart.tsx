"use client";

import dynamic from "next/dynamic";
import type { EChartsOption } from "echarts";

const ReactECharts = dynamic(() => import("echarts-for-react"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[13px] text-[#6b6875]">
      Loading chart…
    </div>
  ),
});

export function InsightChart({
  option,
  height,
  label,
}: {
  option: EChartsOption;
  height: number;
  label: string;
}) {
  return (
    <div role="img" aria-label={label} style={{ height }}>
      <ReactECharts
        option={option}
        notMerge
        opts={{ renderer: "canvas" }}
        style={{ width: "100%", height: "100%" }}
      />
    </div>
  );
}
