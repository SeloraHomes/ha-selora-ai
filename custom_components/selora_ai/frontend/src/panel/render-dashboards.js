// The Dashboards page: the dashboards this home has, then a gallery of
// the ones it can get.
//
// A dashboard comes from a recipe that owns one (`isDashboardRecipe`),
// installed with the same wizard, updates and readiness check as any
// recipe; only the page differs. A dashboard is chosen by how it looks,
// so the gallery leads with its picture at full width, where the
// Recipes grid leads with the devices a recipe works with. An installed
// dashboard leaves the gallery for "Your dashboards", so it shows once.

import { html, nothing } from "lit";

import { interpolate } from "../shared/i18n.js";
import {
  brandLogo,
  cardState,
  catalogPending,
  dashboardPicture,
  filterItems,
  isDashboardRecipe,
  recipeBrands,
  recipeItems,
  renderSkeletonCards,
  renderUpdateButton,
  renderUpdateDone,
} from "./recipe-grid.js";

// The installed dashboards, then the gallery's (newest first).
export function dashboardSections(host, query = "") {
  const items = recipeItems(host).filter((i) => isDashboardRecipe(i.entry));
  const records = new Map(
    (host._recipesList?.installed || []).map((r) => [r.slug, r]),
  );
  const mine = items
    .filter((i) => i.installed)
    .map((i) => ({
      ...i,
      urlPath: records.get(i.entry.slug)?.owned_dashboard?.url_path || "",
      version: records.get(i.entry.slug)?.version || "",
    }));
  const available = items.filter((i) => !i.installed);
  const gallery = filterItems(available, "all", query).sort((a, b) =>
    String(b.entry.released || "").localeCompare(
      String(a.entry.released || ""),
    ),
  );
  return { mine, gallery, galleryTotal: available.length };
}

// One line on whether this home can show the dashboard: what it works
// with when ready, else the first thing it still needs.
export function readinessLine(host, entry) {
  const needs = entry.readiness?.needs || [];
  if (!needs.length) return null;
  const unmet = needs.filter((n) => !n.met);
  if (unmet.length) {
    return {
      ok: false,
      text: interpolate(host._t("dashboards_needs", "Needs {names}"), {
        names: unmet.map((n) => n.label).join(", "),
      }),
    };
  }
  return {
    ok: true,
    text: interpolate(host._t("dashboards_works_with", "Works with {names}"), {
      names: needs.map((n) => n.label).join(", "),
    }),
  };
}

function _picture(host, entry, cls) {
  const src = dashboardPicture(host, entry);
  if (src === null) return html`<div class="${cls} skel-block"></div>`;
  return src
    ? html`<img class=${cls} src=${src} alt="" loading="lazy" />`
    : html`<div class="${cls} is-blank">
        <ha-icon
          icon=${entry.owned_dashboard?.icon || "mdi:view-dashboard-outline"}
        ></ha-icon>
      </div>`;
}

function _renderMine(host, item, open, navigate) {
  const { entry, update, urlPath, version } = item;
  const manage = () => open(entry, true);
  const newer = update ? host._recipeUpdateVersion?.(entry.slug) : "";
  return html`
    <div class="dash-mine">
      <button
        class="dash-mine-thumb"
        type="button"
        tabindex="-1"
        @click=${() => (urlPath ? navigate(`/${urlPath}`) : manage())}
      >
        ${_picture(host, entry, "dash-mine-img")}
      </button>
      <div class="dash-mine-body">
        <div class="dash-mine-title-row">
          <span class="dash-mine-title">${entry.title}</span>
          ${
            version
              ? html`<span class="dash-mine-version">v${version}</span>`
              : ""
          }
        </div>
        ${
          renderUpdateDone(host, entry.slug) ||
          (update
            ? renderUpdateButton(
                host,
                entry,
                open,
                "recipe-tile-status is-update dash-update-pill",
                {
                  label: html`<ha-icon icon="mdi:arrow-up-circle"></ha-icon> ${
                      newer
                        ? interpolate(
                            host._t(
                              "recipes_update_button",
                              "Update to v{version}",
                            ),
                            { version: newer },
                          )
                        : host._t("recipes_action_update", "Update")
                    }`,
                },
              )
            : entry.tagline
              ? html`<div class="dash-mine-tagline">${entry.tagline}</div>`
              : "")
        }
      </div>
      <div class="dash-mine-actions">
        <button class="btn btn-outline" type="button" @click=${manage}>
          ${host._t("dashboards_manage", "Manage")}
        </button>
        ${
          urlPath
            ? html`<button
                class="btn btn-primary"
                type="button"
                @click=${() => navigate(`/${urlPath}`)}
              >
                ${host._t("dashboards_open", "Open")}
                <ha-icon icon="mdi:arrow-right"></ha-icon>
              </button>`
            : ""
        }
      </div>
    </div>
  `;
}

function _renderGalleryCard(host, item, open) {
  const { entry } = item;
  const { action } = cardState(item);
  const line = readinessLine(host, entry);
  const brands = recipeBrands(entry);
  const staging = host._recipesStagingSlug === entry.slug;
  const go = () => open(entry, false);
  const label =
    action === "details"
      ? host._t("recipes_action_details", "Details")
      : host._t("recipes_card_install_button", "Install");
  return html`
    <div
      class="dash-card ${staging ? "is-staging" : ""}"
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
      <div class="dash-card-media">
        ${_picture(host, entry, "dash-card-img")}
        ${
          staging
            ? html`<ha-icon
                class="dash-card-spinner icon-spin"
                icon="mdi:loading"
              ></ha-icon>`
            : ""
        }
      </div>
      <div class="dash-card-body">
        <div class="dash-card-title">${entry.title}</div>
        ${
          entry.tagline || entry.description
            ? html`<div class="dash-card-tagline">
                ${entry.tagline || entry.description}
              </div>`
            : ""
        }
        <div class="dash-card-footer">
          ${
            line
              ? html`<span
                  class="dash-card-fit ${line.ok ? "is-ok" : "is-missing"}"
                >
                  ${
                    brands.length
                      ? html`<span class="dash-card-logos"
                          >${brands.map(brandLogo)}</span
                        >`
                      : html`<ha-icon
                          icon=${
                            line.ok
                              ? "mdi:check-circle-outline"
                              : "mdi:alert-circle-outline"
                          }
                        ></ha-icon>`
                  }
                  <span class="dash-card-fit-text">${line.text}</span>
                </span>`
              : html`<span></span>`
          }
          <button
            class="btn ${action === "details" ? "btn-outline" : "btn-primary"} dash-card-action"
            type="button"
            tabindex="-1"
            @click=${(e) => {
              e.stopPropagation();
              go();
            }}
          >
            ${label}
          </button>
        </div>
      </div>
    </div>
  `;
}

const _COUNT_KEY = "selora_ai.dashboards.installed";

function _owned(host) {
  return (host._recipesList?.installed || []).filter(
    (r) => r.owned_dashboard && Object.keys(r.owned_dashboard).length,
  );
}

// How many dashboards this home had when the list was last read, kept
// in the browser so the next visit's placeholder has the page's shape
// before the list answers.
export function rememberDashboardCount(host) {
  try {
    localStorage.setItem(_COUNT_KEY, String(_owned(host).length));
  } catch {
    /* no storage: the placeholder falls back to the gallery */
  }
}

function _rememberedCount() {
  try {
    const n = Number.parseInt(localStorage.getItem(_COUNT_KEY) ?? "", 10);
    return Number.isFinite(n) && n >= 0 ? n : null;
  } catch {
    return null;
  }
}

// While the page loads, what the placeholder should stand for: `rows`,
// the installed dashboards not drawn yet, and `cards`, whether the
// gallery is all there will be. Until the installed list answers, the
// count from the last visit stands in; on a first visit, the gallery.
export function loadingShape(host, mine) {
  if (!host._recipesListFetched) {
    const n = _rememberedCount();
    return n ? { rows: n, cards: false } : { rows: 0, cards: true };
  }
  const owned = _owned(host);
  const drawn = new Set(mine.map((i) => i.entry.slug));
  return {
    rows: owned.filter((r) => !drawn.has(r.slug)).length,
    cards: owned.length === 0,
  };
}

function _renderSkeletonRows(count) {
  return Array.from(
    { length: count },
    () =>
      html`<div class="dash-mine is-skeleton">
        <div class="dash-mine-thumb skel-block"></div>
        <div class="dash-mine-body">
          <span class="skel skel-title"></span>
          <span class="skel skel-short"></span>
        </div>
        <div class="dash-mine-actions">
          <span class="skel skel-btn"></span>
          <span class="skel skel-btn"></span>
        </div>
      </div>`,
  );
}

function _renderGalleryEmpty(host, query, installed) {
  let text;
  if (query.trim()) {
    text = host._t("dashboards_no_matches", "No dashboards match your search.");
  } else if (installed) {
    // Nothing is missing, so this is a note, not an empty box.
    return html`<p class="dash-all-installed">
      <ha-icon icon="mdi:check-circle-outline"></ha-icon>
      ${host._t(
        "dashboards_all_installed",
        "You have every dashboard in the catalog.",
      )}
    </p>`;
  } else {
    text = host._t("dashboards_empty", "No dashboards in the catalog yet.");
  }
  return html`<div class="catalog-loading">${text}</div>`;
}

// `open(entry, installed)` opens a recipe's page (downloading it first
// when needed); `navigate(path)` goes to a dashboard; `actions` are the
// header's buttons, shared with the Recipes page.
export function renderDashboardsPage(host, { open, navigate, actions, error }) {
  const query = host._dashboardsSearch || "";
  const { mine, gallery, galleryTotal } = dashboardSections(host, query);
  const pending = !gallery.length && !query.trim() && catalogPending(host);
  const shape = pending ? loadingShape(host, mine) : null;
  const skeletonRows = shape?.rows || 0;
  return html`
    <div class="recipes-root dashboards-root">
      <div class="recipes-header">
        <div class="recipes-h1">
          ${host._t("dashboards_title", "Dashboards")}
        </div>
        <div class="recipes-header-actions">${actions}</div>
      </div>
      <p class="recipes-intro">
        ${host._t(
          "dashboards_intro",
          "Complete dashboards, built around your devices in one step.",
        )}
      </p>
      ${error}
      ${
        mine.length || skeletonRows
          ? html`<section class="dash-section">
              <h2 class="dash-section-title">
                ${host._t("dashboards_yours", "Your dashboards")}
              </h2>
              <div
                class="dash-mine-list"
                role=${skeletonRows ? "status" : nothing}
                aria-label=${
                  skeletonRows
                    ? host._t("recipes_catalog_fetching", "Fetching catalog…")
                    : nothing
                }
              >
                ${mine.map((item) => _renderMine(host, item, open, navigate))}
                ${_renderSkeletonRows(skeletonRows)}
              </div>
            </section>`
          : ""
      }
      <section class="dash-section">
        ${
          mine.length && galleryTotal
            ? html`<h2 class="dash-section-title">
                ${host._t("dashboards_gallery", "Get a dashboard")}
              </h2>`
            : ""
        }
        ${
          galleryTotal > 4
            ? html`<div class="filter-input-wrap recipes-search">
                <ha-icon icon="mdi:magnify"></ha-icon>
                <input
                  type="text"
                  placeholder=${host._t(
                    "dashboards_search_placeholder",
                    "Search dashboards",
                  )}
                  .value=${query}
                  @input=${(e) => {
                    host._dashboardsSearch = e.target.value;
                  }}
                />
              </div>`
            : ""
        }
        ${
          pending
            ? shape?.cards
              ? renderSkeletonCards(host, "dashboard", 3)
              : ""
            : gallery.length
              ? html`<div class="dash-gallery">
                  ${gallery.map((item) => _renderGalleryCard(host, item, open))}
                </div>`
              : _renderGalleryEmpty(host, query, mine.length)
        }
      </section>
    </div>
  `;
}
