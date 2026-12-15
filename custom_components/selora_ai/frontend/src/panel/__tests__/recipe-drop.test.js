import { describe, expect, it, vi } from "vitest";

import {
  dragKind,
  installDroppedRecipe,
  isRecipeArchiveName,
  recipeArchiveIn,
} from "../recipe-drop.js";
import { _applyStagedRecipe } from "../recipe-update-actions.js";

const file = (name) => ({ name });
const items = (...types) => ({
  items: types.map((type) => ({ kind: "file", type })),
});

describe("isRecipeArchiveName", () => {
  it("takes the archive suffixes the endpoint takes, in any case", () => {
    for (const name of ["a.tar.gz", "A.TGZ", "b.zip"]) {
      expect(isRecipeArchiveName(name)).toBe(true);
    }
    for (const name of ["a.gz", "a.tar", "shot.png", "", undefined]) {
      expect(isRecipeArchiveName(name)).toBe(false);
    }
  });
});

describe("dragKind", () => {
  it("reads images, archives and anything else from MIME types", () => {
    expect(dragKind(items("image/png"))).toBe("image");
    expect(dragKind(items("application/gzip"))).toBe("archive");
    expect(dragKind(items("application/zip"))).toBe("archive");
    expect(dragKind(items("application/pdf"))).toBe("other");
  });

  it("counts an untyped file as a possible archive", () => {
    expect(dragKind(items(""))).toBe("archive");
  });

  it("is other with nothing to read", () => {
    expect(dragKind(undefined)).toBe("other");
    expect(dragKind({ items: [{ kind: "string", type: "text/plain" }] })).toBe(
      "other",
    );
  });
});

describe("recipeArchiveIn", () => {
  it("picks the archive out of a mixed drop", () => {
    const archive = file("pool.tar.gz");
    expect(recipeArchiveIn([file("shot.png"), archive])).toBe(archive);
    expect(recipeArchiveIn([file("shot.png")])).toBeNull();
  });
});

const hostOn = (tab, upload) => ({
  _activeTab: tab,
  _attachmentNotice: "",
  _recipesInstallError: null,
  _recipesUploadBusy: false,
  _recipesBusy: false,
  _t: (_key, fallback) => fallback,
  _uploadRecipeArchive: vi.fn(async function () {
    await upload?.(this);
  }),
});

describe("installDroppedRecipe", () => {
  it("shows a failed upload from the chat under the composer", async () => {
    const host = hostOn("chat", (h) => {
      h._recipesInstallError = "Recipe archive has too many files";
    });

    await installDroppedRecipe(host, file("pool.tar.gz"));

    expect(host._uploadRecipeArchive).toHaveBeenCalled();
    expect(host._attachmentNotice).toBe("Recipe archive has too many files");
    // Not left for the Recipes page, where nothing was dropped.
    expect(host._recipesInstallError).toBeNull();
  });

  it("clears the composer notice once the recipe's page opens", async () => {
    const host = hostOn("chat", (h) => {
      h._activeTab = "recipes";
    });

    await installDroppedRecipe(host, file("pool.tar.gz"));

    expect(host._attachmentNotice).toBe("");
  });

  it("refuses a non-archive before sending anything", async () => {
    const chat = hostOn("chat");
    await installDroppedRecipe(chat, file("notes.pdf"));
    expect(chat._uploadRecipeArchive).not.toHaveBeenCalled();
    expect(chat._attachmentNotice).toContain("notes.pdf");

    const recipes = hostOn("recipes");
    await installDroppedRecipe(recipes, file("notes.pdf"));
    expect(recipes._uploadRecipeArchive).not.toHaveBeenCalled();
    expect(recipes._recipesInstallError).toContain("notes.pdf");
  });

  it("does not start over a running install, upload or URL fetch", async () => {
    for (const flag of [
      "_recipesBusy",
      "_recipesUploadBusy",
      "_recipesUrlBusy",
    ]) {
      const host = hostOn("chat");
      host[flag] = true;
      await installDroppedRecipe(host, file("pool.tar.gz"));
      expect(host._uploadRecipeArchive).not.toHaveBeenCalled();
      expect(host._attachmentNotice).not.toBe("");
    }
    const recipes = hostOn("recipes");
    recipes._recipesBusy = true;
    await installDroppedRecipe(recipes, file("pool.tar.gz"));
    expect(recipes._recipesInstallError).toContain("already being installed");
  });
});

describe("a staged archive opens on its own page", () => {
  const hostWith = (tab, available) => ({
    _activeTab: tab,
    _recipesList: { available, staged: {}, updates: {} },
    _loadRecipesList: vi.fn(async () => {}),
    _openRecipeWizard: vi.fn(async () => {}),
    _setActiveTab: vi.fn(function (t) {
      this._activeTab = t;
    }),
  });

  it("goes to Dashboards for a recipe that owns one", async () => {
    const host = hostWith("chat", [
      { slug: "wall", owned_dashboard: { url_path: "wall" } },
    ]);
    await _applyStagedRecipe.call(host, { slug: "wall", relation: "other" });
    expect(host._setActiveTab).toHaveBeenCalledWith("dashboards");
    expect(host._openRecipeWizard).toHaveBeenCalledWith("wall");
  });

  it("goes to Recipes for any other recipe, and stays put if there", async () => {
    const chat = hostWith("chat", [{ slug: "pool" }]);
    await _applyStagedRecipe.call(chat, { slug: "pool", relation: "other" });
    expect(chat._setActiveTab).toHaveBeenCalledWith("recipes");

    const recipes = hostWith("recipes", [{ slug: "pool" }]);
    await _applyStagedRecipe.call(recipes, { slug: "pool", relation: "other" });
    expect(recipes._setActiveTab).not.toHaveBeenCalled();
  });
});
