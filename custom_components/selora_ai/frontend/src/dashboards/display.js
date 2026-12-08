// What the dashboard helper decides, kept free of the page so it can be
// tested. `selora-dashboards.js` applies the answers.
//
// `settings` is what `selora_ai/dashboards/display` returns for one
// dashboard: { fullscreen, keep_awake, return_after, fonts }.

const FONT_ID = /^[a-z0-9-]+$/;

// The dashboard a path shows: its first segment ("/packers-fan/lambeau"
// is "packers-fan").
export function dashboardOf(pathname) {
  return (pathname || "").split("/")[1] || "";
}

// Home Assistant marks a dashboard being edited with `?edit=1`.
export function isEditing(search) {
  return new URLSearchParams(search || "").has("edit");
}

// Full screen applies on a dashboard that asks for it, unless it is
// being edited or this browser chose to leave it (`left`).
export function wantsFullscreen(settings, { editing, left }) {
  return Boolean(settings?.fullscreen) && !editing && !left;
}

// The stylesheet URLs of the fonts a dashboard lists, skipping any id
// that is not a plain slug and any already on the page.
export function fontUrls(settings, fontsUrl, loaded = new Set()) {
  return (settings?.fonts || [])
    .filter((id) => FONT_ID.test(id) && !loaded.has(id))
    .map((id) => ({ id, href: `${fontsUrl}/${id}.css` }));
}

// The link at the bottom of a recipe's dashboard, back to its recipe in
// Selora AI, or null. Administrators only (no one else can change a
// recipe), and not while the dashboard is being edited.
export function recipeLink(settings, { isAdmin, editing }, strings = {}) {
  if (!settings?.slug || !isAdmin || editing) return null;
  const title = settings.title || settings.slug;
  const recipe = (
    strings.dashboard_helper_recipe_link || "{title} recipe"
  ).replace("{title}", title);
  const change = strings.dashboard_helper_change || "Change devices";
  return {
    href: `/selora-ai/dashboards/${encodeURIComponent(settings.slug)}`,
    label: `${recipe} · ${change} →`,
  };
}

// Whether an Escape press is for full screen. Escape also closes Home
// Assistant's dialogs and clears fields: a press from inside a dialog
// (whose focus is there while it is open) or a text field is theirs.
// `path` is the event's composedPath(), so it crosses shadow roots.
export function escapeLeaves(event, path) {
  if (event.key !== "Escape" || event.defaultPrevented) return false;
  return !path.some((node) => {
    const name = node?.localName || "";
    const role = node?.getAttribute?.("role") || "";
    return (
      name === "dialog" ||
      name.endsWith("-dialog") ||
      role === "dialog" ||
      role === "alertdialog" ||
      name === "input" ||
      name === "textarea" ||
      node?.isContentEditable === true
    );
  });
}

// Where an idle browser goes back to, or null. `home` is the dashboard
// this browser last showed full screen and has not chosen to leave; it
// comes back only from another page, after that dashboard's
// `return_after` minutes without input.
export function returnTarget({ home, dashboards, current, idleMs }) {
  if (!home || home === current) return null;
  const minutes = dashboards?.[home]?.return_after || 0;
  if (!minutes || !dashboards[home].fullscreen) return null;
  return idleMs >= minutes * 60_000 ? `/${home}` : null;
}
