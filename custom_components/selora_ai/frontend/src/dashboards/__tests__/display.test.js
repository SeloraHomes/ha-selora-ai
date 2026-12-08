import { describe, expect, it } from "vitest";

import {
  dashboardOf,
  escapeLeaves,
  fontUrls,
  isEditing,
  recipeLink,
  returnTarget,
  wantsFullscreen,
} from "../display.js";

const PACKERS = {
  fullscreen: true,
  keep_awake: true,
  return_after: 5,
  fonts: ["barlow-condensed", "bebas-neue"],
};
const MINUTE = 60_000;

describe("dashboardOf", () => {
  it("is the path's first segment", () => {
    expect(dashboardOf("/packers-fan/lambeau")).toBe("packers-fan");
    expect(dashboardOf("/packers-fan")).toBe("packers-fan");
    expect(dashboardOf("/")).toBe("");
  });
});

describe("wantsFullscreen", () => {
  const free = { editing: false, left: false };

  it("hides the chrome on a dashboard that asks", () => {
    expect(wantsFullscreen(PACKERS, free)).toBe(true);
    expect(wantsFullscreen({ fonts: ["inter"] }, free)).toBe(false);
    expect(wantsFullscreen(null, free)).toBe(false);
  });

  it("stays out of the way while the dashboard is edited", () => {
    expect(isEditing("?edit=1")).toBe(true);
    expect(wantsFullscreen(PACKERS, { editing: true, left: false })).toBe(
      false,
    );
  });

  it("respects a browser that chose to leave", () => {
    expect(wantsFullscreen(PACKERS, { editing: false, left: true })).toBe(
      false,
    );
  });
});

describe("fontUrls", () => {
  it("loads each listed font once, from the integration", () => {
    expect(fontUrls(PACKERS, "/api/selora_ai/fonts")).toEqual([
      {
        id: "barlow-condensed",
        href: "/api/selora_ai/fonts/barlow-condensed.css",
      },
      { id: "bebas-neue", href: "/api/selora_ai/fonts/bebas-neue.css" },
    ]);
    expect(
      fontUrls(PACKERS, "/f", new Set(["barlow-condensed", "bebas-neue"])),
    ).toEqual([]);
  });

  it("never builds a URL from anything but a slug", () => {
    expect(fontUrls({ fonts: ["../../x", "a b"] }, "/f")).toEqual([]);
  });
});

describe("recipeLink", () => {
  const settings = { ...PACKERS, slug: "packers-fan", title: "Packers Fan" };
  const admin = { isAdmin: true, editing: false };

  it("leads an administrator back to the recipe", () => {
    expect(recipeLink(settings, admin)).toEqual({
      href: "/selora-ai/dashboards/packers-fan",
      label: "Packers Fan recipe · Change devices →",
    });
  });

  it("speaks the person's language", () => {
    const strings = {
      dashboard_helper_recipe_link: "Recette {title}",
      dashboard_helper_change: "Changer d'appareils",
    };
    expect(recipeLink(settings, admin, strings).label).toBe(
      "Recette Packers Fan · Changer d'appareils →",
    );
  });

  it("shows nothing to someone who cannot change a recipe, or while editing", () => {
    expect(recipeLink(settings, { isAdmin: false, editing: false })).toBe(null);
    expect(recipeLink(settings, { isAdmin: true, editing: true })).toBe(null);
    expect(recipeLink(null, admin)).toBe(null);
  });
});

describe("escapeLeaves", () => {
  const escape = { key: "Escape", defaultPrevented: false };
  const el = (localName, attrs = {}) => ({
    localName,
    getAttribute: (name) => attrs[name] ?? null,
  });
  const page = [el("hui-view"), el("home-assistant"), el("body")];

  it("leaves full screen from the dashboard itself", () => {
    expect(escapeLeaves(escape, page)).toBe(true);
  });

  it("lets Escape close a dialog instead", () => {
    for (const dialog of [
      el("ha-more-info-dialog"),
      el("ha-md-dialog"),
      el("dialog"),
      el("div", { role: "dialog" }),
    ]) {
      expect(escapeLeaves(escape, [el("ha-button"), dialog, ...page])).toBe(
        false,
      );
    }
  });

  it("lets Escape clear a field instead", () => {
    expect(escapeLeaves(escape, [el("input"), ...page])).toBe(false);
  });

  it("ignores other keys and a press already handled", () => {
    expect(escapeLeaves({ key: "Enter" }, page)).toBe(false);
    expect(escapeLeaves({ ...escape, defaultPrevented: true }, page)).toBe(
      false,
    );
  });
});

describe("returnTarget", () => {
  const dashboards = { "packers-fan": PACKERS };

  it("brings an idle browser back to its full screen dashboard", () => {
    expect(
      returnTarget({
        home: "packers-fan",
        dashboards,
        current: "history",
        idleMs: 5 * MINUTE,
      }),
    ).toBe("/packers-fan");
  });

  it("waits out the idle minutes", () => {
    expect(
      returnTarget({
        home: "packers-fan",
        dashboards,
        current: "history",
        idleMs: 4 * MINUTE,
      }),
    ).toBe(null);
  });

  it("leaves alone a browser with no dashboard of its own", () => {
    expect(
      returnTarget({
        home: null,
        dashboards,
        current: "config",
        idleMs: 60 * MINUTE,
      }),
    ).toBe(null);
  });

  it("does nothing once the dashboard is gone or there already", () => {
    for (const args of [
      { home: "packers-fan", dashboards: {}, current: "config" },
      { home: "packers-fan", dashboards, current: "packers-fan" },
    ]) {
      expect(returnTarget({ ...args, idleMs: 60 * MINUTE })).toBe(null);
    }
  });
});
