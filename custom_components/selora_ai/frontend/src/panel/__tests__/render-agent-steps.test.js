import { describe, expect, it, vi } from "vitest";

import { renderAgentSteps } from "../render-agent-steps.js";

function ser(value) {
  if (value == null || typeof value === "boolean") return "";
  if (typeof value === "string" || typeof value === "number")
    return String(value);
  if (typeof value === "function") return "[fn]";
  if (Array.isArray(value)) return value.map(ser).join("");
  // A directive (keyed): render what it wraps, not its key.
  if (value._$litDirective$) return ser(value.values.at(-1));
  if (value.strings) {
    let out = "";
    for (let i = 0; i < value.strings.length; i++) {
      out += value.strings[i];
      if (i < value.values.length) out += ser(value.values[i]);
    }
    return out;
  }
  return "[obj]";
}

function findClick(value) {
  if (!value || !value.strings) return null;
  for (let i = 0; i < value.values.length; i++) {
    if (value.strings[i].endsWith("@click=")) return value.values[i];
    const nested = findClick(value.values[i]);
    if (nested) return nested;
  }
  return null;
}

const host = () => ({
  _tn: (key, count) => `${count} steps`,
  requestUpdate: vi.fn(),
});

const step = (id, label, status = "done") => ({
  id,
  kind: "tool",
  label,
  status,
});

const READS = [
  step("1", "List dashboards"),
  step("2", "Get dashboard"),
  step("3", "Get dashboard card"),
  step("4", "Search entities"),
];

describe("renderAgentSteps", () => {
  it("shows only the current step while the reply has no words yet", () => {
    const out = ser(
      renderAgentSteps(host(), {
        _streaming: true,
        content: "",
        steps: READS,
      }),
    );
    expect(out).toContain("Search entities");
    expect(out).not.toContain("List dashboards");
    expect(out).not.toContain("agent-steps-summary");
  });

  it("names a repeated step when it comes round again", () => {
    const out = ser(
      renderAgentSteps(host(), {
        _streaming: true,
        content: "",
        steps: [
          step("1", "Get dashboard"),
          step("2", "Search entities"),
          step("3", "Get dashboard"),
        ],
      }),
    );
    expect(out).toMatch(/agent-steps-live-in[^>]*>Get dashboard</);
  });

  it("prefers the running step over a later finished one", () => {
    const out = ser(
      renderAgentSteps(host(), {
        _streaming: true,
        content: "",
        steps: [step("1", "Get dashboard", "active"), step("2", "Validate")],
      }),
    );
    expect(out).toContain("agent-steps-live-in");
    expect(out).toContain(">Get dashboard<");
  });

  it("wipes out the previous step as the next one comes in", () => {
    const msg = { _streaming: true, content: "", steps: READS.slice(0, 1) };
    const first = ser(renderAgentSteps(host(), msg));
    expect(first).not.toContain("agent-steps-live-out");
    msg.steps = READS.slice(0, 2);
    const second = ser(renderAgentSteps(host(), msg));
    expect(second).toMatch(/agent-steps-live-out[^>]*>List dashboards</);
    expect(second).toMatch(/agent-steps-live-in after-out[^>]*>Get dashboard</);
    // A re-render with nothing new keeps the same pair, so no animation
    // replays.
    expect(ser(renderAgentSteps(host(), msg))).toBe(second);
  });

  it("folds the steps behind a count once the reply is written", () => {
    const out = ser(
      renderAgentSteps(host(), { content: "Yes.", steps: READS }),
    );
    expect(out).toContain("4 steps");
    expect(out).not.toContain("Search entities");
  });

  it("keeps the current step while words stream in", () => {
    const out = ser(
      renderAgentSteps(host(), {
        _streaming: true,
        content: "Let me check",
        steps: READS,
      }),
    );
    expect(out).toMatch(/agent-steps-live-in[^>]*>Search entities</);
    expect(out).not.toContain("agent-steps-summary");
  });

  it("counts a repeated read once", () => {
    const out = ser(
      renderAgentSteps(host(), {
        content: "Done.",
        steps: [...READS, step("5", "Get dashboard")],
      }),
    );
    expect(out).toContain("4 steps");
  });

  it("expands and collapses on a click", () => {
    const h = host();
    const msg = { content: "Yes.", steps: READS };
    findClick(renderAgentSteps(h, msg))();
    expect(msg._stepsOpen).toBe(true);
    expect(h.requestUpdate).toHaveBeenCalled();
    const open = ser(renderAgentSteps(h, msg));
    expect(open).toContain("4 steps");
    expect(open).toContain("Search entities");
    findClick(renderAgentSteps(h, msg))();
    expect(msg._stepsOpen).toBe(false);
  });

  it("folds only once the turn has finished", () => {
    const msg = {
      _streaming: true,
      content: "Let me check",
      steps: [...READS, step("5", "Update dashboard card", "active")],
    };
    const live = ser(renderAgentSteps(host(), msg));
    expect(live).toMatch(/agent-steps-live-in[^>]*>Update dashboard card</);
    expect(live).not.toContain("5 steps");
    msg._streaming = false;
    msg.steps = [...READS, step("5", "Update dashboard card")];
    expect(ser(renderAgentSteps(host(), msg))).toContain("5 steps");
  });

  it("tints the summary when a step warned", () => {
    const out = ser(
      renderAgentSteps(host(), {
        content: "Saved.",
        steps: [...READS, step("5", "Validate", "warn")],
      }),
    );
    expect(out).toContain("mdi:alert-circle-outline");
    expect(out).toContain("var(--warning-color");
  });

  it("renders nothing without steps", () => {
    expect(renderAgentSteps(host(), { content: "Hi" })).toBe("");
  });
});
