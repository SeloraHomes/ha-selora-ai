import { describe, expect, it, vi } from "vitest";

import {
  dashboardSections,
  loadingShape,
  readinessLine,
  rememberDashboardCount,
  renderDashboardsPage,
} from "../render-dashboards.js";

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

const TEAM = { kind: "integration", label: "Team Tracker", count: 0 };
const PACKERS = {
  slug: "packers-fan",
  title: "Packers Fan",
  tagline: "Game day in Lambeau green.",
  kind: "dashboard",
  released: "2026-12-01",
  preview_url: "https://example.test/packers.webp",
  readiness: { ready: true, needs: [{ ...TEAM, met: true }] },
};
const ENERGY = {
  slug: "energy-wall",
  title: "Energy Wall",
  kind: "dashboard",
  released: "2026-12-03",
  readiness: {
    ready: false,
    needs: [{ kind: "device", label: "energy meters", count: 0, met: false }],
  },
};
const LOCK = { slug: "auto-lock", title: "Auto Lock", category: "security" };

function host({ installed = [] } = {}) {
  return {
    _t: (_key, fallback) => fallback,
    _recipesCatalog: { recipes: [PACKERS, ENERGY, LOCK] },
    _recipesList: { available: [], installed },
    _recipeUpdateVersion: () => null,
    _recipePreviews: {},
  };
}

describe("dashboardSections", () => {
  it("holds only dashboards, newest first, each once", () => {
    const { mine, gallery } = dashboardSections(host());
    expect(mine).toEqual([]);
    expect(gallery.map((i) => i.entry.slug)).toEqual([
      "energy-wall",
      "packers-fan",
    ]);
  });

  it("moves an installed dashboard to the home's own, with its address", () => {
    const { mine, gallery } = dashboardSections(
      host({
        installed: [
          { slug: "packers-fan", owned_dashboard: { url_path: "packers" } },
        ],
      }),
    );
    expect(mine.map((i) => [i.entry.slug, i.urlPath])).toEqual([
      ["packers-fan", "packers"],
    ]);
    expect(gallery.map((i) => i.entry.slug)).toEqual(["energy-wall"]);
  });

  it("searches the gallery", () => {
    const { gallery } = dashboardSections(host(), "lambeau");
    expect(gallery.map((i) => i.entry.slug)).toEqual(["packers-fan"]);
  });
});

describe("readinessLine", () => {
  const t = { _t: (_k, f) => f };
  it("says what a dashboard works with, or what it still needs", () => {
    expect(readinessLine(t, PACKERS)).toEqual({
      ok: true,
      text: "Works with Team Tracker",
    });
    expect(readinessLine(t, ENERGY)).toEqual({
      ok: false,
      text: "Needs energy meters",
    });
    expect(readinessLine(t, { slug: "x" })).toBeNull();
  });
});

describe("renderDashboardsPage", () => {
  it("leads the gallery with each picture and opens a dashboard by its button", () => {
    const navigate = vi.fn();
    const page = renderDashboardsPage(
      host({
        installed: [
          { slug: "packers-fan", owned_dashboard: { url_path: "packers" } },
        ],
      }),
      { open: () => {}, navigate, actions: "", error: "" },
    );
    const text = flatten(page);
    expect(text).toContain("Your dashboards");
    expect(text).toContain("https://example.test/packers.webp");
    expect(text).toContain("Needs energy meters");
    expect(text).not.toContain("Auto Lock");
  });

  it("says when the home has every dashboard", () => {
    const text = flatten(
      renderDashboardsPage(
        {
          ...host({
            installed: [{ slug: "packers-fan" }, { slug: "energy-wall" }],
          }),
        },
        { open: () => {}, navigate: () => {}, actions: "", error: "" },
      ),
    );
    expect(text).toContain("You have every dashboard in the catalog.");
  });
});

describe("a failed download on the Dashboards page", () => {
  it("is shown on the page, not only in the Recipes install card", async () => {
    const { renderRecipesV2 } = await import("../render-recipes.js");
    const h = {
      ...host(),
      _activeTab: "dashboards",
      _recipesView: "list",
      _recipesInstallError: "HTTP 503 from the catalog",
    };
    const out = flatten(renderRecipesV2(h));
    expect(out).toContain("Install failed");
    expect(out).toContain("HTTP 503 from the catalog");
  });
});

describe("adding a dashboard by hand", () => {
  it("offers the URL or file card, worded for a dashboard", async () => {
    const { renderRecipesV2 } = await import("../render-recipes.js");
    const base = { ...host(), _activeTab: "dashboards", _recipesView: "list" };
    expect(flatten(renderRecipesV2(base))).toContain("Add from URL or file");
    const out = flatten(renderRecipesV2({ ...base, _recipesAddOpen: true }));
    expect(out).toContain("Have a dashboard from elsewhere? Add it here.");
    expect(out).toContain("Drop a dashboard archive here");
    expect(out).not.toContain("Drop a recipe archive here");
  });

  it("shows a failed download once, outside the card, which can be collapsed", async () => {
    const { renderRecipesV2 } = await import("../render-recipes.js");
    const out = flatten(
      renderRecipesV2({
        ...host(),
        _activeTab: "dashboards",
        _recipesView: "list",
        _recipesAddOpen: true,
        _recipesInstallError: "HTTP 503 from the catalog",
      }),
    );
    expect(out).toContain("Install failed");
    expect(out.split("HTTP 503 from the catalog")).toHaveLength(2);
    expect(out.indexOf("HTTP 503")).toBeLessThan(
      out.indexOf("Have a dashboard from elsewhere?"),
    );
  });
});

describe("loading placeholder", () => {
  function loading({ installed = [], fetched = true } = {}) {
    return {
      _t: (_key, fallback) => fallback,
      _recipesCatalog: null,
      _recipesCatalogFetched: false,
      _recipesListFetched: fetched,
      _recipesList: { available: [], installed },
      _recipeUpdateVersion: () => null,
      _recipePreviews: {},
    };
  }
  const OWNED = [
    { slug: "packers-fan", owned_dashboard: { url_path: "packers" } },
    { slug: "energy-wall", owned_dashboard: { url_path: "energy" } },
    { slug: "auto-lock" },
  ];
  const render = (h) =>
    flatten(
      renderDashboardsPage(h, {
        open: () => {},
        navigate: () => {},
        actions: "",
        error: "",
      }),
    );

  it("draws last visit's rows before the installed list answers", () => {
    const store = new Map();
    vi.stubGlobal("localStorage", {
      getItem: (k) => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, v),
    });
    try {
      expect(loadingShape(loading({ fetched: false }), [])).toEqual({
        rows: 0,
        cards: true,
      });
      rememberDashboardCount(loading({ installed: OWNED }));
      expect(loadingShape(loading({ fetched: false }), [])).toEqual({
        rows: 2,
        cards: false,
      });
      const text = render(loading({ fetched: false }));
      expect(text.match(/dash-mine is-skeleton/g)).toHaveLength(2);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("holds a picture's place while the archive is read", () => {
    const h = {
      ...loading({ installed: OWNED }),
      _recipesList: {
        available: [{ slug: "energy-wall", kind: "dashboard", title: "E" }],
        installed: OWNED,
      },
      hass: { callWS: () => new Promise(() => {}) },
    };
    const text = render(h);
    expect(text).toContain("dash-mine-img skel-block");
    expect(text).not.toContain("is-blank");
  });

  it("stands a row for each installed dashboard, and no gallery cards", () => {
    expect(loadingShape(loading({ installed: OWNED }), [])).toEqual({
      rows: 2,
      cards: false,
    });
    const text = render(loading({ installed: OWNED }));
    expect(text).toContain("Your dashboards");
    expect(text.match(/dash-mine is-skeleton/g)).toHaveLength(2);
    expect(text).not.toContain("dash-card is-skeleton");
  });

  it("shows gallery cards when the home has no dashboard", () => {
    expect(loadingShape(loading({ installed: [OWNED[2]] }), [])).toEqual({
      rows: 0,
      cards: true,
    });
    const text = render(loading({ installed: [OWNED[2]] }));
    expect(text).not.toContain("Your dashboards");
    expect(text).toContain("dash-card is-skeleton");
  });

  it("skips a dashboard already drawn from a local bundle", () => {
    const mine = [{ entry: { slug: "packers-fan" } }];
    expect(loadingShape(loading({ installed: OWNED }), mine).rows).toBe(1);
  });
});

describe("installed versions", () => {
  it("shows each version, and offers an update without hiding Manage", () => {
    const h = host({
      installed: [
        {
          slug: "packers-fan",
          version: "1.2.0",
          owned_dashboard: { url_path: "packers" },
        },
        {
          slug: "energy-wall",
          version: "2.0.0",
          owned_dashboard: { url_path: "energy" },
        },
      ],
    });
    h._recipeUpdateVersion = (slug) =>
      slug === "energy-wall" ? "2.1.0" : null;
    const text = flatten(
      renderDashboardsPage(h, {
        open: () => {},
        navigate: () => {},
        actions: "",
        error: "",
      }),
    );
    expect(text).toContain("v1.2.0");
    expect(text).toContain("v2.0.0");
    expect(text).toContain("Update to v2.1.0");
    expect(text.match(/>\s*Manage\s*</g)).toHaveLength(2);
  });
});
