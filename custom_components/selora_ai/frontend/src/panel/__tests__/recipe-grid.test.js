import { describe, expect, it } from "vitest";

import {
  cardState,
  catalogPending,
  filterItems,
  paginate,
  recipeFilters,
  recipeItems,
  renderFilterChips,
  renderRecipeCard,
  sortItems,
} from "../recipe-grid.js";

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

const READY = {
  ready: true,
  needs: [{ kind: "device", label: "locks", count: 2, met: true }],
};
const MISSING = {
  ready: false,
  needs: [{ kind: "device", label: "color bulbs", count: 0, met: false }],
};
const LOCK = {
  slug: "auto-lock-at-night",
  title: "Auto Lock at Night",
  category: "security",
  category_title: "Security",
  released: "2026-08-28",
  readiness: READY,
};
const LIGHT = {
  slug: "circadian-lighting",
  title: "Circadian Lighting",
  category: "lighting",
  category_title: "Lighting",
  released: "2026-09-01",
  readiness: MISSING,
};
const PACKERS = {
  slug: "packers-fan",
  title: "Packers Fan",
  tagline: "Live score, schedule, and Touchdown Mode.",
  owned_dashboard: { url_path: "packers-fan", title: "Packers Fan" },
  readiness: {
    ready: true,
    needs: [
      { kind: "integration", label: "Team Tracker", count: 0, met: true },
    ],
  },
};

function host({ catalog = [LOCK, LIGHT], available = [], installed = [] }) {
  return {
    _t: (_key, fallback) => fallback,
    _recipesCatalog: { recipes: catalog },
    _recipesList: { available, installed },
    _recipeUpdateVersion: (slug) =>
      slug === "auto-lock-at-night" ? "2.0.0" : null,
    _recipePreviews: { "packers-fan": "data:image/jpeg;base64,AAAA" },
  };
}

describe("recipeItems", () => {
  it("shows every recipe once, the catalog's then the uploaded ones", () => {
    const items = recipeItems(
      host({
        available: [PACKERS, { ...LOCK, readiness: MISSING }],
        installed: [{ slug: "auto-lock-at-night" }],
      }),
    );
    expect(items.map((i) => i.entry.slug)).toEqual([
      "auto-lock-at-night",
      "circadian-lighting",
      "packers-fan",
    ]);
    // The downloaded copy was checked against the home more recently.
    expect(items[0].entry.readiness).toBe(MISSING);
    expect(items[0]).toMatchObject({ installed: true, update: true });
    expect(items[2]).toMatchObject({ installed: false, update: false });
  });

  it("lends a downloaded recipe the catalog's category", () => {
    const { slug, title } = LIGHT;
    const [, light] = recipeItems(host({ available: [{ slug, title }] }));
    expect(light.entry.category_title).toBe("Lighting");
  });
});

describe("filters", () => {
  const items = recipeItems(
    host({ available: [PACKERS], installed: [{ slug: "auto-lock-at-night" }] }),
  );

  it("count what each chip would show", () => {
    expect(recipeFilters(items)).toEqual({
      installed: 1,
      updates: 1,
      categories: [
        { id: "lighting", title: "Lighting" },
        { id: "security", title: "Security" },
      ],
    });
  });

  it("narrow the one grid", () => {
    const slugs = (filter, query) =>
      filterItems(items, filter, query).map((i) => i.entry.slug);
    expect(slugs("all")).toHaveLength(3);
    expect(slugs("installed")).toEqual(["auto-lock-at-night"]);
    expect(slugs("updates")).toEqual(["auto-lock-at-night"]);
    expect(slugs("category:lighting")).toEqual(["circadian-lighting"]);
    expect(slugs("all", "touchdown")).toEqual(["packers-fan"]);
  });

  it("put updates first, then the newest", () => {
    expect(sortItems(items).map((i) => i.entry.slug)).toEqual([
      "auto-lock-at-night",
      "circadian-lighting",
      "packers-fan",
    ]);
  });

  it("page twelve at a time", () => {
    const many = Array.from({ length: 13 }, (_, i) => i);
    expect(paginate(many, 2)).toEqual({ items: [12], page: 2, pages: 2 });
    expect(paginate(many, 9).page).toBe(2);
  });
});

describe("cardState", () => {
  it("says what a card offers", () => {
    const state = (entry, installed = false, update = false) =>
      cardState({ entry, installed, update });
    expect(state(LOCK)).toMatchObject({ status: "ready", action: "install" });
    expect(state(LIGHT)).toMatchObject({
      status: "needs_device",
      action: "details",
    });
    expect(state(LOCK, true)).toMatchObject({
      status: "installed",
      action: "configure",
    });
    expect(state(LOCK, true, true)).toMatchObject({
      status: "update",
      action: "update",
    });
    expect(state({ slug: "x" })).toEqual({
      status: null,
      need: null,
      action: "install",
    });
  });
});

describe("renderRecipeCard", () => {
  it("leads a dashboard with its picture, at the grid's height", () => {
    const out = flatten(
      renderRecipeCard(
        host({}),
        { entry: PACKERS, installed: false },
        () => {},
      ),
    );
    expect(out).toContain("src=data:image/jpeg;base64,AAAA");
    expect(out).toContain("Dashboard");
    // Ready needs no pill: the Install button and the met need say it.
    expect(out).not.toContain("recipe-tile-status");
    expect(out).toContain("Team Tracker");
  });

  it("leads with the brands a recipe works with, and finds them by name", () => {
    const fridge = {
      ...LIGHT,
      slug: "fridge-door-alert",
      title: "LG Fridge: Door Alert",
      integration_brands: [{ domain: "lg_thinq", title: "LG ThinQ" }],
    };
    const out = flatten(
      renderRecipeCard(host({}), { entry: fridge, installed: false }, () => {}),
    );
    expect(out).toContain("brands.home-assistant.io/_/lg_thinq/icon@2x.png");
    expect(out).toContain("LG ThinQ");
    expect(out).not.toContain("mdi:lightbulb-outline");
    const tv = flatten(
      renderRecipeCard(
        host({}),
        {
          entry: {
            ...LIGHT,
            integration_brands: [
              { domain: "samsungtv", title: "Samsung TV" },
              { domain: "wake_on_lan", title: "wake_on_lan" },
            ],
          },
          installed: false,
        },
        () => {},
      ),
    );
    expect(tv).toContain("Samsung TV");
    expect(tv).not.toContain("wake_on_lan");
    const items = [{ entry: fridge }, { entry: LOCK }];
    expect(filterItems(items, "all", "thinq")).toEqual([{ entry: fridge }]);
  });

  it("gives an automation its category's icon and what it needs", () => {
    const out = flatten(
      renderRecipeCard(host({}), { entry: LOCK, installed: false }, () => {}),
    );
    expect(out).toContain("mdi:lock-outline");
    expect(out).toContain("2 locks");
    expect(out).toContain("Install");
  });
});

describe("catalogPending", () => {
  const base = { _recipesCatalog: null, _recipesCatalogFetched: false };

  it("counts the wait before the catalog is even asked for", () => {
    // The installed list loads first; the catalog fetch has not started.
    expect(catalogPending({ ...base, _recipesBusy: true })).toBe(true);
    expect(catalogPending(base)).toBe(true);
  });

  it("stops once the catalog came back, empty or not, or failed", () => {
    expect(
      catalogPending({
        _recipesCatalog: { recipes: [] },
        _recipesCatalogFetched: true,
      }),
    ).toBe(false);
    expect(catalogPending({ ...base, _recipesCatalogError: "offline" })).toBe(
      false,
    );
    expect(
      catalogPending({
        ...base,
        _recipesCatalogBusy: true,
        _recipesCatalog: { recipes: [LOCK] },
      }),
    ).toBe(false);
  });
});

describe("renderFilterChips", () => {
  // The click handlers in the order the chips are drawn: All, then each
  // category (no installed or update chips here).
  function handlers(node, out = []) {
    if (Array.isArray(node)) node.forEach((n) => handlers(n, out));
    else if (node && typeof node === "object" && "values" in node)
      node.values.forEach((v) =>
        typeof v === "function" ? out.push(v) : handlers(v, out),
      );
    return out;
  }
  const host = () => ({
    _t: (_k, fallback) => fallback,
    _recipesFilter: "all",
  });
  const counts = {
    installed: 0,
    updates: 0,
    categories: [{ id: "comfort", title: "Comfort" }],
  };
  const press = (h, index) => handlers(renderFilterChips(h, counts))[index]();

  it("selects a category, and a second press goes back to all", () => {
    const h = host();
    press(h, 1);
    expect(h._recipesFilter).toBe("category:comfort");
    press(h, 1);
    expect(h._recipesFilter).toBe("all");
  });

  it("keeps all when all is pressed again", () => {
    const h = host();
    press(h, 0);
    expect(h._recipesFilter).toBe("all");
  });
});
