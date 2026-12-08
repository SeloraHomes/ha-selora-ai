// The dashboard helper, loaded on every Home Assistant page
// (`dashboard_display.py`). On a recipe dashboard that asks for them it:
//
// - hides Home Assistant's sidebar and toolbar (full screen), with a small
//   button in the top-right corner to bring them back and hide them
//   again. Escape brings them back too, unless it was pressed in a dialog
//   or a text field, which it closes or clears. Leaving is remembered per browser
//   and dashboard, so a desktop that left is not put back on its next
//   visit, while a wall tablet stays full screen;
// - keeps the screen on while the dashboard is visible;
// - brings this browser back to it after some idle minutes on another
//   page, if it is the dashboard this browser shows full screen;
// - adds the bundled fonts the dashboard lists to the page (a browser
//   ignores `@font-face` inside a card's shadow root);
// - for administrators, adds a link at the bottom of every recipe's
//   dashboard back to that recipe in Selora AI, where its devices change
//   (editing the dashboard itself would be undone by the next Reconfigure).
//
// Everywhere else it does nothing: it asks the integration which
// dashboards want what, and re-checks on every navigation. Its words come
// from the integration in the person's language.

import {
  dashboardOf,
  escapeLeaves,
  fontUrls,
  isEditing,
  recipeLink,
  returnTarget,
  wantsFullscreen,
} from "./display.js";

const LEFT_KEY = (dashboard) => `selora_display_left:${dashboard}`;
const HOME_KEY = "selora_display_home";
const REFRESH_MS = 30_000;
const IDLE_CHECK_MS = 15_000;

const HIDE = [
  [
    "main",
    `ha-sidebar { display: none !important; }
     ha-drawer { --mdc-drawer-width: 0px; --ha-drawer-width: 0px; }`,
  ],
  [
    "drawer",
    `.sidebar-shell, .mdc-drawer, .mdc-drawer-scrim { display: none !important; }
     .app-content, .mdc-drawer-app-content { padding-left: 0 !important; margin-left: 0 !important; }`,
  ],
  [
    "toolbar",
    `app-header, app-toolbar, .header, ha-top-app-bar-fixed, .toolbar { display: none !important; }
     #view { min-height: 100vh !important; padding-top: 0 !important; margin-top: 0 !important; }`,
  ],
];

const ICON_ENTER =
  '<svg viewBox="0 0 24 24"><path d="M5 5h5V3H3v7h2V5m5 14H5v-5H3v7h7v-2m11-5h-2v5h-5v2h7v-7m-2-9v5h2V3h-7v2h5Z"/></svg>';
const ICON_EXIT =
  '<svg viewBox="0 0 24 24"><path d="M14 14h5v2h-3v3h-2v-5m-9 0h5v5H8v-3H5v-2m3-9h2v5H5V8h3V5m11 3v2h-5V5h2v3h3Z"/></svg>';

const BUTTON_CSS = `
  button {
    position: fixed;
    /* Top right, where a full screen control is looked for. With the
       menus shown, below Home Assistant's toolbar rather than over its
       buttons. */
    top: calc(12px + env(safe-area-inset-top, 0px));
    right: calc(12px + env(safe-area-inset-right, 0px));
    z-index: 10000;
    width: 40px;
    height: 40px;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0;
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 50%;
    background: rgba(0, 0, 0, 0.45);
    color: #fff;
    cursor: pointer;
    /* Faint enough to leave the dashboard alone, findable by someone
       looking for the way out. */
    opacity: 0.6;
    transition: opacity 0.2s ease;
    -webkit-backdrop-filter: blur(6px);
    backdrop-filter: blur(6px);
  }
  button.below-toolbar {
    top: calc(var(--header-height, 56px) + 12px + env(safe-area-inset-top, 0px));
  }
  button:hover, button:focus-visible { opacity: 1; }
  button[hidden] { display: none; }
  svg { width: 22px; height: 22px; fill: currentColor; }
`;

const store = {
  get(key) {
    try {
      return localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  },
  set(key, value) {
    try {
      if (value == null) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch (e) {
      /* private window: remembered for this page only */
    }
  },
};

const state = {
  dashboards: {},
  fontsUrl: "",
  fetchedAt: 0,
  fonts: new Set(),
  hidden: new Map(),
  retry: 0,
  wakeLock: null,
  lastInput: Date.now(),
  button: null,
  link: null,
  strings: {},
};

function hass() {
  return document.querySelector("home-assistant")?.hass;
}

function current() {
  return dashboardOf(location.pathname);
}

function settingsHere() {
  return state.dashboards[current()] || null;
}

function left(dashboard) {
  return store.get(LEFT_KEY(dashboard)) === "1";
}

function navigate(path) {
  history.pushState(null, "", path);
  window.dispatchEvent(
    new CustomEvent("location-changed", { detail: { replace: false } }),
  );
}

// ── Full screen ─────────────────────────────────────────────────────

function chromeRoots() {
  const main = document
    .querySelector("home-assistant")
    ?.shadowRoot?.querySelector("home-assistant-main")?.shadowRoot;
  return {
    main,
    drawer: main?.querySelector("ha-drawer")?.shadowRoot,
    toolbar: main
      ?.querySelector("ha-panel-lovelace")
      ?.shadowRoot?.querySelector("hui-root")?.shadowRoot,
  };
}

function hideChrome() {
  const roots = chromeRoots();
  let missing = false;
  for (const [name, css] of HIDE) {
    const root = roots[name];
    const node = state.hidden.get(name);
    if (node && root && node.getRootNode() === root) continue;
    if (!root) {
      missing = true;
      continue;
    }
    node?.remove();
    const style = document.createElement("style");
    style.textContent = css;
    root.appendChild(style);
    state.hidden.set(name, style);
  }
  // The dashboard's toolbar renders after navigation: look again, briefly.
  clearTimeout(state.retry);
  if (missing) state.retry = setTimeout(apply, 250);
}

function showChrome() {
  clearTimeout(state.retry);
  for (const node of state.hidden.values()) node.remove();
  state.hidden.clear();
}

function toggleButton() {
  if (state.button) return state.button;
  const host = document.createElement("div");
  host.id = "selora-display";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `<style>${BUTTON_CSS}</style><button type="button" hidden></button>`;
  const button = root.querySelector("button");
  button.addEventListener("click", onToggle);
  document.body.appendChild(host);
  state.button = button;
  return button;
}

function paintButton(settings, on) {
  if (!settings?.fullscreen || isEditing(location.search)) {
    if (state.button) state.button.hidden = true;
    return;
  }
  const button = toggleButton();
  button.hidden = false;
  button.classList.toggle("below-toolbar", !on);
  button.innerHTML = on ? ICON_EXIT : ICON_ENTER;
  const label = on
    ? state.strings.dashboard_helper_show_menus || "Show Home Assistant's menus"
    : state.strings.dashboard_helper_full_screen || "Full screen";
  button.title = label;
  button.setAttribute("aria-label", label);
}

// ── Link back to the recipe ─────────────────────────────────────────

const LINK_CSS = `
  display: block;
  padding: 18px 16px 28px;
  text-align: center;
  font-size: 13px;
  color: var(--secondary-text-color);
  text-decoration: none;
  opacity: 0.8;
`;

function paintLink(settings) {
  const link = recipeLink(
    settings,
    {
      isAdmin: Boolean(hass()?.user?.is_admin),
      editing: isEditing(location.search),
    },
    state.strings,
  );
  const view = chromeRoots().toolbar?.getElementById?.("view");
  clearTimeout(state.linkRetry);
  if (!link || !view) {
    state.link?.remove();
    state.link = null;
    // The dashboard renders after navigation: look again, for a while.
    if (link && (state.linkTries = (state.linkTries || 0) + 1) <= 20) {
      state.linkRetry = setTimeout(() => paintLink(settingsHere()), 250);
    }
    return;
  }
  state.linkTries = 0;
  // The view re-renders on navigation: put the link back after it.
  if (!state.link) {
    state.link = document.createElement("a");
    state.link.style.cssText = LINK_CSS;
    state.link.addEventListener("click", (event) => {
      event.preventDefault();
      showChrome();
      navigate(state.link.getAttribute("href"));
    });
  }
  state.link.setAttribute("href", link.href);
  state.link.textContent = link.label;
  if (state.link.previousElementSibling !== view) view.after(state.link);
}

function onKey(event) {
  if (!escapeLeaves(event, event.composedPath())) return;
  const dashboard = current();
  if (!wantsFullscreen(settingsHere(), fullscreenContext(dashboard))) return;
  onToggle();
}

function onToggle() {
  const dashboard = current();
  const leaving = !left(dashboard);
  store.set(LEFT_KEY(dashboard), leaving ? "1" : null);
  if (leaving) {
    if (store.get(HOME_KEY) === dashboard) store.set(HOME_KEY, null);
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  } else if (document.fullscreenEnabled && !document.fullscreenElement) {
    // Only a press may ask for the browser's own full screen.
    document.documentElement.requestFullscreen?.().catch(() => {});
  }
  apply();
}

function fullscreenContext(dashboard) {
  return { editing: isEditing(location.search), left: left(dashboard) };
}

// ── Screen wake ─────────────────────────────────────────────────────

async function keepAwake(on) {
  if (!on || document.visibilityState !== "visible") {
    const lock = state.wakeLock;
    state.wakeLock = null;
    await lock?.release?.().catch(() => {});
    return;
  }
  if (state.wakeLock || !navigator.wakeLock) return;
  try {
    state.wakeLock = await navigator.wakeLock.request("screen");
    state.wakeLock.addEventListener?.("release", () => {
      state.wakeLock = null;
    });
  } catch (e) {
    /* refused (battery saver, no permission): the screen sleeps as usual */
  }
}

// ── Fonts ───────────────────────────────────────────────────────────

function loadFonts(settings) {
  for (const { id, href } of fontUrls(settings, state.fontsUrl, state.fonts)) {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    link.dataset.seloraFont = id;
    document.head.appendChild(link);
    state.fonts.add(id);
  }
}

// ── Idle return ─────────────────────────────────────────────────────

function checkIdle() {
  const target = returnTarget({
    home: store.get(HOME_KEY),
    dashboards: state.dashboards,
    current: current(),
    idleMs: Date.now() - state.lastInput,
  });
  if (target) {
    state.lastInput = Date.now();
    navigate(target);
  }
}

function onInput() {
  state.lastInput = Date.now();
}

// ── Wiring ──────────────────────────────────────────────────────────

function apply() {
  const dashboard = current();
  const settings = settingsHere();
  const on = wantsFullscreen(settings, fullscreenContext(dashboard));
  if (on) {
    hideChrome();
    if (settings.return_after) store.set(HOME_KEY, dashboard);
  } else {
    showChrome();
  }
  paintButton(settings, on);
  state.linkTries = 0;
  paintLink(settings);
  if (settings) loadFonts(settings);
  keepAwake(Boolean(settings?.keep_awake));
}

async function refresh() {
  const connection = hass()?.connection;
  if (!connection) return false;
  try {
    const answer = await connection.sendMessagePromise({
      type: "selora_ai/dashboards/display",
      language: hass()?.language || "en",
    });
    state.dashboards = answer?.dashboards || {};
    state.fontsUrl = answer?.fonts_url || "";
    state.strings = answer?.strings || {};
    state.fetchedAt = Date.now();
  } catch (e) {
    // An older integration without the command, or the connection
    // dropped: keep what was known.
  }
  return true;
}

async function onNavigate() {
  // A recipe installed or removed since the last look shows up here.
  if (Date.now() - state.fetchedAt > REFRESH_MS) await refresh();
  apply();
}

async function start() {
  // Home Assistant sets up its connection after this script runs.
  while (!(await refresh())) {
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  apply();
  window.addEventListener("location-changed", onNavigate);
  window.addEventListener("popstate", onNavigate);
  window.addEventListener("keydown", onKey);
  document.addEventListener("visibilitychange", () =>
    keepAwake(Boolean(settingsHere()?.keep_awake)),
  );
  for (const type of ["pointerdown", "keydown", "wheel", "touchstart"]) {
    window.addEventListener(type, onInput, { passive: true, capture: true });
  }
  setInterval(checkIdle, IDLE_CHECK_MS);
}

if (!window.__seloraDashboards) {
  window.__seloraDashboards = true;
  start();
}
