import { describe, expect, it } from "vitest";
import { kindForType, specForKind } from "./vizSpec";

describe("vizSpec", () => {
  it("retargets a spec without touching its axes", () => {
    const spec = { type: "bar", x_axis: "sex", y_axis: "n", color_series: "race", title: "T" };
    expect(specForKind(spec, "STACKED_BAR")).toEqual({ ...spec, type: "stacked_bar" });
    expect(specForKind(spec, "DONUT").type).toBe("pie");
    expect(spec.type).toBe("bar");
  });
  it("maps types back to kinds", () => {
    expect(kindForType("horizontal_bar")).toBe("HORIZONTAL_BAR");
    expect(kindForType("pie")).toBe("PIE");
    expect(kindForType("nope")).toBeNull();
  });
});
