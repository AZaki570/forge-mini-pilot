import { describe, expect, it } from "vitest";
import { friendlyAgentStatus, pipelineStepIndex } from "./agentProgressUi";

describe("friendlyAgentStatus", () => {
  it("maps workflow start to conversational copy", () => {
    expect(friendlyAgentStatus("WORKFLOW START", "start")).toMatch(/question/i);
  });

  it("maps generate start with attempt", () => {
    expect(
      friendlyAgentStatus("GENERATE START | attempt=2", "generate"),
    ).toMatch(/attempt 2/i);
  });

  it("maps verify success", () => {
    expect(
      friendlyAgentStatus("VERIFY | valid=True | stage=syntax", "verify"),
    ).toMatch(/validated/i);
  });
});

describe("pipelineStepIndex", () => {
  it("orders phases", () => {
    expect(pipelineStepIndex("generate")).toBe(0);
    expect(pipelineStepIndex("verify")).toBe(1);
    expect(pipelineStepIndex("execute")).toBe(2);
    expect(pipelineStepIndex("visualizing")).toBe(3);
    expect(pipelineStepIndex("finalize")).toBe(3);
  });
});
