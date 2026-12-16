// Updating an installed recipe to the catalog's newer version
// (prototype-assigned to SeloraAIPanel).
//
// The backend re-runs the install with the devices and settings already on
// the install record, so an update is one click. When the new version needs
// a choice the old install never made, it halts before writing anything and
// the Overview says so; Reconfigure then opens the wizard prefilled with the
// install's choices, on the newer bundle the update already downloaded.

import { interpolate } from "../shared/i18n.js";
import { forgetRecipePreview, isDashboardRecipe } from "./recipe-grid.js";

// Pipeline stages a halt at which means "the new version needs input", as
// opposed to a download or write that failed.
const NEEDS_CHOICE_STAGES = new Set(["resolve", "validate"]);

// Newer version of an installed recipe, or null: one already on disk (an
// upload or URL fetch not yet applied) first, since the homeowner chose
// it; else the catalog's. The list and the catalog read report the same
// catalog version; whichever arrived first answers.
export function _recipeUpdateVersion(slug) {
  return (
    this._recipesList?.staged?.[slug] ||
    this._recipesList?.updates?.[slug] ||
    this._recipesCatalog?.updates?.[slug] ||
    null
  );
}

// A recipe archive was just uploaded or fetched by URL. A newer or the
// same version of an installed recipe is applied at once with the
// install's choices; anything else (a new recipe, an older version) goes
// through the wizard, where nothing is written until the homeowner says.
// Either way it happens on the recipe's own page, which is not the one on
// screen when the archive was dropped in the chat, or a dashboard archive
// on the Recipes page.
export async function _applyStagedRecipe(staged) {
  // The archive may carry a new picture under a slug already drawn.
  forgetRecipePreview(this, staged?.slug);
  await this._loadRecipesList();
  if (!staged?.slug) return;
  const entry = (this._recipesList?.available || []).find(
    (r) => r.slug === staged.slug,
  );
  const page = isDashboardRecipe(entry) ? "dashboards" : "recipes";
  if (this._setActiveTab && this._activeTab !== page) {
    this._setActiveTab(page);
    this._showSidebar = false;
  }
  await this._openRecipeWizard(staged.slug);
  if (staged.relation === "newer" || staged.relation === "same") {
    await this._runRecipeUpdate(staged.slug, {
      staged: true,
      version: staged.version,
      reinstall: staged.relation === "same",
    });
  }
}

// `staged` applies the bundle on disk rather than downloading the
// catalog's; without options it is used whenever one is waiting. The stream
// is never resubscribed: on reconnect that would run the update again. A
// dropped connection ends the wait instead of leaving the spinner on.
export async function _runRecipeUpdate(slug, opts = {}) {
  if (!slug || this._recipesBusy) return;
  const staged = opts.staged ?? Boolean(this._recipesList?.staged?.[slug]);
  const version = opts.version || this._recipeUpdateVersion(slug);
  this._recipesBusy = true;
  this._recipeUpdateSlug = slug;
  this._recipeUpdateNotice = null;
  let result = null;
  let unsub = null;
  let onDisconnect = null;
  const connection = this.hass.connection;
  try {
    await new Promise((resolve, reject) => {
      onDisconnect = () =>
        reject(
          new Error(
            this._t(
              "recipes_update_connection_lost",
              "Lost the connection to Home Assistant. The update may still finish: check the recipe once it's back.",
            ),
          ),
        );
      connection.addEventListener?.("disconnected", onDisconnect);
      connection
        .subscribeMessage(
          (evt) => {
            const payload = evt?.event;
            if (payload?.type === "result") {
              result = payload.result;
              resolve();
            }
          },
          {
            type: "selora_ai/recipes/update_stream",
            slug,
            ...(staged ? { staged: true } : {}),
          },
          { resubscribe: false },
        )
        .then((u) => {
          unsub = u;
        })
        .catch(reject);
    });
  } catch (err) {
    result = {
      ok: false,
      stage_reached: "definition",
      punch_list: [{ message: err?.message || String(err) }],
    };
  } finally {
    connection.removeEventListener?.("disconnected", onDisconnect);
    if (unsub) {
      try {
        unsub();
      } catch (e) {
        console.debug("update_stream unsub failed", e);
      }
    }
    this._recipesBusy = false;
    this._recipeUpdateSlug = null;
  }

  if (result?.ok) {
    this._recipeUpdateNotice = {
      slug,
      ok: true,
      message: interpolate(
        opts.reinstall
          ? this._t("recipes_update_reinstalled", "Reinstalled v{version}.")
          : this._t("recipes_update_done", "Updated to v{version}."),
        { version: version || "" },
      ),
    };
  } else if (NEEDS_CHOICE_STAGES.has(result?.stage_reached)) {
    this._recipeUpdateNotice = {
      slug,
      ok: false,
      message: interpolate(
        this._t(
          "recipes_update_needs_choice",
          "v{version} needs a choice the current install didn't make. Reconfigure to finish the update.",
        ),
        { version: version || "" },
      ),
    };
  } else {
    const reasons = (result?.punch_list || [])
      .map((item) => item.message)
      .filter(Boolean)
      .join(" ");
    this._recipeUpdateNotice = {
      slug,
      ok: false,
      message:
        `${this._t("recipes_update_failed", "The update didn't complete.")} ${reasons}`.trim(),
    };
  }
  // Either way the bundle on disk may now be the new version, and on success
  // the record is: reload both so the Overview reads the current state. The
  // catalog is forced — its cached `updates` would keep offering this one.
  forgetRecipePreview(this, slug);
  await Promise.all([this._loadRecipesList(), this._loadRecipesCatalog(true)]);
  if (this._recipeWizardSlug !== slug) return;
  if (result?.ok) {
    // The page stays as it is and only its words change: reopening it
    // would empty and reload it under the "Updated" notice.
    await this._refreshRecipeWizardDetail(slug);
    return;
  }
  // The wizard must start again from the new version's needs.
  const notice = this._recipeUpdateNotice;
  await this._openRecipeWizard(slug);
  this._recipeUpdateNotice = notice;
}

// Re-read an open recipe's manifest and package after it changed on disk,
// without the reset (and the empty page) of opening it again.
export async function _refreshRecipeWizardDetail(slug) {
  try {
    const detail = await this.hass.callWS({
      type: "selora_ai/recipes/get",
      slug,
    });
    if (this._recipeWizardSlug === slug) this._recipeWizardDetail = detail;
  } catch (err) {
    console.debug("Failed to refresh recipe detail", err);
  }
  this._loadRecipePackage?.(slug, true);
}
