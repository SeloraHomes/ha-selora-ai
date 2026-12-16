// Opening a recipe from a link (/selora-ai/recipes/<slug>, a dashboard's
// "Change devices", a recipe pill): the panel's own methods, attached to
// its prototype.

// Deep-link entry point (marketing site → /selora-ai/recipes/<slug>).
// The bundle may not be on disk yet — if the slug isn't staged
// locally, fetch it from the catalog first so the wizard opens on
// the Overview instead of failing to load the manifest.
export async function _openRecipeFromDeepLink(slug) {
  // A link from a dashboard lands on a panel that has only just asked for
  // the list. Decided before it arrives, an installed recipe looks
  // missing: it is downloaded again and its wizard opens without the
  // devices and settings it was installed with.
  if (this._recipesListLoading) await this._recipesListLoading;
  else if (!this._recipesListFetched) await this._loadRecipesList();
  const staged = (this._recipesList?.available || []).some(
    (r) => r.slug === slug,
  );
  if (staged) {
    this._openRecipeWizard(slug);
    return;
  }
  // Not on disk — stage it from the catalog by slug.
  await this._loadRecipesCatalog();
  const find = () =>
    (this._recipesCatalog?.recipes || []).find((r) => r.slug === slug);
  let entry = find();
  // The cached catalog may predate a recipe this deep link points at
  // (marketing links to freshly-published recipes). Force a fresh
  // fetch and re-check before falling through to the error path.
  if (!entry) {
    await this._loadRecipesCatalog(true);
    entry = find();
  }
  if (entry?.package_url) {
    // _installFromCatalogEntry stages the tarball then opens the
    // wizard for the staged slug on success.
    await this._installFromCatalogEntry(entry);
    return;
  }
  // Unknown slug — open anyway so the wizard surfaces the load error
  // rather than silently doing nothing.
  this._openRecipeWizard(slug);
}
