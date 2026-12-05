import { describe, expect, it, vi } from "vitest";

import { saveLlmOnEnter } from "../render-settings.js";

const host = (saving = false) => ({
  _savingLlmConfig: saving,
  _saveLlmConfig: vi.fn(),
});
const key = (overrides = {}) => ({
  key: "Enter",
  isComposing: false,
  target: { tagName: "INPUT" },
  preventDefault: vi.fn(),
  ...overrides,
});

describe("LLM settings save on Enter", () => {
  it("saves when Enter is pressed in a field", () => {
    const h = host();
    const e = key();
    saveLlmOnEnter(h, e, true);
    expect(h._saveLlmConfig).toHaveBeenCalledOnce();
    expect(e.preventDefault).toHaveBeenCalled();
  });

  it("ignores other keys, IME composition and non-fields", () => {
    for (const e of [
      key({ key: "a" }),
      key({ isComposing: true }),
      key({ target: { tagName: "SELECT" } }),
      key({ target: { tagName: "BUTTON" } }),
    ]) {
      const h = host();
      saveLlmOnEnter(h, e, true);
      expect(h._saveLlmConfig).not.toHaveBeenCalled();
    }
  });

  it("does nothing without a Save button or while saving", () => {
    const hidden = host();
    saveLlmOnEnter(hidden, key(), false);
    expect(hidden._saveLlmConfig).not.toHaveBeenCalled();
    const busy = host(true);
    saveLlmOnEnter(busy, key(), true);
    expect(busy._saveLlmConfig).not.toHaveBeenCalled();
  });
});
