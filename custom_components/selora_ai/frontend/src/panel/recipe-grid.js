// The Recipes page: one grid, narrowed by search and filter chips.
// Recipes that own a dashboard live on the Dashboards page instead
// (`render-dashboards.js`); both read their entries from `recipeItems`.
//
// Every recipe shows once, as the same card wherever it is: the
// catalog's, plus downloaded ones the catalog does not list (uploaded
// from a file or URL). Installed recipes stay in place, marked, so a
// filter only narrows the grid and never moves a card somewhere else.
//
// A card is a media strip (the category's icon on the gold, or a
// dashboard's picture at the same height so the grid lines up; the
// brands a recipe works with lead over the icon), its
// pills (kind or category, then status), title, description, and a
// footer naming what it needs and the one thing to do. The status comes
// from the integration's readiness check (`recipes/readiness.py`), the
// same matcher the wizard uses, so a card never promises what the
// wizard then refuses.

import { html } from "lit";

const PAGE_SIZE = 12;

// Each category is told apart by its icon; every tile shares the
// Selora gold (`--tile-tint` and `--tile-ink`, set in `recipes.css.js`).
const _CATEGORY_ICON = {
  dashboard: "mdi:view-dashboard-outline",
  security: "mdi:lock-outline",
  safety: "mdi:shield-alert-outline",
  lighting: "mdi:lightbulb-outline",
  climate: "mdi:thermostat",
  comfort: "mdi:sofa-outline",
  energy: "mdi:lightning-bolt-outline",
  entertainment: "mdi:television-play",
  media: "mdi:speaker",
  kitchen: "mdi:fridge-outline",
  laundry: "mdi:washing-machine",
  bathroom: "mdi:shower",
  maintenance: "mdi:wrench-outline",
  outdoors: "mdi:tree-outline",
};
const _DEFAULT_ICON = "mdi:book-open-page-variant-outline";

export function isDashboardRecipe(entry) {
  return entry?.kind === "dashboard" || Boolean(entry?.owned_dashboard);
}

function _haystack(entry) {
  return [
    entry.title,
    entry.tagline,
    entry.description,
    entry.category,
    entry.category_title,
    ...(entry.tags || []),
    ...(entry.integration_brands || []).map((b) => b.title),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
}

// Every recipe once: the catalog's, then downloaded ones it does not
// list. A downloaded recipe borrows the catalog's category, and its own
// readiness (read from the home when the list loaded) wins over the
// catalog's.
export function recipeItems(host) {
  const available = host._recipesList?.available || [];
  const installed = new Set(
    (host._recipesList?.installed || []).map((r) => r.slug),
  );
  const local = new Map(available.map((m) => [m.slug, m]));
  const catalog = host._recipesCatalog?.recipes || [];
  const listed = new Set(catalog.map((e) => e.slug));
  const entries = [
    ...catalog.map((e) => {
      const mine = local.get(e.slug);
      return mine?.readiness ? { ...e, readiness: mine.readiness } : e;
    }),
    ...available.filter((m) => !listed.has(m.slug)),
  ];
  const categories = new Map(catalog.map((e) => [e.slug, e]));
  return entries.map((entry) => {
    const cat = categories.get(entry.slug);
    const withCategory =
      entry.category || !cat
        ? entry
        : {
            ...entry,
            category: cat.category,
            category_title: cat.category_title,
          };
    return {
      entry: withCategory,
      installed: installed.has(entry.slug),
      update: installed.has(entry.slug)
        ? Boolean(host._recipeUpdateVersion?.(entry.slug))
        : false,
    };
  });
}

// The filter chips: status, then kind, then each category present.
export function recipeFilters(items) {
  const categories = new Map();
  for (const { entry } of items) {
    if (entry.category) {
      categories.set(entry.category, entry.category_title || entry.category);
    }
  }
  return {
    installed: items.filter((i) => i.installed).length,
    updates: items.filter((i) => i.update).length,
    categories: [...categories]
      .sort((a, b) => a[1].localeCompare(b[1]))
      .map(([id, title]) => ({ id, title })),
  };
}

export function filterItems(items, filter, query) {
  const q = (query || "").trim().toLowerCase();
  return items.filter(({ entry, installed, update }) => {
    if (q && !_haystack(entry).includes(q)) return false;
    switch (filter) {
      case "installed":
        return installed;
      case "updates":
        return update;
      case undefined:
      case "":
      case "all":
        return true;
      default:
        return (
          filter.startsWith("category:") &&
          entry.category === filter.slice("category:".length)
        );
    }
  });
}

// Updates first, then newest.
export function sortItems(items) {
  return [...items].sort(
    (a, b) =>
      Number(b.update) - Number(a.update) ||
      String(b.entry.released || "").localeCompare(
        String(a.entry.released || ""),
      ),
  );
}

export function paginate(items, page) {
  const pages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const current = Math.min(Math.max(1, page || 1), pages);
  const start = (current - 1) * PAGE_SIZE;
  return { items: items.slice(start, start + PAGE_SIZE), page: current, pages };
}

// What a card says about the recipe: its status pill, its footer chip
// and its button.
export function cardState({ entry, installed, update }) {
  const needs = entry.readiness?.needs || [];
  const need = needs[0] || null;
  let status = null;
  if (update) status = "update";
  else if (installed) status = "installed";
  else if (entry.readiness?.ready) status = "ready";
  else if (need && !need.met)
    status = need.kind === "integration" ? "needs_integration" : "needs_device";
  const action = update
    ? "update"
    : installed
      ? "configure"
      : status === "needs_device" || status === "needs_integration"
        ? "details"
        : "install";
  return { status, need, action };
}

function _icon(entry) {
  const key = isDashboardRecipe(entry) ? "dashboard" : entry.category;
  return (
    entry.owned_dashboard?.icon ||
    entry.icon ||
    _CATEGORY_ICON[key] ||
    _DEFAULT_ICON
  );
}

// A dashboard recipe's picture: the one in its downloaded archive, which
// is what Install puts on the wall (an upload may be newer than the
// catalog), else the catalog's, which also stands in while the archive
// is read. Null while it is read and the catalog has none, so a page can
// hold the picture's place rather than show "no picture".
export function dashboardPicture(host, entry) {
  const local = _localPreview(host, entry.slug);
  return local || entry.preview_url || local;
}

// Read a recipe's picture from its archive again: a new archive was
// downloaded or uploaded under the same slug, or the old one removed.
export function forgetRecipePreview(host, slug) {
  if (!slug) return;
  host._recipePreviewAsked?.delete(slug);
  if (host._recipePreviews && slug in host._recipePreviews) {
    const { [slug]: _gone, ...rest } = host._recipePreviews;
    host._recipePreviews = rest;
  }
}

// A downloaded recipe's picture, read from its archive once.
function _localPreview(host, slug) {
  const known = host._recipePreviews?.[slug];
  if (known !== undefined) return known;
  const downloaded = (host._recipesList?.available || []).some(
    (m) => m.slug === slug,
  );
  if (!downloaded || !host.hass) return "";
  // Asked once per slug; the property is set outside this render, which
  // may not change properties.
  host._recipePreviewAsked ??= new Map();
  if (host._recipePreviewAsked.has(slug)) return null;
  const ask = {};
  host._recipePreviewAsked.set(slug, ask);
  const settle = (preview) => {
    // An answer about an archive forgotten meanwhile is the old picture.
    if (host._recipePreviewAsked.get(slug) !== ask) return;
    host._recipePreviews = { ...host._recipePreviews, [slug]: preview };
  };
  queueMicrotask(() => {
    host.hass
      .callWS({ type: "selora_ai/recipes/get", slug })
      .then((detail) => settle(detail?.preview || ""))
      .catch(() => settle(""));
  });
  return null;
}

function _strings(host) {
  return {
    all: host._t("recipes_filter_all", "All"),
    installed: host._t("recipes_filter_installed", "Installed"),
    updates: host._t("recipes_filter_updates", "Updates"),
    dashboard: host._t("recipes_dashboard_pill", "Dashboard"),
    status: {
      update: host._t("recipes_card_update_badge", "Update available"),
      installed: host._t("recipes_card_installed_badge", "Installed"),
      needs_device: host._t("recipes_status_needs_device", "Needs a device"),
      needs_integration: host._t(
        "recipes_status_needs_integration",
        "Needs an integration",
      ),
    },
    action: {
      install: host._t("recipes_card_install_button", "Install"),
      configure: host._t("recipes_card_configure_button", "Configure"),
      update: host._t("recipes_action_update", "Update"),
      details: host._t("recipes_action_details", "Details"),
    },
  };
}

export function renderFilterChips(host, counts) {
  const s = _strings(host);
  const active = host._recipesFilter || "all";
  const chip = (id, label, count) => html`
    <button
      class="recipe-chip ${active === id ? "active" : ""}"
      aria-pressed=${active === id}
      @click=${() => {
        // Pressing the active chip again lets go of it: back to all.
        host._recipesFilter = active === id ? "all" : id;
        host._catalogPage = 1;
      }}
    >
      ${label}${count ? html` <span class="recipe-chip-count">${count}</span>` : ""}
    </button>
  `;
  return html`
    <div class="recipe-chips" role="toolbar">
      ${chip("all", s.all)}
      ${counts.installed ? chip("installed", s.installed, counts.installed) : ""}
      ${counts.updates ? chip("updates", s.updates, counts.updates) : ""}
      ${
        counts.categories.length
          ? html`<span class="recipe-chips-divider" aria-hidden="true"></span>`
          : ""
      }
      ${counts.categories.map((c) => chip(`category:${c.id}`, c.title))}
    </div>
  `;
}

function _needLabel(need) {
  return need.kind === "device" && need.met && need.count
    ? `${need.count} ${need.label}`
    : need.label;
}

// The brands a recipe works with (`integration_brands`, from its roles
// and integrations), so someone with an LG fridge spots the LG recipes.
export function recipeBrands(entry) {
  // A built-in integration such as `wake_on_lan` comes back with its
  // domain for a title: it is a protocol, not a brand anyone owns.
  return (entry.integration_brands || [])
    .filter((b) => b?.domain && b.title && b.title !== b.domain)
    .slice(0, 3);
}

export function brandLogo(brand) {
  return html`<img
    class="recipe-brand-logo"
    src=${`https://brands.home-assistant.io/_/${brand.domain}/icon@2x.png`}
    alt=""
    loading="lazy"
    @error=${(e) => {
      e.target.style.display = "none";
    }}
  />`;
}

// The strip: a dashboard's picture (its brands in the corner), else the
// brands it works with, else its category's icon.
function _renderMedia(entry, picture, icon) {
  const brands = recipeBrands(entry);
  if (picture) {
    return html`<div class="recipe-tile-media">
      <img src=${picture} alt="" loading="lazy" />
      ${
        brands.length
          ? html`<div class="recipe-tile-corner">${brands.map(brandLogo)}</div>`
          : ""
      }
    </div>`;
  }
  if (brands.length) {
    return html`<div class="recipe-tile-media has-brands">
      <div class="recipe-tile-logos">${brands.map(brandLogo)}</div>
      <div class="recipe-tile-brand-names">
        ${brands.map((b) => b.title).join(" · ")}
      </div>
    </div>`;
  }
  return html`<div class="recipe-tile-media">
    <span class="recipe-tile-icon"><ha-icon icon=${icon}></ha-icon></span>
  </div>`;
}

// An Update button runs the update where it is. Only an update that
// needs a choice the install never made opens the recipe's page, where
// the notice says what and Reconfigure finishes it.
export async function updateInPlace(host, entry, open) {
  await host._runRecipeUpdate(entry.slug);
  const notice = host._recipeUpdateNotice;
  if (notice?.slug === entry.slug && !notice.ok) open(entry, true);
}

// The tick that draws itself in once an update landed, and its words.
export function renderUpdateDoneMark() {
  return html`<span class="update-done-mark" aria-hidden="true"
    ><svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7"></path></svg
  ></span>`;
}

export function renderUpdateDone(host, slug) {
  const notice = host._recipeUpdateNotice;
  if (notice?.slug !== slug || !notice.ok) return null;
  return html`<span class="update-done" role="status"
    >${renderUpdateDoneMark()}${notice.message}</span
  >`;
}

// An Update button: "Updating…" with a spinner while this one runs. A
// tile is focused as a whole, so its button leaves the tab order.
export function renderUpdateButton(
  host,
  entry,
  open,
  cls,
  { inTile, label } = {},
) {
  const running = host._recipeUpdateSlug === entry.slug;
  return html`<button
    class=${cls}
    type="button"
    tabindex=${inTile ? "-1" : "0"}
    ?disabled=${host._recipesBusy}
    @click=${(e) => {
      e.stopPropagation();
      updateInPlace(host, entry, open);
    }}
  >
    ${
      running
        ? html`<ha-icon class="icon-spin" icon="mdi:loading"></ha-icon>
            ${host._t("recipes_update_running", "Updating…")}`
        : label || host._t("recipes_action_update", "Update")
    }
  </button>`;
}

export function renderRecipeCard(host, item, open) {
  const { entry } = item;
  const s = _strings(host);
  const { status, need, action } = cardState(item);
  const icon = _icon(entry);
  const dashboard = isDashboardRecipe(entry);
  const picture = dashboard ? dashboardPicture(host, entry) : "";
  const staging = host._recipesStagingSlug === entry.slug;
  const go = () => open(entry, item.installed);
  const pill = dashboard ? s.dashboard : entry.category_title;
  return html`
    <div
      class="recipe-tile ${staging ? "is-staging" : ""}"
      role="button"
      tabindex="0"
      aria-busy=${staging ? "true" : "false"}
      @click=${go}
      @keydown=${(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          go();
        }
      }}
    >
      ${_renderMedia(entry, picture, icon)}
      <div class="recipe-tile-body">
        <div class="recipe-tile-pills">
          ${pill ? html`<span class="recipe-tile-kind">${pill}</span>` : html`<span></span>`}
          ${
            staging
              ? html`<ha-icon
                  class="recipe-tile-spinner icon-spin"
                  icon="mdi:loading"
                ></ha-icon>`
              : s.status[status]
                ? html`<span class="recipe-tile-status is-${status}">
                    ${status === "installed" ? html`<ha-icon icon="mdi:check"></ha-icon>` : ""}
                    ${s.status[status]}
                  </span>`
                : ""
          }
        </div>
        <div class="recipe-tile-title">${entry.title}</div>
        ${
          renderUpdateDone(host, entry.slug) ||
          (entry.tagline || entry.description
            ? html`<div class="recipe-tile-desc">
                ${entry.tagline || entry.description}
              </div>`
            : "")
        }
      </div>
      <div class="recipe-tile-footer">
        ${
          need
            ? html`<span class="recipe-need ${need.met ? "is-met" : ""}">
                <ha-icon
                  icon=${need.met ? "mdi:check-circle-outline" : "mdi:circle-outline"}
                ></ha-icon>
                ${_needLabel(need)}
              </span>`
            : html`<span></span>`
        }
        ${
          action === "update"
            ? renderUpdateButton(
                host,
                entry,
                open,
                "btn btn-primary recipe-tile-action",
                { inTile: true },
              )
            : html`<button
                class="btn btn-outline recipe-tile-action"
                tabindex="-1"
                @click=${(e) => {
                  e.stopPropagation();
                  go();
                }}
              >
                ${s.action[action]}
              </button>`
        }
      </div>
    </div>
  `;
}

// The catalog is on its way: nothing to show yet, and not because the
// catalog is empty. The page reads the installed recipes before it asks
// for the catalog, so "not fetched yet" counts as loading too.
export function catalogPending(host) {
  if (host._recipesCatalog?.recipes?.length) return false;
  if (host._recipesCatalogError) return false;
  return Boolean(
    host._recipesBusy ||
    host._recipesCatalogBusy ||
    !host._recipesCatalogFetched,
  );
}

const _SKELETON_LINES = html`
  <span class="skel skel-pill"></span>
  <span class="skel skel-title"></span>
  <span class="skel"></span>
  <span class="skel skel-short"></span>
`;

// Grey cards the shape of the real ones, so the page holds its layout
// while the catalog loads. `kind` is "recipe" or "dashboard".
export function renderSkeletonCards(host, kind, count) {
  const card =
    kind === "dashboard"
      ? html`<div class="dash-card is-skeleton">
          <div class="dash-card-media skel-block"></div>
          <div class="dash-card-body">
            <span class="skel skel-title"></span>
            <span class="skel"></span>
            <div class="dash-card-footer">
              <span class="skel skel-chip"></span>
              <span class="skel skel-btn"></span>
            </div>
          </div>
        </div>`
      : html`<div class="recipe-tile is-skeleton">
          <div class="recipe-tile-media">
            <span class="recipe-tile-icon skel"></span>
          </div>
          <div class="recipe-tile-body">${_SKELETON_LINES}</div>
          <div class="recipe-tile-footer">
            <span class="skel skel-chip"></span>
            <span class="skel skel-btn"></span>
          </div>
        </div>`;
  return html`<div
    class=${kind === "dashboard" ? "dash-gallery" : "recipe-grid"}
    role="status"
    aria-label=${host._t("recipes_catalog_fetching", "Fetching catalog…")}
  >
    ${Array.from({ length: count }, () => card)}
  </div>`;
}
