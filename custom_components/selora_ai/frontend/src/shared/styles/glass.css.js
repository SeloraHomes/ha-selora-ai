import { css, unsafeCSS } from "lit";

/* Frosted glass, the panel's surface in both modes.

   One recipe for every pane — a translucent fill, a backdrop blur, light caught
   on the edges, a depth shadow, and on hover a band of light sweeping across —
   written once below. It reads --g-* properties; a variant (gold, danger, flat,
   raised, …) only sets some of them. A surface joins by being listed here: no
   template change, and its base stylesheet keeps its geometry.

   Three rules do the work, and the split is what keeps variants simple:
   - DEFAULTS sets every --g-* on each member, under :where() so any variant
     outranks it. Members set their own values rather than inherit them, or a
     button inside a gold card would turn gold.
   - PAINT applies the recipe. Each member keeps its own selector (no :is(),
     which would give every member the specificity of the most specific one),
     prefixed with the host in either mode (:host([dark]) or
     :host(:not([dark]))), which outranks the base rule it overrides and ties
     with a mode's own override, which the glass, coming last, then wins.
   - HOVER moves the sheen and swaps the lit values in.

   Nothing here names a colour that only works on one background: those are
   tokens, set per mode in design-tokens.css.js. */

/* ---- Members ---- */

const CHAT = [
  ".bubble.assistant:not(.bubble--approval):not(.bubble--spinner-only)",
  ".bubble.user",
  ".composer-styled",
  ".home-suggestion",
  ".typing-bubble",
];
const HEALTH = [
  ".score-breakdown",
  ".check-item",
  ".insights-tile",
  ".insight-card",
  ".insight-audit-card",
];
const CARDS = [".recipe-tile", ".dash-card", ".dash-mine"];
const TOOLBAR = [
  ".filter-row-secondary",
  ".sort-dir-toggle",
  ".filter-input-wrap",
];
const BUTTONS = [
  ".chat-jump-bottom",
  ".btn-outline",
  ".btn-accent",
  ".btn-warning",
  ".btn-danger",
  ".filter-row-action",
];
const POPOVERS = [
  ".burger-dropdown",
  ".modal-content",
  ".modal",
  ".composer-autocomplete",
  ".overflow-menu",
  ".score-bar",
];
/* A page's own panes, standing on the background: the recipe wizard's step
   rails (sticky, so glass on the element, which leaves their position alone),
   the add-a-recipe box, a recipe whose bundle went missing. */
const PANES = [
  ".step-rail",
  ".wizard-rail",
  ".install-disclosure",
  ".recipe-card",
];
/* Inside another pane. A blurring element is the backdrop root of everything
   in it, so a second blur would only smear the first: these take the fill and
   edges, no blur and no drop shadow. */
const FLAT = [
  ".audit-card",
  /* Cards inside a pane: a proposal in its reply, an automation's drawer and
     version history, the recipe wizard's tables and sections, the Usage and
     file-access lists. */
  ".automation-subcard",
  ".automation-detail-drawer",
  ".version-history",
  ".version-entry-card",
  ".match-table",
  ".role-card",
  ".overview-card",
  ".bucket",
  ".wizard-section",
  ".install-card",
  ".usage-sensor-list",
  ".file-access-file",
  ".file-access-points",
  /* An issue under a Health check: the check is its pane. */
  ".check-item .insight-card",
  /* A recipe's page: the requirement cards, the installation details, the
     wizard's steps. Its header is a card only where the page has not made
     it bare text (the overview, the compact step header). */
  ".need-card",
  ".need-integration",
  ".recipe-details-card",
  ".pi-stage",
  /* Bare inside an opened match row, which is its card there. */
  ".panel-shell:not(.match-detail .panel-shell)",
  ".wizard-header:not(.wizard-header-compact):not(.wizard-root-overview .wizard-header)",
  ".action-btn",
  ".burger-btn",
  ".row-action-btn",
  ".section-card .card",
  ".form-select",
  ".composer-attach",
];
/* Glass on a ::before, not on the element. backdrop-filter makes an element
   the containing block of its position:fixed descendants, and these hold some:
   a row's burger dropdown (burgerMenuAnchor), a settings card's dialogs, a
   recipe page's pickers. On the element they would open offset and clipped. */
const LAYERED = [".auto-row", ".section-card", ".wizard-main", ".need-rail"];

const DIRECT = [
  ...CHAT,
  ...HEALTH,
  ...CARDS,
  ...TOOLBAR,
  ...BUTTONS,
  ...POPOVERS,
  ...PANES,
  ...FLAT,
];
const MEMBERS = [...DIRECT, ...LAYERED];

/* These light up under the pointer. An open suggestion is not one: what it
   offers then is the button inside it. */
const LIT_CARDS = [".home-suggestion:not(.open)", ".recipe-tile", ".dash-card"];
const INTERACTIVE = [
  ...LIT_CARDS,
  ".check-item:not(.check-item-issues)",
  ".filter-row-secondary",
  ".sort-dir-toggle",
  ...BUTTONS,
  ".action-btn",
  ".burger-btn",
  ".row-action-btn",
  ".composer-attach",
];

/* ---- Variants ---- */

/* Hovered, but not while the pointer is on a button inside: the card and
   the button would light up together, two effects for one press. */
const HOVERED = `:hover:not(:disabled):not([disabled]):not(:has(:is(.btn, ${INTERACTIVE.join(
  ", ",
)}):hover))`;

/* Light sweeps over these too. Not a card (a suggestion, a recipe, a
   dashboard): its lit border is its effect, and a sweep on top would make two.
   The sweep is the buttons' and the toolbar's. */
const SWEPT = INTERACTIVE.filter((sel) => !LIT_CARDS.includes(sel));

const GOLD = [
  ".bubble.user",
  ".need-integration",
  ".home-suggestion.open",
  ".btn-accent",
  ".btn-warning",
  ".filter-row-action",
  ".action-btn--primary",
];
const DANGER = [".btn-danger", ".action-btn--danger"];
const RAISED = [
  ".bubble.assistant:not(.bubble--approval):not(.bubble--spinner-only)",
  ".bubble.user",
  ".composer-styled",
  ".typing-bubble",
  ...POPOVERS,
];
/* No border of their own: the edge is a 1px ring in the shadow, so the
   geometry their base rules size things by stays the same. */
const BORDERLESS = [
  ...HEALTH,
  ".audit-card",
  ".typing-bubble",
  ".overflow-menu",
  ".file-access-file",
  ".file-access-points",
];

/* Every member under the host in either mode. Written out per mode rather
   than as one :host(), so each keeps the specificity the base rules were
   written against; and per member (no :is(), which would give every member
   the specificity of the most specific one). */
const HOSTS = [":host([dark])", ":host(:not([dark]))"];
export const each = (selectors, suffix = "") =>
  unsafeCSS(
    HOSTS.flatMap((h) => selectors.map((s) => `${h} ${s}${suffix}`)).join(
      ",\n",
    ),
  );
const where = (selectors) =>
  unsafeCSS(
    HOSTS.map((h) => `${h} :where(${selectors.join(", ")})`).join(",\n"),
  );

const NO_SHADOW = "0 0 #0000";

export const sharedGlass = css`
  /* ---- DEFAULTS ---- */
  ${where(MEMBERS)} {
    --g-fill: var(--selora-glass-fill);
    --g-sheen: var(--selora-glass-sheen);
    --g-border: var(--selora-glass-border);
    --g-border-lit: var(--selora-glass-border-lit);
    --g-edges: var(--selora-glass-edges);
    --g-edges-lit: var(--selora-glass-edges-lit);
    --g-depth: var(--selora-glass-depth-sm);
    --g-glow: ${unsafeCSS(NO_SHADOW)};
    --g-glow-lit: ${unsafeCSS(NO_SHADOW)};
    --g-ring-width: 0px;
    --g-blur: var(--selora-glass-blur);
  }

  /* ---- Variants ---- */
  ${each(GOLD)} {
    --g-fill: var(--selora-glass-gold-fill);
    --g-sheen: var(--selora-glass-sheen-gold);
    --g-border: rgba(251, 191, 36, 0.45);
    --g-border-lit: var(--selora-accent);
    --g-edges: var(--selora-glass-edges-gold);
    --g-edges-lit: var(--selora-glass-edges-gold-lit);
    --g-glow-lit: 0 0 18px -6px rgba(251, 191, 36, 0.5);
  }
  ${each(DANGER)} {
    --g-fill: linear-gradient(
      180deg,
      rgba(239, 68, 68, 0.1) 0%,
      rgba(239, 68, 68, 0.03) 100%
    );
    --g-border: rgba(239, 68, 68, 0.45);
    --g-border-lit: rgba(239, 68, 68, 0.85);
  }
  ${each(RAISED)} {
    --g-depth: var(--selora-glass-depth);
  }
  ${each(POPOVERS)} {
    /* Text sits on these over anything: more body, less see-through. */
    --g-fill: var(--selora-glass-popover-fill);
  }
  ${each(FLAT)} {
    --g-blur: none;
    --g-depth: ${unsafeCSS(NO_SHADOW)};
  }
  ${each(BORDERLESS)} {
    --g-ring-width: 1px;
  }

  /* Per-surface tuning: only values, never the recipe. */
  ${each([".composer-styled"])} {
    --g-border: rgba(251, 191, 36, 0.5);
  }
  ${each([".composer-styled:focus-within"])} {
    --g-border: rgba(251, 191, 36, 0.55);
    --g-edges: var(--selora-glass-edges-gold);
    --g-glow: 0 0 0 1px rgba(251, 191, 36, 0.14);
  }
  ${each([".filter-row-secondary"])},
  ${each([".sort-dir-toggle"])},
  ${each([".filter-input-wrap"])} {
    --g-border-lit: var(--selora-accent);
  }
  ${each([".filter-input-wrap:focus-within"])} {
    --g-border: var(--selora-accent);
  }
  ${each([".recipe-tile"])} {
    --g-border-lit: color-mix(in srgb, var(--tile-tint) 45%, transparent);
    --g-glow-lit: 0 10px 28px
      color-mix(in srgb, var(--tile-tint) 18%, transparent);
  }
  ${each([".dash-card"])} {
    --g-border-lit: color-mix(in srgb, var(--selora-accent) 45%, transparent);
    --g-glow-lit: 0 10px 28px rgba(0, 0, 0, 0.28);
  }
  /* Light mode keeps the page's gold pills solid: gold glass on a light page
     is near-invisible (buttons.css.js). The glass still lights and sweeps. */
  :host(:not([dark])) .btn-accent,
  :host(:not([dark])) .filter-row-action {
    --g-fill: var(--selora-accent);
    --g-border: var(--selora-accent);
    --g-border-lit: var(--selora-accent-light);
  }
  /* A bare icon in the composer until pointed at: then a pane of glass. */
  ${each([".composer-attach"])} {
    --g-fill: transparent;
    --g-border: transparent;
    --g-edges: ${unsafeCSS(NO_SHADOW)};
  }
  ${each([".composer-attach:hover:not(:disabled)"])} {
    --g-fill: var(--selora-glass-tint);
  }
  ${each([".action-btn"])} {
    --g-border-lit: rgba(251, 191, 36, 0.45);
  }
  ${each([".action-btn--primary"])} {
    --g-glow: 0 0 18px -6px rgba(251, 191, 36, 0.5);
    --g-glow-lit: 0 0 22px -4px rgba(251, 191, 36, 0.6);
    --g-border-lit: rgba(251, 191, 36, 0.8);
  }
  ${each([".action-btn--picked"])} {
    --g-border: rgba(251, 191, 36, 0.8);
  }
  ${each([".action-btn--danger.action-btn--picked"])} {
    --g-border: var(--error-color, #ef4444);
  }

  /* ---- PAINT ---- */
  ${each(DIRECT)},
  ${each(LAYERED, "::before")} {
    background:
      var(--g-sheen) 100% 0 / 250% 100% no-repeat,
      var(--g-fill);
    border-color: var(--g-border);
    box-shadow:
      0 0 0 var(--g-ring-width) var(--g-border),
      var(--g-edges),
      var(--g-depth),
      var(--g-glow);
    -webkit-backdrop-filter: var(--g-blur);
    backdrop-filter: var(--g-blur);
    /* Leaving has no sweep, so the sheen snaps back off-surface unseen. */
    transition:
      border-color 0.2s ease,
      box-shadow 0.2s ease,
      transform 0.22s var(--btn-ease, ease),
      opacity 0.2s ease;
  }
  ${each(LAYERED)} {
    position: relative;
    isolation: isolate;
  }
  /* Isolated, each layered pane is a stacking context: the one holding an
     open menu or dialog is lifted, or the panes after it would paint over it. */
  ${each(LAYERED, ":has(.burger-dropdown, .modal-overlay)")},
  ${each([".auto-row.menu-open"])} {
    z-index: 2;
  }
  ${each(LAYERED, "::before")} {
    content: "";
    position: absolute;
    inset: 0;
    z-index: -1;
    border-radius: inherit;
    border: none;
    pointer-events: none;
  }

  /* ---- HOVER ---- */
  ${each(INTERACTIVE, HOVERED)},
  ${each(INTERACTIVE, ":focus-visible")},
  ${each([".auto-row:not(.expanded):has(> .auto-row-main:hover)"])} {
    --g-border: var(--g-border-lit);
    --g-edges: var(--g-edges-lit);
    --g-glow: var(--g-glow-lit);
  }
  ${each(SWEPT, HOVERED)},
  ${each(SWEPT, ":focus-visible")},
  ${each([".auto-row:not(.expanded):has(> .auto-row-main:hover)::before"])} {
    background-position: 0 0;
    transition:
      var(--selora-glass-sweep),
      border-color 0.2s ease,
      box-shadow 0.2s ease,
      transform 0.22s var(--btn-ease, ease),
      opacity 0.2s ease;
  }
`;
