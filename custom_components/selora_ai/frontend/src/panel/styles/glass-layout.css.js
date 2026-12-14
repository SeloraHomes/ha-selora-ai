import { css } from "lit";

import { each } from "../../shared/styles/glass.css.js";

/* What the panel's layout needs for the glass (shared/styles/glass.css.js)
   to read as glass: light behind it, and no opaque layer
   left between that light and the panes. The panes themselves are styled
   there, not here. */
export const glassLayoutStyles = css`
  /* Glass over a flat colour shows nothing, so the shell gets a warm ambient
     light of its own for the blur to pick up: amber, never the theme's
     background, so the panel keeps Selora's gold whatever the theme paints
     behind HA's dashboards. The base colour is the theme's, pulled toward
     warm black so a blue-black theme does not tint the glass blue. */
  :host([dark]) {
    background:
      radial-gradient(
        ellipse 70% 45% at 50% 0%,
        rgba(251, 191, 36, 0.09),
        transparent 70%
      ),
      radial-gradient(
        ellipse 55% 45% at 90% 100%,
        rgba(245, 158, 11, 0.08),
        transparent 70%
      ),
      radial-gradient(
        ellipse 45% 40% at 5% 65%,
        rgba(253, 230, 138, 0.05),
        transparent 70%
      ),
      color-mix(in srgb, var(--primary-background-color, #18181b) 82%, #1c1406);
  }
  /* Light mode: the same light, brighter, on the theme's background warmed
     toward cream, so white glass stands out from the page under it. */
  :host(:not([dark])) {
    background:
      radial-gradient(
        ellipse 70% 45% at 50% 0%,
        rgba(251, 191, 36, 0.16),
        transparent 70%
      ),
      radial-gradient(
        ellipse 55% 45% at 90% 100%,
        rgba(245, 158, 11, 0.12),
        transparent 70%
      ),
      radial-gradient(
        ellipse 45% 40% at 5% 65%,
        rgba(253, 230, 138, 0.18),
        transparent 70%
      ),
      color-mix(in srgb, var(--primary-background-color, #fafafa) 88%, #f5e9d0);
  }

  /* The composer's row would otherwise cut a solid band through the light. */
  ${each([".chat-input-wrapper"])} {
    background: transparent;
  }

  /* The halos rise from the composer's edges. The flat page centres an
     ellipse on each edge, its inner half hidden under the opaque composer;
     glass would show that half through it, and cutting it off leaves the
     outer half as a band that floats off the edge wherever the composer is
     not exactly the height the area assumes. So here each halo is a dome
     anchored on the composer itself (.composer-wrap is its box: nothing
     else in it takes room), brightest where it meets the border. */
  ${each([".welcome-composer-area::before"])},
  ${each([".welcome-composer-area::after"])},
  ${each([".dock-composer-area::before"])},
  ${each([".dock-composer-area::after"])} {
    content: none;
  }
  ${each([".welcome-composer-area .composer-wrap"])} {
    --halo-width: 70%;
    --halo-height: 18px;
  }
  ${each([".dock-composer-area .composer-wrap"])} {
    --halo-width: 60%;
    --halo-height: 12px;
  }
  ${each([".composer-wrap::before"])},
  ${each([".composer-wrap::after"])} {
    content: "";
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    width: var(--halo-width, 60%);
    max-width: 520px;
    height: var(--halo-height, 12px);
    pointer-events: none;
    --halo:
      rgba(251, 191, 36, 0.5) 0%, rgba(245, 158, 11, 0.2) 35%,
      rgba(245, 158, 11, 0.05) 65%, transparent 100%;
  }
  ${each([".composer-wrap::before"])} {
    bottom: 100%;
    background: radial-gradient(ellipse 50% 100% at 50% 100%, var(--halo));
  }
  ${each([".composer-wrap::after"])} {
    top: 100%;
    background: radial-gradient(ellipse 50% 100% at 50% 0%, var(--halo));
  }

  /* The user bubble's base rule is !important (it beats inline theme
     overrides), so the glass has to restate it the same way. */
  ${each([".bubble.user"])} {
    background:
      var(--g-sheen) 100% 0 / 250% 100% no-repeat,
      var(--g-fill) !important;
    border-color: var(--g-border) !important;
    color: var(--primary-text-color) !important;
  }

  /* ---- Lists (automations, scenes, recently deleted) ----
     The bordered table becomes a stack of cards, one per row. A flat page
     paints the list a card colour and clips it (layout.css.js); with separate
     cards that would show as a slab behind them and cut their shadows off. */
  ${each([".automations-list"])} {
    background: transparent;
    overflow: visible;
    border: none;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  ${each([".auto-row"])},
  ${each([".section-card .auto-row"])},
  ${each([".auto-row:last-child"])} {
    border: 1px solid var(--g-border);
    border-radius: 14px;
  }
  ${each([".auto-row .auto-row-main"])} {
    border-radius: 13px;
  }
  ${each([".auto-row.expanded .auto-row-main"])} {
    border-radius: 13px 13px 0 0;
  }
  /* The row's hover was a tint on its header, a grey rectangle inside the
     card; the whole card takes the light instead. */
  ${each([".auto-row .auto-row-main:hover"])} {
    background: transparent;
  }

  /* A settings card's border is its glass edge, and a recipe page's panes'
     (their glass is on ::before, which draws no border). */
  ${each([".section-card"])},
  ${each([".wizard-main"])},
  ${each([".need-rail"])} {
    border-color: var(--g-border);
  }

  /* A role card's border says where it stands: keep that colour on the glass. */
  ${each([".role-card.waiting"])} {
    --g-border: color-mix(in srgb, #f59e0b 36%, transparent);
  }
  ${each([".role-card.select"])} {
    --g-border: color-mix(in srgb, var(--selora-accent) 36%, transparent);
  }
  ${each([".role-card.missing"])} {
    --g-border: color-mix(in srgb, #ef4444 32%, transparent);
  }

  /* ---- Strips that mix in the card colour: opaque bands across glass ---- */
  ${each([".recipe-tile-media"])} {
    background: var(--selora-glass-tint);
    border-bottom-color: var(--selora-glass-border);
  }
  ${each([".dash-card-media"])} {
    border-bottom-color: var(--selora-glass-border);
  }

  /* A <select> draws its chevron as a background image, so it takes a tint
     rather than the recipe's layered background. */
  ${each([".sort-select"])} {
    background-color: var(--selora-glass-tint);
    border-color: var(--selora-glass-border);
    box-shadow: var(--selora-glass-edges);
    -webkit-backdrop-filter: var(--selora-glass-blur);
    backdrop-filter: var(--selora-glass-blur);
  }
  ${each([".sort-select:hover"])},
  ${each([".sort-select:focus"])} {
    border-color: var(--selora-accent);
  }

  /* The jump highlight from the score breakdown ends on the opaque card
     colour, which would blink a solid slab before the glass came back. */
  ${each([".check-item-flash"])} {
    animation-name: check-item-flash-glass;
  }
  @keyframes check-item-flash-glass {
    0%,
    30% {
      background: rgba(251, 191, 36, 0.18);
    }
    100% {
      background: var(--selora-glass-tint);
    }
  }

  /* Entity tiles are Home Assistant cards, styled only through their own
     variables. --ha-card-backdrop-filter is honoured by cores that have it. */
  ${each([".selora-entity-grid > *"])} {
    --ha-card-background: var(--selora-glass-fill);
    --ha-card-border-color: var(--selora-glass-border);
    --ha-card-box-shadow:
      var(--selora-glass-edges), var(--selora-glass-depth-sm);
    --ha-card-backdrop-filter: var(--selora-glass-blur);
  }

  /* An issue's severity is a short rounded mark at its edge, not a bar
     cut through the glass card's corner. */
  ${each([".insight-card-severity"])} {
    flex-basis: 3px;
    margin: 12px 0 12px 10px;
    border-radius: 3px;
  }
`;
