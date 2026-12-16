import { describe, expect, it, vi } from "vitest";

import {
  _applyStagedRecipe,
  _recipeUpdateVersion,
  _runRecipeUpdate,
} from "../recipe-update-actions.js";
import { updateInPlace } from "../recipe-grid.js";

// A host with just what an update touches; the stream answers at once.
const hostWith = (result) => {
  const host = {
    _recipesList: { updates: { pool: "2.1.0" } },
    _recipesCatalog: { updates: { pool: "2.1.0" } },
    _recipesBusy: false,
    _t: (_key, fallback) => fallback,
    _recipeUpdateVersion() {
      return (
        this._recipesList?.updates?.pool || this._recipesCatalog?.updates?.pool
      );
    },
    _loadRecipesList: vi.fn(async () => {
      host._recipesList = { updates: {} };
    }),
    _loadRecipesCatalog: vi.fn(async (force) => {
      if (force) host._recipesCatalog = { updates: {} };
    }),
    hass: {
      connection: {
        subscribeMessage: (callback) => {
          callback({ event: { type: "result", result } });
          return Promise.resolve(() => {});
        },
      },
    },
  };
  return host;
};

describe("_runRecipeUpdate", () => {
  it("stops offering the update once it is installed", async () => {
    const host = hostWith({ ok: true });

    await _runRecipeUpdate.call(host, "pool");

    expect(host._loadRecipesCatalog).toHaveBeenCalledWith(true);
    expect(host._recipeUpdateVersion()).toBeUndefined();
    expect(host._recipeUpdateNotice.message).toBe("Updated to v2.1.0.");
  });
});

describe("_runRecipeUpdate when the connection drops", () => {
  it("never resubscribes, and stops waiting when Home Assistant goes away", async () => {
    const host = hostWith(null);
    const listeners = {};
    let options;
    host.hass.connection = {
      addEventListener: (name, fn) => {
        listeners[name] = fn;
      },
      removeEventListener: vi.fn(),
      // Acknowledged, then silent: the result never comes.
      subscribeMessage: (_callback, _msg, opts) => {
        options = opts;
        queueMicrotask(() => listeners.disconnected());
        return Promise.resolve(() => {});
      },
    };

    await _runRecipeUpdate.call(host, "pool");

    expect(options).toEqual({ resubscribe: false });
    expect(host._recipesBusy).toBe(false);
    expect(host._recipeUpdateNotice.ok).toBe(false);
    expect(host._recipeUpdateNotice.message).toContain(
      "Lost the connection to Home Assistant",
    );
    expect(host.hass.connection.removeEventListener).toHaveBeenCalledWith(
      "disconnected",
      listeners.disconnected,
    );
  });
});

// A host whose stream records what it was asked, for the staged path.
const stagedHost = (result = { ok: true }) => {
  const asked = [];
  const host = {
    _recipesList: { staged: {}, updates: {} },
    _recipesBusy: false,
    _t: (_key, fallback) => fallback,
    _recipeUpdateVersion,
    _runRecipeUpdate,
    _loadRecipesList: vi.fn(async () => {}),
    _loadRecipesCatalog: vi.fn(async () => {}),
    _openRecipeWizard: vi.fn(async () => {}),
    hass: {
      connection: {
        subscribeMessage: (callback, msg) => {
          asked.push(msg);
          callback({ event: { type: "result", result } });
          return Promise.resolve(() => {});
        },
      },
    },
  };
  return { host, asked };
};

describe("_applyStagedRecipe", () => {
  it("applies a newer upload at once, from the bundle on disk", async () => {
    const { host, asked } = stagedHost();

    await _applyStagedRecipe.call(host, {
      slug: "pool",
      version: "2.1.0",
      relation: "newer",
    });

    expect(host._openRecipeWizard).toHaveBeenCalledWith("pool");
    expect(asked).toEqual([
      { type: "selora_ai/recipes/update_stream", slug: "pool", staged: true },
    ]);
    expect(host._recipeUpdateNotice.message).toBe("Updated to v2.1.0.");
  });

  it("says a same-version upload was reinstalled", async () => {
    const { host } = stagedHost();
    await _applyStagedRecipe.call(host, {
      slug: "pool",
      version: "2.0.0",
      relation: "same",
    });
    expect(host._recipeUpdateNotice.message).toBe("Reinstalled v2.0.0.");
  });

  it("sends an older or new recipe through the wizard", async () => {
    for (const relation of ["other", null]) {
      const { host, asked } = stagedHost();
      await _applyStagedRecipe.call(host, {
        slug: "pool",
        version: "1.0.0",
        relation,
      });
      expect(host._openRecipeWizard).toHaveBeenCalledWith("pool");
      expect(asked).toEqual([]);
    }
  });
});

describe("an update waiting on disk", () => {
  it("is offered before the catalog's, and applied without a download", async () => {
    const { host, asked } = stagedHost();
    host._recipesList = {
      staged: { pool: "2.2.0" },
      updates: { pool: "2.1.0" },
    };

    expect(host._recipeUpdateVersion("pool")).toBe("2.2.0");
    await _runRecipeUpdate.call(host, "pool");
    expect(asked[0].staged).toBe(true);
  });
});

describe("updateInPlace", () => {
  const entry = { slug: "pool" };
  const run = (ok) =>
    vi.fn(async function () {
      this._recipeUpdateNotice = { slug: "pool", ok, message: "" };
    });

  it("stays where it is when the update lands", async () => {
    const host = { _runRecipeUpdate: run(true) };
    const open = vi.fn();
    await updateInPlace(host, entry, open);
    expect(host._runRecipeUpdate).toHaveBeenCalledWith("pool");
    expect(open).not.toHaveBeenCalled();
  });

  it("opens the recipe's page when the update needs a choice", async () => {
    const host = { _runRecipeUpdate: run(false) };
    const open = vi.fn();
    await updateInPlace(host, entry, open);
    expect(open).toHaveBeenCalledWith(entry, true);
  });
});

describe("the page an update runs on", () => {
  it("is opened once and refreshed in place when the update lands", async () => {
    const { host } = stagedHost();
    host._openRecipeWizard = vi.fn(async (slug) => {
      host._recipeWizardSlug = slug;
    });
    host._refreshRecipeWizardDetail = vi.fn(async () => {});

    await _applyStagedRecipe.call(host, {
      slug: "pool",
      version: "2.1.0",
      relation: "newer",
    });

    expect(host._openRecipeWizard).toHaveBeenCalledTimes(1);
    expect(host._refreshRecipeWizardDetail).toHaveBeenCalledWith("pool");
  });

  it("is opened again when the update needs a choice", async () => {
    const { host } = stagedHost({ ok: false, stage_reached: "resolve" });
    host._openRecipeWizard = vi.fn(async (slug) => {
      host._recipeWizardSlug = slug;
    });
    host._refreshRecipeWizardDetail = vi.fn(async () => {});

    await _applyStagedRecipe.call(host, {
      slug: "pool",
      version: "2.1.0",
      relation: "newer",
    });

    expect(host._openRecipeWizard).toHaveBeenCalledTimes(2);
    expect(host._refreshRecipeWizardDetail).not.toHaveBeenCalled();
    expect(host._recipeUpdateNotice.ok).toBe(false);
  });
});
