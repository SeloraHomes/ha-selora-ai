import { css } from "lit";

export const automationsStyles = css`
  /* Automations list (table-like rows) */
  .automations-list {
    border: 1px solid var(--selora-zinc-700);
    border-radius: 12px;
  }
  .auto-row:first-child .auto-row-main {
    border-radius: 12px 12px 0 0;
  }
  .auto-row:last-child .auto-row-main {
    border-radius: 0 0 12px 12px;
  }
  .auto-row:only-child .auto-row-main {
    border-radius: 12px;
  }
  .auto-row {
    border-bottom: 1px solid var(--selora-zinc-700);
  }
  .auto-row:last-child {
    border-bottom: none;
  }
  /* Dim the status-carrying bits of a disabled row (toggle, last-run,
     description) but NOT the action buttons or the burger menu — opacity on a
     wrapper also fades its fixed-position dropdown, which made the open menu
     see-through on disabled rows. Target the elements explicitly instead of
     fading a whole control wrapper. */
  .auto-row.disabled .auto-row-icon,
  .auto-row.disabled .toggle-switch,
  .auto-row.disabled .auto-row-last-run,
  .auto-row.disabled .auto-row-desc,
  .auto-row.disabled .auto-row-mobile-meta {
    opacity: 0.5;
  }
  .auto-row.highlighted {
    animation: highlightRow 3s ease;
  }
  .card.fading-out {
    animation: fadeOutCard 0.6s ease forwards;
    pointer-events: none;
  }
  .auto-row-main {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 16px;
    cursor: pointer;
    transition: background 0.15s;
  }
  .auto-row-main:hover {
    /* Subtle tint over the row's surface — a flat % of the text color reads
       gently in both themes, unlike --secondary-background-color which is a
       heavy medium-gray on the light card surface. */
    background: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
  }
  /* An expanded row is already "open" — its header shouldn't keep flashing the
     hover highlight (it only collapses on click). Drop the hover background so
     the expanded card reads as a calm, settled surface. */
  .auto-row.expanded .auto-row-main:hover {
    background: transparent;
  }
  /* Trailing controls: the toggle sits alongside the action buttons on desktop,
     replicating the flat row (toggle | run | menu). On mobile they restack (see
     the media query) so the toggle drops under the button pair. */
  .auto-row-actions {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-shrink: 0;
  }
  .auto-row-btns {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .auto-row-btns:empty {
    display: none;
  }
  /* The Enable/Disable dropdown item is a mobile-only stand-in for the inline
     toggle (which is hidden on mobile). Desktop keeps the inline toggle, so
     the dropdown item stays hidden there. */
  .burger-item-toggle {
    display: none;
  }
  /* Icon + name travel as one unit. The group is what the row centers (rows are
     routinely taller than their text — the trailing buttons set the height), and
     inside the group the icon pins to the top, which is the title's line box.
     Aligning the icon against the row itself instead leaves it above the title
     on any row whose height does not come from the text. */
  .auto-row-lead {
    display: flex;
    align-items: flex-start;
    gap: var(--auto-row-lead-gap, 12px);
    flex: 1;
    min-width: 0;
  }
  .auto-row-name {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .auto-row-title {
    font-size: 14px;
    font-weight: 500;
    /* Explicit, so the leading icon slot can be sized to the same box (20px)
       and land on the title's optical center. */
    line-height: 20px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .auto-row-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    /* The pills are shorter than the title's line box; pinning the row to that
       height keeps the title (and the icon aligned to it) from shifting down
       when a shorter-but-padded pill is the tallest thing on the line. */
    min-height: 20px;
  }
  /* Leading row icon — a fixed slot as tall as the title's line box (20px), so
     the glyph sits on the title's optical center whether or not a description
     follows. Without the fixed height it centers on whatever the name column
     adds up to, which is the midpoint between title and description. */
  .auto-row-icon {
    --mdc-icon-size: 18px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 18px;
    height: 20px;
  }
  .needs-attention-pill {
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
    border-radius: 12px;
    background: #d32f2f;
    color: #fff;
    white-space: nowrap;
    flex-shrink: 0;
    cursor: pointer;
  }
  .needs-attention-pill:hover {
    background: #c62828;
  }
  .stale-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
    line-height: 1;
    border-radius: 12px;
    background: transparent;
    color: #f59e0b;
    border: 1px solid rgba(245, 158, 11, 0.4);
    white-space: nowrap;
    flex-shrink: 0;
    cursor: help;
  }
  .stale-pill ha-icon {
    --mdc-icon-size: 12px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 12px;
    height: 12px;
  }
  /* Mobile-only "Disabled" marker. On desktop the inline toggle already shows
     enabled/disabled state; on mobile the toggle moves into the burger menu,
     so without this a disabled row is indistinguishable from an enabled one. */
  .disabled-pill {
    display: none;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
    line-height: 1;
    border-radius: 12px;
    background: transparent;
    color: var(--secondary-text-color);
    border: 1px solid var(--divider-color);
    white-space: nowrap;
    flex-shrink: 0;
  }
  .disabled-pill ha-icon {
    --mdc-icon-size: 12px;
    width: 12px;
    height: 12px;
  }
  .selora-ai-mark {
    --mdc-icon-size: 12px;
    color: var(--selora-accent);
    flex-shrink: 0;
    opacity: 0.9;
  }
  /* Marks a scene that HA (or another integration) owns rather than Selora.
     Sits inline on the title line at every width — on mobile it wraps onto its
     own line with the other pills, so the leading icon keeps a single, stable
     slot next to the title instead of sharing a column with a badge. Its line
     box stays under the title's 20px so it never pushes the title down. */
  .ha-native-pill {
    font-size: 10px;
    font-weight: 700;
    line-height: 16px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    background: var(--secondary-background-color);
    color: var(--secondary-text-color);
    padding: 0 6px;
    border-radius: 4px;
    flex-shrink: 0;
  }
  /* Marks a row installed by a recipe (managed outside the panel). Neutral
     accent tint so it reads as informational, not a warning like stale/error. */
  .recipe-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    max-width: 220px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
    line-height: 1;
    border-radius: 12px;
    background: color-mix(in srgb, var(--selora-accent) 14%, transparent);
    color: var(--selora-accent);
    border: 1px solid color-mix(in srgb, var(--selora-accent) 40%, transparent);
    white-space: nowrap;
    flex-shrink: 0;
    cursor: help;
  }
  /* When the row records the installing recipe's slug the pill is a link
     into the Recipes tab — signal interactivity and lift the accent tint. */
  .recipe-pill.recipe-pill-link {
    cursor: pointer;
    transition:
      background 0.12s ease,
      border-color 0.12s ease;
  }
  .recipe-pill.recipe-pill-link:hover {
    background: color-mix(in srgb, var(--selora-accent) 24%, transparent);
    border-color: color-mix(in srgb, var(--selora-accent) 60%, transparent);
  }
  .recipe-pill.recipe-pill-link:focus-visible {
    outline: 2px solid var(--selora-accent);
    outline-offset: 1px;
  }
  .recipe-pill .recipe-pill-name {
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .recipe-pill ha-icon {
    --mdc-icon-size: 12px;
    width: 12px;
    height: 12px;
    flex-shrink: 0;
  }
  .auto-row-desc {
    font-size: 12px;
    color: var(--secondary-text-color);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* Why a search hit matched, when the row's own title and description say
     nothing the query names — a device, an area, or an entity it targets. */
  .auto-row-match {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    max-width: 100%;
    margin-top: 3px;
    font-size: 11px;
    color: var(--selora-accent, var(--secondary-text-color));
    opacity: 0.85;
  }
  .auto-row-match ha-icon {
    --mdc-icon-size: 12px;
    width: 12px;
    height: 12px;
    flex-shrink: 0;
  }
  .auto-row-match-text {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* When expanded the full description shows in the card body, so hide the
     header's clamped copy to avoid duplication. Use visibility (not display)
     so it still reserves its one line — the header keeps its collapsed height
     and the icon/toggle/buttons stay put instead of drifting on expand. */
  .auto-row.expanded .auto-row-desc {
    visibility: hidden;
  }
  /* Full, un-clamped description shown at the top of the expanded card body.
     The header row keeps its single-line clamped .auto-row-desc so the header
     never changes height (and its controls never drift) on expand. */
  .auto-row-full-desc {
    font-size: 13px;
    line-height: 1.5;
    color: var(--secondary-text-color);
    padding: 0 4px 12px;
  }
  .auto-row-last-run {
    font-size: 12px;
    color: var(--secondary-text-color);
    white-space: nowrap;
    flex-shrink: 0;
    position: relative;
    cursor: default;
  }
  .auto-row-last-run .setting-tooltip {
    display: none;
    position: absolute;
    bottom: calc(100% + 8px);
    right: 0;
    left: auto;
    transform: none;
    width: auto;
    white-space: nowrap;
    padding: 10px 12px;
    background: var(--card-background-color, #1e1e1e);
    color: var(--primary-text-color);
    font-size: 12px;
    font-weight: 400;
    line-height: 1.5;
    border-radius: 8px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4);
    z-index: 10;
    pointer-events: none;
  }
  .auto-row-last-run .setting-tooltip::after {
    content: "";
    position: absolute;
    top: 100%;
    left: auto;
    right: 12px;
    transform: none;
    border: 6px solid transparent;
    border-top-color: var(--card-background-color, #1e1e1e);
  }
  .auto-row-last-run:hover .setting-tooltip {
    display: block;
  }
  .auto-row-expand {
    padding: 14px 16px 16px;
  }
  /* Scene desired-state list: one tile per entity, showing the state the
     scene sets. Laid out like a dashboard — the same auto-fill track sizing
     the chat entity grid uses — so a multi-room scene reads as a few rows of
     tiles rather than one tall column. */
  .scene-ent-hint {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    margin-bottom: 10px;
    border-radius: 8px;
    background: var(--selora-accent-soft, rgba(245, 184, 64, 0.1));
    border: 1px solid var(--selora-accent-border, rgba(245, 184, 64, 0.25));
    font-size: 12px;
    color: var(--primary-text-color);
  }
  .scene-ent-hint ha-icon {
    --mdc-icon-size: 16px;
    color: var(--selora-accent);
    flex-shrink: 0;
  }
  .scene-edit-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-top: 12px;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--card-background-color, rgba(255, 255, 255, 0.03));
    border: 1px solid var(--selora-accent-border, rgba(245, 184, 64, 0.3));
  }
  .scene-edit-bar-msg {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    font-weight: 600;
    color: var(--primary-text-color);
  }
  .scene-edit-bar-msg ha-icon {
    --mdc-icon-size: 16px;
    color: var(--selora-accent);
  }
  .scene-edit-bar-actions {
    display: flex;
    gap: 8px;
  }
  .scene-ent-list {
    display: grid;
    /* Same track sizing as .selora-entity-grid, including the 280px cap:
       a lone tile must not stretch to the full card width while tiles in a
       denser row sit at ~260px. */
    grid-template-columns: repeat(auto-fill, minmax(240px, 280px));
    gap: 10px;
    align-items: start;
  }
  /* On a phone a capped track leaves dead space beside a lone tile, and
     there is never room for a second column anyway. */
  @media (max-width: 600px) {
    .scene-ent-list {
      grid-template-columns: minmax(0, 1fr);
    }
  }
  /* Area headers break the tile flow, so they take the whole row. */
  .scene-ent-area {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 2px 2px 0;
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--secondary-text-color);
  }
  .scene-ent-area:not(:first-child) {
    margin-top: 6px;
  }
  .scene-ent-area ha-icon {
    --mdc-icon-size: 14px;
    width: 14px;
    height: 14px;
  }
  /* Each tile is a single-entity .selora-entity-grid. Override the chat
     grid's auto-fill columns + vertical margin so the lone tile fills
     its cell, which the list above has already sized. */
  .scene-ent-tile {
    min-width: 0;
    margin: 0;
    grid-template-columns: minmax(0, 1fr);
  }
  /* A tile outside the editor (a chat proposal) is a preview of a scene
     nobody has saved yet — block taps so it cannot drive the real device.
     In the editor the tile IS the control: its service calls are rerouted
     into the scene's desired state. */
  .scene-ent-tile--forced {
    pointer-events: none;
  }
  .scene-ent-tile:empty {
    display: block;
    min-height: 56px;
    border-radius: 12px;
    border: 1px solid var(--selora-zinc-700);
    background: var(--card-background-color, rgba(255, 255, 255, 0.03));
    animation: scene-skel-pulse 1.2s ease-in-out infinite;
  }
  @keyframes scene-skel-pulse {
    0%,
    100% {
      opacity: 0.45;
    }
    50% {
      opacity: 0.85;
    }
  }
  .last-run-prefix {
    display: none;
  }
  .auto-row-mobile-meta {
    display: none;
  }
  @media (max-width: 600px) {
    .auto-row-main {
      align-items: flex-start;
      /* Tighter gaps so the icon + toggle + action buttons leave more width
         for the name column on narrow screens. */
      gap: 8px;
      --auto-row-lead-gap: 8px;
    }
    /* Push the pills (recipe / stale / needs-attention) onto their own wrapped
       line instead of letting them share — and steal — the title's width. The
       title keeps its content width (so the sparkle mark stays inline next to
       it) and wraps at word boundaries instead of one character at a time. */
    .auto-row-title-row {
      flex-wrap: wrap;
    }
    .auto-row-title {
      white-space: normal;
    }
    .recipe-pill,
    .stale-pill,
    .needs-attention-pill,
    .disabled-pill,
    .ha-native-pill {
      flex-basis: 100%;
      max-width: max-content;
    }
    .disabled-pill {
      display: inline-flex;
    }
    .auto-row-desc {
      white-space: normal;
    }
    /* Mobile already shows the full description in the header (unclamped
       above), so the expanded body copy would just duplicate it — and leaving
       the header desc visible keeps the mobile "Last run" meta from stranding
       with a gap. Hide the body copy and keep the header desc on expand. */
    .auto-row.expanded .auto-row-desc {
      visibility: visible;
    }
    .auto-row-full-desc {
      display: none;
    }
    .auto-row-actions {
      gap: 8px;
    }
    .auto-row-btns {
      gap: 8px;
    }
    /* Move the toggle into the burger menu: hide the inline toggle (only when
       the row actually has a menu to hold the Enable/Disable item) and surface
       that dropdown item instead. Frees the width the toggle took on the header
       line. Rows without a menu keep their inline toggle. */
    .auto-row-actions.has-menu .toggle-switch {
      display: none;
    }
    .burger-item-toggle {
      display: flex;
    }
    /* Hide scene rows' duplicate desc — the same text already renders in
       .auto-row-mobile-meta below. Automations keep their actual
       description visible (different content from the mobile meta). */
    .auto-row-desc--meta-only {
      display: none;
    }
    .auto-row-last-run {
      display: none;
    }
    .auto-row-mobile-meta {
      display: flex;
      align-items: center;
      font-size: 11px;
      opacity: 0.45;
      color: var(--secondary-text-color);
      margin-top: 6px;
    }
    .auto-row-mobile-meta .card-chevron {
      position: absolute;
      right: 16px;
      bottom: 12px;
    }
    .auto-row-main {
      position: relative;
      padding-bottom: 8px;
    }
  }
  /* Row 1 — tabs (status filters) on the left, primary action on the
     right. Tabs use underline-style; the action button keeps its pill
     look. Borders bottom of the row gives the underline-tabs effect. */
  .filter-tabs-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-top: 12px;
    margin-bottom: 12px;
    border-bottom: 1px solid var(--divider-color);
    flex-wrap: wrap;
  }
  .filter-tabs {
    display: flex;
    align-items: center;
    gap: 2px;
    flex-wrap: wrap;
  }
  .filter-tab {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 14px;
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    font-family: inherit;
    font-size: 13px;
    font-weight: 500;
    color: var(--secondary-text-color);
    cursor: pointer;
    line-height: 1;
    margin-bottom: -1px;
    transition:
      color 0.2s,
      border-color 0.2s;
  }
  .filter-tab:hover {
    color: var(--primary-text-color);
  }
  .filter-tab.active {
    color: var(--selora-accent-text);
    border-bottom-color: var(--selora-accent);
  }
  :host(:not([dark])) .filter-tab.active {
    color: var(--primary-text-color);
  }
  .filter-tab-count::before {
    content: "(";
  }
  .filter-tab-count::after {
    content: ")";
  }
  /* Row 2 — filter input + sort select. */
  .filter-row {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 12px;
    flex-wrap: wrap;
  }
  /* Unified 36px control height across row 2. */
  .filter-row .filter-input-wrap,
  .filter-row .sort-select {
    box-sizing: border-box;
    height: 36px;
  }
  .filter-row .filter-input-wrap {
    padding: 0 12px;
  }
  .filter-row .sort-select {
    padding: 0 34px 0 14px;
  }
  .filter-tabs-actions {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 0;
    flex-shrink: 0;
  }
  .filter-row-secondary {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    height: 36px;
    padding: 0 14px;
    border-radius: 10px;
    border: 1px solid var(--selora-inner-card-border);
    background: var(--selora-inner-card-bg);
    color: var(--primary-text-color);
    font-size: 13px;
    font-weight: 500;
    font-family: inherit;
    line-height: 1;
    cursor: pointer;
    white-space: nowrap;
    box-sizing: border-box;
  }
  .filter-row-secondary:hover {
    border-color: var(--selora-accent);
  }
  .sort-group {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .sort-dir-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    box-sizing: border-box;
    width: 36px;
    height: 36px;
    border-radius: 10px;
    border: 1px solid var(--selora-inner-card-border);
    background: var(--selora-inner-card-bg);
    color: var(--primary-text-color);
    cursor: pointer;
    flex-shrink: 0;
    padding: 0;
  }
  .sort-dir-toggle:hover {
    border-color: var(--selora-accent);
  }
  .filter-row-action {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    height: 36px;
    padding: 0 16px;
    border-radius: 999px;
    border: 1px solid rgba(251, 191, 36, 0.35);
    background: rgba(251, 191, 36, 0.08);
    color: var(--selora-accent-text);
    font-size: 13px;
    font-weight: 500;
    font-family: inherit;
    line-height: 1;
    cursor: pointer;
    white-space: nowrap;
  }
  .filter-row-action:hover:not(:disabled) {
    background: rgba(251, 191, 36, 0.14);
    border-color: var(--selora-accent);
  }
  .filter-row-action:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  :host(:not([dark])) .filter-row-action {
    background: var(--selora-accent);
    border-color: var(--selora-accent);
    color: #000;
  }
  :host(:not([dark])) .filter-row-action:hover:not(:disabled) {
    background: var(--selora-accent-light);
    border-color: var(--selora-accent-light);
  }
  @media (max-width: 600px) {
    /* Row 1 — tabs and Bulk edit share one line. The icon-led tabs (Stale,
       Recently deleted) drop their words for the count, and Bulk edit
       drops its label for the icon, so the strip fits a phone without
       scrolling; it still scrolls if a translation runs long. */
    .filter-tabs-row {
      gap: 8px;
      flex-wrap: nowrap;
    }
    .filter-tabs {
      flex: 1 1 auto;
      min-width: 0;
      overflow-x: auto;
      flex-wrap: nowrap;
      scrollbar-width: none;
    }
    .filter-tab {
      flex: 0 0 auto;
      padding: 8px 10px;
    }
    .filter-tab ha-icon + .filter-tab-label {
      display: none;
    }
    .filter-tab ha-icon ~ .filter-tab-count::before,
    .filter-tab ha-icon ~ .filter-tab-count::after {
      content: none;
    }
    .filter-row-secondary-label {
      display: none;
    }
    .filter-tabs-actions .filter-row-secondary {
      padding: 0 11px;
    }
    /* Bulk mode brings "Select all" and Done: give them their own line
       rather than squeezing the tabs. */
    .filter-tabs-row.bulk-mode {
      flex-wrap: wrap;
    }
    .filter-tabs-row.bulk-mode .filter-tabs,
    .filter-tabs-row.bulk-mode .filter-tabs-actions {
      flex: 1 1 100%;
    }
    .filter-tabs-row.bulk-mode .filter-tabs-actions {
      justify-content: flex-end;
    }
    /* Row 2 — search and sort on one line; the sort menu keeps a narrow
       fixed width and the search takes the rest. */
    .filter-row {
      gap: 8px;
      flex-wrap: nowrap;
    }
    .filter-row .filter-input-wrap {
      flex: 1 1 auto !important;
      min-width: 0;
    }
    .sort-group {
      flex: 0 0 auto;
    }
    .filter-row .sort-select {
      width: 124px;
      padding: 0 28px 0 10px;
      text-overflow: ellipsis;
    }
  }
  .status-pills {
    display: inline-flex;
    gap: 2px;
    background: var(--selora-zinc-900);
    border: 1px solid var(--selora-zinc-700);
    border-radius: 8px;
    padding: 2px;
  }
  .status-pill {
    padding: 4px 12px;
    border: none;
    background: transparent;
    font-size: 12px;
    font-weight: 500;
    font-family: inherit;
    color: var(--secondary-text-color);
    cursor: pointer;
    border-radius: 6px;
    transition: all 0.2s ease;
  }
  .status-pill:hover {
    color: var(--primary-text-color);
    background: var(--secondary-background-color);
  }
  .status-pill.active {
    background: var(--selora-zinc-700);
    color: var(--primary-text-color);
    font-weight: 600;
  }
  .sort-select {
    font-size: 13px;
    font-weight: 500;
    font-family: inherit;
    line-height: 1.2;
    padding: 9px 34px 9px 14px;
    border-radius: 10px;
    border: 1px solid var(--selora-inner-card-border);
    background-color: var(--selora-inner-card-bg);
    color: var(--primary-text-color);
    cursor: pointer;
    transition:
      border-color 0.2s,
      background-color 0.2s;
    /* Hide the native chevron and draw our own so the select looks like
       the rest of the UI in both light and dark modes. */
    appearance: none;
    -webkit-appearance: none;
    -moz-appearance: none;
    background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><path fill='%23a1a1aa' d='M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z'/></svg>");
    background-repeat: no-repeat;
    background-position: right 10px center;
    background-size: 16px 16px;
  }
  .sort-select:hover {
    border-color: var(--selora-accent);
  }
  .sort-select:focus {
    outline: none;
    border-color: var(--selora-accent);
  }
  :host(:not([dark])) .sort-select {
    border-color: var(--selora-inner-card-border);
    background-color: var(--selora-inner-card-bg);
  }
  :host(:not([dark])) .sort-select:hover {
    border-color: var(--selora-accent);
  }
  .automations-summary {
    font-size: 12px;
    color: var(--secondary-text-color);
    margin-bottom: 12px;
  }
  /* Bulk edit (and Done) buttons inside the summary row use the same
     inner-card background as filter input and sort select so the three
     controls read as one visual family. */
  .automations-summary .btn-outline,
  .automations-summary .btn-outline:hover {
    box-sizing: border-box;
    height: 36px;
    padding: 0 14px;
    font-size: 13px;
    line-height: 1;
    border-radius: 10px;
    background: var(--selora-inner-card-bg);
    border-color: var(--selora-inner-card-border);
    color: var(--primary-text-color);
  }
  .automations-summary .btn-outline:hover {
    border-color: var(--selora-accent);
  }
  .filter-input-wrap {
    display: flex;
    align-items: center;
    gap: 6px;
    background: var(--selora-inner-card-bg);
    border: 1px solid var(--selora-inner-card-border);
    border-radius: 10px;
    padding: 6px 12px;
    flex: 0 1 400px;
    transition: border-color 0.3s;
  }
  .filter-input-wrap:focus-within {
    border-color: var(--selora-accent);
  }
  .filter-input-wrap input {
    border: none;
    background: transparent;
    color: var(--primary-text-color);
    font-size: 13px;
    font-family: inherit;
    outline: none;
    flex: 1;
    min-width: 0;
  }
  .filter-input-wrap ha-icon {
    --mdc-icon-size: 16px;
    color: var(--secondary-text-color);
    flex-shrink: 0;
  }
  .bulk-select-all {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .bulk-select-all input {
    width: 16px;
    height: 16px;
    margin: 0;
    accent-color: var(--selora-accent);
    cursor: pointer;
  }
  .bulk-actions-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin: -2px 0 12px;
    padding: 8px 10px;
    border: 1px solid var(--divider-color);
    border-radius: 8px;
    background: var(--secondary-background-color);
  }
  .bulk-actions-row .left {
    font-size: 12px;
    font-weight: 600;
  }
  .bulk-actions-row .actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .card-select {
    display: inline-flex;
    align-items: center;
    margin-right: 6px;
  }
  .card-select input {
    width: 16px;
    height: 16px;
    margin: 0;
    accent-color: var(--selora-accent);
    cursor: pointer;
  }
  .pagination {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    padding: 12px 0;
  }
  .page-info {
    font-size: 12px;
    opacity: 0.6;
  }
  .per-page-label {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    font-weight: 500;
    white-space: nowrap;
    color: var(--secondary-text-color);
  }
  .per-page-select {
    font-size: 13px;
    font-weight: 500;
    font-family: inherit;
    padding: 6px 10px;
    border-radius: 10px;
    border: 1px solid var(--selora-zinc-700);
    background: transparent;
    color: var(--primary-text-color);
    cursor: pointer;
    transition: border-color 0.3s;
  }
  .per-page-select:hover {
    border-color: rgba(251, 191, 36, 0.5);
  }

  /* ---- Automation detail drawer (below grid) ---- */
  .automation-detail-drawer {
    background: var(--card-background-color);
    border: 1px solid var(--divider-color);
    border-radius: 10px;
    padding: 16px;
    margin-bottom: 14px;
    box-shadow: var(--card-box-shadow);
  }
  .automation-detail-drawer .detail-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
  }
  .automation-detail-drawer .detail-header h3 {
    margin: 0;
    font-size: 16px;
  }

  /* Rows of the "Recently deleted" filter tab (panel/trash.js). */
  .trash-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 14px;
    border-bottom: 1px solid var(--selora-zinc-700);
  }
  .trash-row:last-child {
    border-bottom: none;
  }
  .trash-row-text {
    flex: 1;
    min-width: 0;
  }
  .trash-name {
    font-size: 14px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .trash-meta {
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .trash-forever {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    flex-shrink: 0;
    background: none;
    border: none;
    border-radius: 50%;
    color: var(--secondary-text-color);
    cursor: pointer;
    --mdc-icon-size: 18px;
  }
  .trash-forever:hover:not([disabled]) {
    color: #ef4444;
    background: rgba(239, 68, 68, 0.1);
  }
`;
