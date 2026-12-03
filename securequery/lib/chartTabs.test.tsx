import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { describe, expect, it } from "vitest";
import { ChartTabs } from "@/components/ChartTabs";
import { nextTab, tabLabel, tabNames } from "./chartTabs";

describe("nextTab", () => {
  it("moves with the arrow keys and wraps at both ends", () => {
    expect(nextTab(0, "ArrowRight", 3)).toBe(1);
    expect(nextTab(2, "ArrowRight", 3)).toBe(0);
    expect(nextTab(0, "ArrowLeft", 3)).toBe(2);
    expect(nextTab(1, "Home", 3)).toBe(0);
    expect(nextTab(1, "End", 3)).toBe(2);
  });
  it("ignores other keys and an empty strip", () => {
    expect(nextTab(0, "Enter", 3)).toBeNull();
    expect(nextTab(0, "ArrowRight", 0)).toBeNull();
  });
});

describe("tabLabel", () => {
  it("uses the chart title, else Chart N", () => {
    expect(tabLabel("  Mortality by diagnosis ", 0)).toBe("Mortality by diagnosis");
    expect(tabLabel("", 1)).toBe("Chart 2");
    expect(tabLabel(undefined, 2)).toBe("Chart 3");
  });
});

describe("ChartTabs", () => {
  const html = renderToStaticMarkup(
    createElement(ChartTabs, { labels: ["Bar chart", "Pie chart", "Heatmap"], active: 1, onSelect: () => undefined }),
  );
  it("renders an accessible tablist with one tab per chart", () => {
    expect(html).toContain('role="tablist"');
    expect((html.match(/role="tab"/g) ?? []).length).toBe(3);
    expect(html).toContain("Bar chart");
    expect(html).toContain("Pie chart");
    expect(html).toContain("Heatmap");
  });
  it("marks only the active tab as selected and focusable", () => {
    expect((html.match(/aria-selected="true"/g) ?? []).length).toBe(1);
    expect(html).toMatch(/id="chart-tab-1"[^>]*aria-selected="true"/);
    expect((html.match(/tabindex="0"/g) ?? []).length).toBe(1);
  });
});

describe("tabNames", () => {
  it("names each tab by the graph alone", () => {
    expect(tabNames([{ chartKind: "BAR" }, { chartKind: "PIE" }, { chartKind: "HEATMAP" }])).toEqual(["Bar chart", "Pie chart", "Heatmap"]);
  });
});
