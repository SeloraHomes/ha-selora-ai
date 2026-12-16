// Removing a downloaded recipe that was never installed: an archive
// uploaded or fetched by URL that someone no longer wants. It is offered
// on the recipe's page only where it changes something: a recipe the
// catalog does not list leaves the panel; an upload of one it does, at
// another version, gives way to the catalog's. A catalog recipe opened
// for its wizard is downloaded too, but removing that copy would change
// nothing anyone sees. An installed recipe goes with Uninstall, which
// takes its package and dashboard along.

import { html } from "lit";

import { forgetRecipePreview } from "./recipe-grid.js";

// "remove", "use_catalog", or null when there is nothing to offer.
export function discardOffer(host, slug) {
  const list = host._recipesList;
  if ((list?.installed || []).some((r) => r.slug === slug)) return null;
  const local = (list?.available || []).find((m) => m.slug === slug);
  if (!local) return null;
  const listed = (host._recipesCatalog?.recipes || []).find(
    (e) => e.slug === slug,
  );
  if (!listed) return "remove";
  return listed.version && listed.version !== local.version
    ? "use_catalog"
    : null;
}

export function renderDiscardButton(host, slug) {
  const offer = discardOffer(host, slug);
  if (!offer) return "";
  return html`<button
      class="btn ${offer === "remove" ? "btn-danger" : "btn-outline"}"
      type="button"
      @click=${() => host._discardRecipe(slug)}
      ?disabled=${host._recipesBusy}
    >
      ${
        offer === "remove"
          ? host._t("recipes_discard_button", "Remove")
          : host._t("recipes_discard_use_catalog", "Use the catalog's version")
      }
    </button>
    ${
      host._recipeDiscardError
        ? html`<span class="overview-actions-hint is-error" role="alert"
            >${host._recipeDiscardError}</span
          >`
        : ""
    }`;
}

// Prototype-assigned to the panel. Goes back to the page the recipe was
// opened from.
export async function _discardRecipe(slug) {
  if (!slug || this._recipesBusy) return;
  this._recipesBusy = true;
  this._recipeDiscardError = null;
  try {
    await this.hass.callWS({ type: "selora_ai/recipes/discard", slug });
    forgetRecipePreview(this, slug);
    if (this._recipeWizardSlug === slug) this._closeRecipeWizard();
    await this._loadRecipesList();
  } catch (err) {
    this._recipeDiscardError = err?.message || String(err);
  } finally {
    this._recipesBusy = false;
  }
}
