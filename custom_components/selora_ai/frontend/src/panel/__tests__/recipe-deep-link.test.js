import { describe, expect, it, vi } from "vitest";

import { _openRecipeFromDeepLink } from "../recipe-deep-link.js";

const LIST = { available: [{ slug: "glass" }], installed: [{ slug: "glass" }] };

function host(extra = {}) {
  const h = {
    _recipesList: { available: [], installed: [] },
    _recipesListFetched: false,
    _recipesListLoading: null,
    _recipesCatalog: { recipes: [{ slug: "glass", package_url: "/g.tgz" }] },
    _openRecipeWizard: vi.fn(),
    _loadRecipesCatalog: vi.fn(async () => {}),
    _installFromCatalogEntry: vi.fn(async () => {}),
    _loadRecipesList: vi.fn(async () => {
      h._recipesList = LIST;
      h._recipesListFetched = true;
    }),
    ...extra,
  };
  return h;
}

describe("_openRecipeFromDeepLink", () => {
  it("waits for the list a tab activation already asked for", async () => {
    let arrive;
    const h = host();
    h._recipesListLoading = new Promise((resolve) => {
      arrive = () => {
        h._recipesList = LIST;
        h._recipesListFetched = true;
        resolve();
      };
    });

    const opening = _openRecipeFromDeepLink.call(h, "glass");
    arrive();
    await opening;

    expect(h._openRecipeWizard).toHaveBeenCalledWith("glass");
    expect(h._installFromCatalogEntry).not.toHaveBeenCalled();
    expect(h._loadRecipesList).not.toHaveBeenCalled();
  });

  it("loads the list when nothing has asked for it yet", async () => {
    const h = host();

    await _openRecipeFromDeepLink.call(h, "glass");

    expect(h._loadRecipesList).toHaveBeenCalledOnce();
    expect(h._openRecipeWizard).toHaveBeenCalledWith("glass");
    expect(h._installFromCatalogEntry).not.toHaveBeenCalled();
  });

  it("downloads from the catalog a recipe that is not on disk", async () => {
    const h = host({
      _recipesListFetched: true,
      _recipesList: { available: [], installed: [] },
    });

    await _openRecipeFromDeepLink.call(h, "glass");

    expect(h._loadRecipesList).not.toHaveBeenCalled();
    expect(h._installFromCatalogEntry).toHaveBeenCalledOnce();
  });
});
