// The dashboard a recipe owns, as the wizard shows it.
//
// A dashboard recipe may ship a picture of the finished dashboard
// (`dashboard.preview`); `recipes/get` sends it inline as
// `detail.preview`, so it shows before anything is installed. The
// overview puts it first, since the picture is what the recipe is; the
// last step leads with the dashboard too, the picture (when there is
// one) and the way into it. A recipe that owns no dashboard (a theme)
// may ship a picture of its own (`preview`), shown the same way.

import { html } from "lit";

import { interpolate } from "../shared/i18n.js";

function _alt(host, title) {
  return interpolate(
    host._t("recipes_owned_dashboard_preview_alt", "The {title} dashboard"),
    { title },
  );
}

// Step 1: the picture above what the recipe creates, or above what it
// installed. Once installed (`urlPath` and `open` given) a dashboard's
// picture opens the dashboard. Nothing when the recipe ships no picture.
export function renderDashboardPreview(host, urlPath = "", open = null) {
  const detail = host._recipeWizardDetail;
  if (!detail?.preview) return "";
  const owned = detail.manifest?.owned_dashboard;
  if (!owned) {
    return html`
      <figure class="dashboard-preview-figure">
        <img
          class="dashboard-preview"
          src=${detail.preview}
          alt=${detail.manifest?.title || ""}
        />
      </figure>
    `;
  }
  if (urlPath && open) {
    return html`<button
      class="dashboard-preview-link"
      type="button"
      title=${host._t("recipes_owned_dashboard_open", "Open dashboard")}
      @click=${() => open(`/${urlPath}`)}
    >
      <img
        class="dashboard-preview"
        src=${detail.preview}
        alt=${_alt(host, owned.title)}
      />
    </button>`;
  }
  return html`
    <figure class="dashboard-preview-figure">
      <img
        class="dashboard-preview"
        src=${detail.preview}
        alt=${_alt(host, owned.title)}
      />
    </figure>
  `;
}

// Step 5: the installed dashboard, opened by its picture or the button.
// `open` navigates to it; `urlPath` is where the install wrote it.
export function renderOwnedDashboardOutcome(host, urlPath, open) {
  const detail = host._recipeWizardDetail;
  const owned = detail.manifest.owned_dashboard;
  const go = () => open(`/${urlPath}`);
  return html`
    <section class="owned-dashboard">
      ${
        detail.preview
          ? html`<button
              class="dashboard-preview-link"
              type="button"
              @click=${go}
            >
              <img
                class="dashboard-preview"
                src=${detail.preview}
                alt=${_alt(host, owned.title)}
              />
            </button>`
          : ""
      }
      <div class="owned-dashboard-row">
        <div class="owned-dashboard-icon">
          <ha-icon icon=${owned.icon || "mdi:view-dashboard"}></ha-icon>
        </div>
        <div class="owned-dashboard-title">
          ${interpolate(
            host._t(
              "recipes_owned_dashboard_ready",
              "Your {title} dashboard is ready.",
            ),
            { title: owned.title },
          )}
        </div>
        <button class="panel-btn primary" type="button" @click=${go}>
          ${host._t("recipes_owned_dashboard_open", "Open dashboard")}
          <ha-icon icon="mdi:arrow-right"></ha-icon>
        </button>
      </div>
    </section>
  `;
}
