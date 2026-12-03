// The wizard's row for an integration a recipe downloads from the Home
// Assistant Marketplace, before it can be set up: "Install from the
// Marketplace", then "Restart Home Assistant". Once Home Assistant has
// loaded it, the row is the ordinary integration setup.
//
// The row runs before any device is picked (the backend never defers it),
// so the restart loses nothing: reopening the recipe afterwards runs it
// again from the top, and each step already done is a no-op.
//
// Pressing Install is the homeowner's confirmation for the download, so
// the row says plainly what it installs: third-party Python that runs
// inside Home Assistant.
import { html } from "lit";

import { interpolate } from "../shared/i18n.js";

// domain → { status: "downloading" | "restarting" | "error", error, warning }.
// Per wizard session; a reload reads the state from the backend again.
function _state(host, domain) {
  return (host._recipeMarketplace || {})[domain] || {};
}

function _busy(host, domain) {
  const { status } = _state(host, domain);
  return status === "downloading" || status === "restarting";
}

function _set(host, domain, value) {
  host._recipeMarketplace = {
    ...(host._recipeMarketplace || {}),
    [domain]: value,
  };
  host.requestUpdate?.();
}

// HA's router follows pushState plus location-changed, without a reload.
function _openMarketplace() {
  history.pushState(null, "", "/marketplace");
  window.dispatchEvent(new Event("location-changed"));
}

function _message(err) {
  return err?.body?.message || err?.message || err?.error || String(err);
}

async function _download(host, domain) {
  if (_busy(host, domain)) return;
  _set(host, domain, { status: "downloading" });
  try {
    await host.hass.callWS({
      type: "selora_ai/recipes/marketplace_download",
      slug: host._recipeWizardSlug,
      domain,
    });
    _set(host, domain, {});
    await host._refreshRecipePreview();
  } catch (err) {
    // The Marketplace installs only for someone who accepted its first-run
    // warning, in the Marketplace itself: the row links there.
    _set(host, domain, {
      status: "error",
      error: _message(err),
      warning: err?.code === "marketplace_warning",
    });
  }
}

async function _restart(host, domain) {
  if (_busy(host, domain)) return;
  _set(host, domain, { status: "restarting" });
  try {
    await host.hass.callWS({ type: "selora_ai/recipes/restart" });
  } catch (err) {
    // Home Assistant going down can drop the connection before the answer
    // arrives; only a refusal (the configuration check) is an error.
    if (err?.code === "restart_refused") {
      _set(host, domain, { status: "error", error: _message(err) });
    }
  }
}

/** Whether the item is an integration row still waiting on the Marketplace. */
export function waitsOnMarketplace(item) {
  const marketplace = item?.payload?.marketplace;
  return (
    item?.kind === "integration" &&
    item.status !== "ok" &&
    !!marketplace &&
    marketplace.state !== "available"
  );
}

/**
 * The row's panel. The shell argument is the wizard's panel frame:
 * (host, title, status, body, footer).
 */
export function renderMarketplacePanel(host, item, shell) {
  const domain = item.payload?.domain || "";
  const { repository, version, state } = item.payload.marketplace;
  const local = _state(host, domain);
  const needsRestart = state === "needs_restart";
  const busy = _busy(host, domain);

  const prose = needsRestart
    ? host._t(
        "recipes_marketplace_restart_prose",
        "{title} is downloaded. Home Assistant loads it after a restart, which stops automations for about a minute. Then open this recipe again to continue.",
      )
    : host._t(
        "recipes_marketplace_download_prose",
        "{title} comes from the Home Assistant Marketplace ({repository}, {version}). It is third-party code that runs inside Home Assistant.",
      );

  const label = needsRestart
    ? local.status === "restarting"
      ? host._t("recipes_marketplace_restarting", "Restarting…")
      : host._t("recipes_marketplace_restart_button", "Restart Home Assistant")
    : local.status === "downloading"
      ? host._t("recipes_marketplace_downloading", "Installing…")
      : host._t(
          "recipes_marketplace_download_button",
          "Install from the Marketplace",
        );

  return shell(
    host,
    item.title,
    local.status === "error" ? "failed" : item.status,
    html`
      <p class="panel-prose">
        ${interpolate(prose, { title: item.title, repository, version })}
      </p>
      ${local.status === "error" ? html`<div class="panel-error">${local.error}</div>` : ""}
    `,
    html`
      ${
        local.warning
          ? html`<button
              class="panel-btn"
              type="button"
              @click=${_openMarketplace}
            >
              <ha-icon icon="mdi:store"></ha-icon>
              ${host._t("recipes_marketplace_open_button", "Open the Marketplace")}
            </button>`
          : ""
      }
      <button
        class="panel-btn primary"
        type="button"
        ?disabled=${busy || host._recipesBusy}
        @click=${() => (needsRestart ? _restart(host, domain) : _download(host, domain))}
      >
        ${
          busy
            ? html`<span class="spinner"></span>`
            : html`<ha-icon
                icon=${needsRestart ? "mdi:restart" : "mdi:download"}
              ></ha-icon>`
        }
        ${label}
      </button>
    `,
  );
}
