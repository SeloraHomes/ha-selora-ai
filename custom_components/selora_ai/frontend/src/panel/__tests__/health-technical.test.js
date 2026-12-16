import { describe, expect, it } from "vitest";

import { agentPrompt } from "../health-agent-buttons.js";
import { renderTechnical, technicalLines } from "../health-technical.js";

const rec = {
  title: "Loop blocker is freezing Home Assistant",
  detail: "Loop blocker froze Home Assistant 6 times.",
  technical: [
    {
      label: "Integration",
      value: "loop_blocker (custom integration)",
      code: true,
    },
    {
      label: "Code running",
      value: "__init__.py:35 in _fetch_blocking",
      code: true,
    },
    { label: "Freezes in 24 h", value: "6, longest 10.2 s" },
    {
      label: "Last freeze",
      value: "2026-12-16T14:42:19.508132+00:00",
      time: true,
    },
  ],
};
const host = {
  _t: (_key, fallback) => fallback,
  hass: { locale: { language: "en-US" } },
};

describe("a Health card's technical details", () => {
  it("are collapsed under the card's text", () => {
    const tpl = renderTechnical(host, rec);
    const markup = tpl.strings.join("");
    expect(markup).toContain('<details class="audit-card-tech">');
    expect(markup).not.toContain(" open");
    expect(tpl.values).toContain("Technical details");
    const rows = tpl.values.find(Array.isArray);
    expect(rows).toHaveLength(4);
    // Code is monospace; a plain value (a count) is not.
    expect(rows[0].values[1].strings.join("")).toContain("<code>");
    expect(rows[2].values[1]).toBe("6, longest 10.2 s");
    // A timestamp reads as a local date and time, not ISO.
    const shown = rows[3].values[1];
    expect(shown).not.toContain("T14");
    expect(shown).toMatch(/Dec 16/);
  });

  it("render nothing for a card without any", () => {
    expect(renderTechnical(host, { title: "x" })).toBe("");
  });

  it("go with the prompt an AI app gets", () => {
    expect(technicalLines(rec)).toContain(
      "Code running: __init__.py:35 in _fetch_blocking",
    );
    // The AI gets the exact timestamp.
    expect(technicalLines(rec)).toContain(
      "Last freeze: 2026-12-16T14:42:19.508132+00:00",
    );
    expect(agentPrompt(rec)).toContain(
      "Code running: __init__.py:35 in _fetch_blocking",
    );
  });
});
