import { describe, expect, it, vi } from "vitest";

import {
  renderDashboardPreview,
  renderOwnedDashboardOutcome,
} from "../recipe-dashboard-preview.js";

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

const PICTURE = "data:image/png;base64,iVBORw0KGgo=";

function host(preview = PICTURE) {
  return {
    _recipeWizardDetail: {
      manifest: {
        owned_dashboard: { url_path: "packers-fan", title: "Packers Fan" },
      },
      preview,
    },
    _t: (_key, fallback) => fallback,
  };
}

describe("renderDashboardPreview", () => {
  it("shows a theme recipe's own picture, without a link", () => {
    const theme = {
      _recipeWizardDetail: {
        manifest: { title: "Selora Glass" },
        preview: PICTURE,
      },
      _t: (_key, fallback) => fallback,
    };
    const picture = renderDashboardPreview(theme, "", vi.fn());
    expect(flatten(picture)).toContain(PICTURE);
    expect(flatten(picture)).toContain("Selora Glass");
    expect(handlers(picture)).toHaveLength(0);
  });

  it("shows the picture on the overview", () => {
    const text = flatten(renderDashboardPreview(host()));
    expect(text).toContain(PICTURE);
    expect(text).toContain("The Packers Fan dashboard");
  });

  it("opens the installed dashboard from its picture", () => {
    const open = vi.fn();
    const picture = renderDashboardPreview(host(), "packers-fan", open);
    expect(flatten(picture)).toContain(PICTURE);
    const presses = handlers(picture);
    expect(presses).toHaveLength(1);
    presses[0]();
    expect(open).toHaveBeenCalledWith("/packers-fan");
  });

  it("shows nothing without a picture", () => {
    expect(renderDashboardPreview(host(null))).toBe("");
  });
});

describe("renderOwnedDashboardOutcome", () => {
  it("opens the dashboard from its picture and from the button", () => {
    const open = vi.fn();
    const card = renderOwnedDashboardOutcome(host(), "packers-fan", open);
    const text = flatten(card);
    expect(text).toContain(PICTURE);
    expect(text).toContain("Your Packers Fan dashboard is ready.");
    const presses = handlers(card);
    expect(presses).toHaveLength(2);
    presses.forEach((press) => press());
    expect(open).toHaveBeenCalledTimes(2);
    expect(open).toHaveBeenCalledWith("/packers-fan");
  });

  it("keeps the button when the recipe ships no picture", () => {
    const open = vi.fn();
    const card = renderOwnedDashboardOutcome(host(null), "packers-fan", open);
    expect(flatten(card)).not.toContain("data:image");
    const presses = handlers(card);
    expect(presses).toHaveLength(1);
    presses[0]();
    expect(open).toHaveBeenCalledWith("/packers-fan");
  });
});
