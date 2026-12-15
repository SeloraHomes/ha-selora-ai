import { describe, expect, it } from "vitest";

import {
  nextWizardStep,
  prevWizardStep,
  visibleWizardSteps,
} from "../wizard-steps.js";

const flags = (settings, match = true) => ({
  settings: { has: settings, ok: true },
  match: { has: match, ok: true },
});

describe("a recipe with nothing to set", () => {
  it("goes from Overview straight to Match, and back", () => {
    expect(nextWizardStep(1, flags(false))).toBe(3);
    expect(prevWizardStep(3, flags(false))).toBe(1);
  });

  it("still stops on Settings when its inputs block", () => {
    const blocked = {
      settings: { has: false, ok: false },
      match: flags(false).match,
    };
    expect(nextWizardStep(1, blocked)).toBe(2);
  });

  it("skips Match too when there is nothing to match", () => {
    expect(nextWizardStep(1, flags(false, false))).toBe(4);
    expect(prevWizardStep(4, flags(false, false))).toBe(1);
  });

  it("drops Settings from the numbered steps", () => {
    expect(visibleWizardSteps(3, false)).toEqual([3, 4, 5]);
    expect(visibleWizardSteps(2, false)).toEqual([2, 3, 4, 5]);
  });
});

describe("a recipe with settings", () => {
  it("keeps every step", () => {
    expect(nextWizardStep(1, flags(true))).toBe(2);
    expect(prevWizardStep(3, flags(true))).toBe(2);
    expect(visibleWizardSteps(1, true)).toEqual([2, 3, 4, 5]);
  });
});
