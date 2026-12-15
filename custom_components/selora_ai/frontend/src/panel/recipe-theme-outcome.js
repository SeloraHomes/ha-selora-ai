// What a theme recipe's last step leads with: that the theme is
// installed, how to use it, and a way to use it now.
//
// A recipe never sets a theme for anyone (see docs/dev/theme-recipes.md),
// so "Use it on this device" is the person's own pick, made the way the
// profile's theme picker makes it: Home Assistant's `settheme` event,
// which keeps the choice in this browser only. With several themes there
// is no one to pick for them, so only the way to the profile is offered.

import { html } from "lit";

import { interpolate } from "../shared/i18n.js";

const PROFILE_PATH = "/profile/general";

export function applyThemeHere(host, name) {
  host.dispatchEvent(
    new CustomEvent("settheme", {
      detail: { theme: name },
      bubbles: true,
      composed: true,
    }),
  );
}

// `themes`: the names the install added (the result's `preview.themes`).
// `open` navigates inside Home Assistant. Nothing when there are none.
export function renderThemeOutcome(host, themes, open) {
  if (!themes?.length) return "";
  const title = host._recipeWizardDetail?.manifest?.title || themes[0];
  const only = themes.length === 1 ? themes[0] : null;
  const inUse = only && host.hass?.selectedTheme?.theme === only;
  return html`
    <section class="owned-dashboard">
      <div class="owned-dashboard-row">
        <div class="owned-dashboard-icon">
          <ha-icon icon="mdi:palette-outline"></ha-icon>
        </div>
        <div class="owned-dashboard-title">
          ${interpolate(
            host._t("recipes_theme_ready", "{title} is installed."),
            { title },
          )}
        </div>
      </div>
      <p class="step-prose">
        ${host._t(
          "recipes_theme_how",
          "Pick it under Theme in your profile, then choose Auto, Light or Dark. Everyone in the home picks their own theme.",
        )}
      </p>
      <div class="owned-dashboard-row">
        ${
          only
            ? html`<button
                class="panel-btn primary"
                type="button"
                ?disabled=${inUse}
                @click=${() => {
                  applyThemeHere(host, only);
                  host.requestUpdate?.();
                }}
              >
                ${
                  inUse
                    ? host._t("recipes_theme_in_use", "In use on this device")
                    : host._t("recipes_theme_use", "Use it on this device")
                }
                <ha-icon
                  icon=${inUse ? "mdi:check" : "mdi:brush-variant"}
                ></ha-icon>
              </button>`
            : ""
        }
        <button
          class="panel-btn ${only ? "secondary" : "primary"}"
          type="button"
          @click=${() => open(PROFILE_PATH)}
        >
          ${host._t("recipes_theme_open_profile", "Open your profile")}
          <ha-icon icon="mdi:account-circle-outline"></ha-icon>
        </button>
      </div>
    </section>
  `;
}
