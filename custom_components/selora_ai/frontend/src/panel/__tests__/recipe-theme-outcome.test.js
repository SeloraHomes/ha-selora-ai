import { describe, expect, it, vi } from "vitest";

import { renderThemeOutcome } from "../recipe-theme-outcome.js";

function flatten(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(flatten).join("");
  if (typeof node === "object" && node.strings && "values" in node) {
    let out = "";
    node.strings.forEach((s, i) => {
      out += s;
      if (i < node.values.length) out += flatten(node.values[i]);
    });
    return out;
  }
  if (typeof node === "function") return "";
  return String(node);
}

function handlers(node, out = []) {
  if (Array.isArray(node)) node.forEach((n) => handlers(n, out));
  else if (typeof node === "function") out.push(node);
  else if (node && typeof node === "object" && "values" in node) {
    handlers(node.values, out);
  }
  return out;
}

function host(selected = "default") {
  return {
    hass: { selectedTheme: { theme: selected } },
    _recipeWizardDetail: { manifest: { title: "Selora Glass" } },
    _t: (_key, fallback) => fallback,
    dispatchEvent: vi.fn(),
    requestUpdate: vi.fn(),
  };
}

describe("renderThemeOutcome", () => {
  it("shows nothing for a recipe without themes", () => {
    expect(renderThemeOutcome(host(), [], vi.fn())).toBe("");
    expect(renderThemeOutcome(host(), undefined, vi.fn())).toBe("");
  });

  it("says how to use the theme", () => {
    const text = flatten(renderThemeOutcome(host(), ["Selora Glass"], vi.fn()));
    expect(text).toContain("Selora Glass is installed.");
    expect(text).toContain("Pick it under Theme in your profile");
    expect(text).toContain("Use it on this device");
    expect(text).toContain("Open your profile");
  });

  it("uses the theme on this device the way the profile does", () => {
    const h = host();
    const [use, open] = handlers(
      renderThemeOutcome(h, ["Selora Glass"], vi.fn()),
    );
    use();
    const event = h.dispatchEvent.mock.calls[0][0];
    expect(event.type).toBe("settheme");
    expect(event.detail).toEqual({ theme: "Selora Glass" });
    expect(event.bubbles && event.composed).toBe(true);
    expect(open).toBeTypeOf("function");
  });

  it("opens the profile", () => {
    const navigate = vi.fn();
    const all = handlers(
      renderThemeOutcome(host(), ["Selora Glass"], navigate),
    );
    all.at(-1)();
    expect(navigate).toHaveBeenCalledWith("/profile/general");
  });

  it("says when the theme is already in use here", () => {
    const text = flatten(
      renderThemeOutcome(host("Selora Glass"), ["Selora Glass"], vi.fn()),
    );
    expect(text).toContain("In use on this device");
  });

  it("only leads to the profile when there are several themes", () => {
    const outcome = renderThemeOutcome(host(), ["A", "B"], vi.fn());
    expect(flatten(outcome)).not.toContain("Use it on this device");
    expect(handlers(outcome)).toHaveLength(1);
  });
});
