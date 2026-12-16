import { describe, expect, it, vi } from "vitest";

import { _discardRecipe, discardOffer } from "../recipe-discard.js";
import { dashboardPicture, forgetRecipePreview } from "../recipe-grid.js";

const CATALOG_PACKERS = {
  slug: "packers-fan",
  version: "1.0.0",
  kind: "dashboard",
  preview_url: "https://example.test/packers.webp",
};

function host({ available = [], installed = [], catalog = [CATALOG_PACKERS] }) {
  return {
    _t: (_key, fallback) => fallback,
    _recipesCatalog: { recipes: catalog },
    _recipesList: { available, installed },
    _recipePreviews: {},
  };
}

describe("discardOffer", () => {
  it("removes an upload the catalog does not list", () => {
    const h = host({ available: [{ slug: "glass", version: "1.0.0" }] });
    expect(discardOffer(h, "glass")).toBe("remove");
  });

  it("gives an upload of a catalog recipe back to the catalog", () => {
    const h = host({ available: [{ slug: "packers-fan", version: "1.1.0" }] });
    expect(discardOffer(h, "packers-fan")).toBe("use_catalog");
  });

  it("offers nothing for the catalog's own download", () => {
    const h = host({ available: [{ slug: "packers-fan", version: "1.0.0" }] });
    expect(discardOffer(h, "packers-fan")).toBeNull();
  });

  it("leaves an installed recipe to Uninstall", () => {
    const h = host({
      available: [{ slug: "glass", version: "1.0.0" }],
      installed: [{ slug: "glass" }],
    });
    expect(discardOffer(h, "glass")).toBeNull();
  });
});

describe("_discardRecipe", () => {
  it("removes the bundle, forgets its picture and leaves its page", async () => {
    const h = {
      ...host({ available: [{ slug: "glass", version: "1.0.0" }] }),
      _recipePreviews: { glass: "data:image/png;base64,OLD" },
      _recipeWizardSlug: "glass",
      hass: { callWS: vi.fn().mockResolvedValue({ removed: true }) },
      _closeRecipeWizard: vi.fn(),
      _loadRecipesList: vi.fn().mockResolvedValue(undefined),
    };
    await _discardRecipe.call(h, "glass");
    expect(h.hass.callWS).toHaveBeenCalledWith({
      type: "selora_ai/recipes/discard",
      slug: "glass",
    });
    expect(h._recipePreviews).toEqual({});
    expect(h._closeRecipeWizard).toHaveBeenCalled();
    expect(h._recipesBusy).toBe(false);
  });

  it("says why on the page when the hub refuses", async () => {
    const h = {
      ...host({}),
      hass: {
        callWS: vi.fn().mockRejectedValue({ message: "it is installed" }),
      },
      _closeRecipeWizard: vi.fn(),
      _loadRecipesList: vi.fn(),
    };
    await _discardRecipe.call(h, "glass");
    expect(h._recipeDiscardError).toBe("it is installed");
    expect(h._closeRecipeWizard).not.toHaveBeenCalled();
  });
});

describe("dashboardPicture", () => {
  it("shows a downloaded archive's picture over the catalog's", () => {
    const h = host({ available: [{ slug: "packers-fan", version: "1.1.0" }] });
    h._recipePreviews = { "packers-fan": "data:image/webp;base64,NEW" };
    expect(dashboardPicture(h, CATALOG_PACKERS)).toBe(
      "data:image/webp;base64,NEW",
    );
  });

  it("keeps the catalog's while the archive is read, or when it has none", () => {
    const h = host({ available: [{ slug: "packers-fan", version: "1.1.0" }] });
    h.hass = { callWS: vi.fn(() => new Promise(() => {})) };
    expect(dashboardPicture(h, CATALOG_PACKERS)).toBe(
      CATALOG_PACKERS.preview_url,
    );
    h._recipePreviews = { "packers-fan": "" };
    expect(dashboardPicture(h, CATALOG_PACKERS)).toBe(
      CATALOG_PACKERS.preview_url,
    );
  });

  it("reads the picture again once a new archive replaced it", async () => {
    const answers = [
      { preview: "data:image/png;base64,OLD" },
      { preview: "data:image/png;base64,NEW" },
    ];
    const h = host({
      available: [{ slug: "glass", version: "1.0.0" }],
      catalog: [],
    });
    h.hass = { callWS: vi.fn(() => Promise.resolve(answers.shift())) };
    const entry = { slug: "glass", kind: "dashboard" };

    expect(dashboardPicture(h, entry)).toBeNull();
    await vi.waitFor(() =>
      expect(h._recipePreviews.glass).toBe("data:image/png;base64,OLD"),
    );
    forgetRecipePreview(h, "glass");
    expect(dashboardPicture(h, entry)).toBeNull();
    await vi.waitFor(() =>
      expect(h._recipePreviews.glass).toBe("data:image/png;base64,NEW"),
    );
  });

  it("drops an answer about the archive that was replaced meanwhile", async () => {
    let answerOld;
    const h = host({
      available: [{ slug: "glass", version: "1.0.0" }],
      catalog: [],
    });
    h.hass = {
      callWS: vi
        .fn()
        .mockImplementationOnce(
          () => new Promise((resolve) => (answerOld = resolve)),
        )
        .mockResolvedValueOnce({ preview: "data:image/png;base64,NEW" }),
    };
    const entry = { slug: "glass", kind: "dashboard" };

    dashboardPicture(h, entry);
    await vi.waitFor(() => expect(answerOld).toBeTypeOf("function"));
    forgetRecipePreview(h, "glass");
    dashboardPicture(h, entry);
    await vi.waitFor(() =>
      expect(h._recipePreviews.glass).toBe("data:image/png;base64,NEW"),
    );
    answerOld({ preview: "data:image/png;base64,OLD" });
    await Promise.resolve();
    expect(h._recipePreviews.glass).toBe("data:image/png;base64,NEW");
  });
});
