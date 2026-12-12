import { describe, expect, it } from "vitest";

import { renderScoreBar, syncScoreBar } from "../health-score-breakdown.js";

// A scroller whose top is at `top`, holding a score card whose bottom is at
// `cardBottom` (null: no card on the page).
function scroller(top, cardBottom) {
  const card =
    cardBottom == null
      ? null
      : { getBoundingClientRect: () => ({ bottom: cardBottom }) };
  return {
    querySelector: () => card,
    getBoundingClientRect: () => ({ top }),
  };
}

function host(extra = {}) {
  return {
    _t: (_k, fallback) => fallback,
    _auditScore: 76,
    _auditBand: "C",
    _auditBreakdown: {
      sections: [
        { check_id: "dup", title: "Duplicate automations", points: 11 },
        { check_id: "gone", title: "Not in the checklist", points: 2 },
      ],
    },
    _auditChecks: [{ check_id: "dup" }],
    ...extra,
  };
}

describe("syncScoreBar", () => {
  it("shows the bar once the score card has scrolled above the top", () => {
    const h = host();
    syncScoreBar(h, scroller(100, 300));
    expect(h._scoreBarShown).toBeFalsy();
    syncScoreBar(h, scroller(100, 90));
    expect(h._scoreBarShown).toBe(true);
    syncScoreBar(h, scroller(100, 200));
    expect(h._scoreBarShown).toBe(false);
  });

  it("keeps it hidden on a page without a score card", () => {
    const h = host({ _scoreBarShown: true });
    syncScoreBar(h, scroller(100, null));
    expect(h._scoreBarShown).toBe(false);
  });
});

describe("renderScoreBar", () => {
  it("renders nothing when no penalty has a check to jump to", () => {
    expect(renderScoreBar(host({ _auditChecks: [] }))).toBe("");
  });

  it("renders when a penalty links to a check", () => {
    expect(renderScoreBar(host())).not.toBe("");
  });
});
