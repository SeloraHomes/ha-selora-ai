import { css } from "lit";

export const headerStyles = css`
  .header {
    background: var(--app-header-background-color);
    border-bottom: var(--app-header-border-bottom, none);
    /* Must outrank the narrow-mode conversations drawer (z-index: 10
       in layout.css.js). The header creates a stacking context, so the
       overflow menu rendered inside it inherits this ceiling — without
       this bump the menu reopens hidden behind the drawer on mobile. */
    z-index: 11;
    flex-shrink: 0;
    /* The shell owns the device insets (see layout.css.js) and leaves the top
       one to the header, so the header background runs under the status bar
       the way HA's native toolbars do. The inset is added to the height as
       well as padded, since box-sizing is border-box: the toolbar inside still
       gets its full --header-height, and the glow line pinned to bottom: 0
       stays on the header's real bottom edge. */
    height: calc(
      var(--header-height, 56px) +
        var(--safe-area-inset-top, env(safe-area-inset-top, 0px))
    );
    padding-top: var(--safe-area-inset-top, env(safe-area-inset-top, 0px));
    box-sizing: border-box;
    position: relative;
    /* Drive tab collapsing off the header's OWN width, not HA's
       window-level [narrow] flag. With the HA sidebar docked the panel
       content area can be far narrower than the window, so [narrow]
       stays false while the absolutely-centered tabs still collide with
       the title and right-side buttons. A container query measures the
       real available width and collapses the tabs into the Selora menu
       before they can overlap. */
    container-type: inline-size;
    container-name: selora-header;
  }
  /* Suppress decorative glow when no LLM is configured — keeps the
     pre-setup screen calm. */
  :host([needs-setup]) .header::after,
  :host([needs-setup]) .header::before {
    display: none;
  }
  /* Golden glow line at bottom of header (dark mode only) */
  :host([dark]) .header::after {
    content: "";
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    height: 1px;
    background: linear-gradient(
      90deg,
      transparent 5%,
      #f59e0b 50%,
      transparent 95%
    );
    z-index: 3;
  }
  :host([dark]) .header::before {
    content: "";
    position: absolute;
    bottom: -24px;
    left: 10%;
    right: 10%;
    height: 24px;
    background: radial-gradient(
      ellipse 40% 100% at center top,
      rgba(251, 191, 36, 0.6) 0%,
      rgba(245, 158, 11, 0.3) 30%,
      rgba(245, 158, 11, 0.08) 60%,
      transparent 100%
    );
    filter: blur(4px);
    z-index: 3;
    transition:
      opacity 0.6s ease,
      filter 0.6s ease;
  }
  :host([dark]) .header::after {
    transition:
      opacity 0.6s ease,
      filter 0.6s ease;
  }
  @keyframes selora-glow-line-pulse {
    0%,
    100% {
      opacity: 1;
      filter: brightness(1);
    }
    50% {
      opacity: 0.6;
      filter: brightness(0.78);
    }
  }
  @keyframes selora-glow-halo-pulse {
    0%,
    100% {
      opacity: 1;
      filter: blur(4px) brightness(1);
    }
    50% {
      opacity: 0.55;
      filter: blur(4px) brightness(0.72);
    }
  }
  :host([dark][processing]) .header::after {
    animation: selora-glow-line-pulse 2.8s ease-in-out infinite;
  }
  :host([dark][processing]) .header::before {
    animation: selora-glow-halo-pulse 2.8s ease-in-out infinite;
  }
  @media (prefers-reduced-motion: reduce) {
    :host([dark][processing]) .header::after,
    :host([dark][processing]) .header::before {
      animation: none;
    }
  }
  .header-toolbar {
    position: relative;
    display: flex;
    align-items: center;
    height: var(--header-height, 56px);
    padding: 0 12px;
    box-sizing: border-box;
    width: 100%;
    font-family: var(--ha-font-family-body, Roboto, Noto, sans-serif);
    color: var(--app-header-text-color, var(--primary-text-color));
    -webkit-font-smoothing: var(--ha-font-smoothing, antialiased);
    -moz-osx-font-smoothing: var(--ha-moz-osx-font-smoothing, grayscale);
  }
  .menu-btn {
    background: none;
    border: none;
    cursor: pointer;
    width: 48px;
    height: 48px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(
      --sidebar-icon-color,
      var(--app-header-text-color, var(--primary-text-color))
    );
    --mdc-icon-size: 24px;
    flex-shrink: 0;
  }
  .header-logo {
    width: 22px;
    height: 22px;
    margin-inline-start: var(--ha-space-6, 24px);
    flex-shrink: 0;
  }
  .header-title {
    margin-left: 10px;
    margin-right: 12px;
    flex-shrink: 0;
    white-space: nowrap;
    font-size: var(--ha-font-size-xl, 20px);
    font-weight: var(--ha-font-weight-normal, 400);
  }
  /* The tabs are navigation, not actions: one track holding them all, with a
     single highlight (the thumb) that slides to the active one
     (panel/tabs-thumb.js places it). Pills of their own would read as six
     more buttons next to the page's. */
  .tabs-center {
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 4px;
    border-radius: 999px;
    background: rgba(0, 0, 0, 0.04);
    box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.08);
    pointer-events: auto;
  }
  :host([dark]) .tabs-center {
    background: linear-gradient(
      180deg,
      rgba(255, 244, 222, 0.045) 0%,
      rgba(255, 244, 222, 0.015) 100%
    );
    box-shadow:
      inset 0 0 0 1px rgba(255, 236, 200, 0.1),
      var(--selora-glass-edges);
    -webkit-backdrop-filter: var(--selora-glass-blur);
    backdrop-filter: var(--selora-glass-blur);
  }
  /* Narrow layout: hide centered tabs, they live in the Selora menu instead */
  :host([narrow]) .tabs-center {
    display: none;
  }
  :host([narrow]) .header-logo {
    margin-inline-start: 4px;
    width: 20px;
    height: 20px;
  }
  :host([narrow]) .header-title {
    font-size: var(--ha-font-size-l, 18px);
    margin-left: 8px;
  }
  .tabs-thumb {
    position: absolute;
    top: 4px;
    bottom: 4px;
    left: 0;
    width: var(--thumb-w, 0px);
    transform: translateX(var(--thumb-x, 0px));
    border-radius: 999px;
    background: var(--card-background-color, #fff);
    box-shadow:
      0 1px 3px rgba(0, 0, 0, 0.12),
      inset 0 0 0 1px rgba(0, 0, 0, 0.06);
    opacity: 0;
    pointer-events: none;
    transition:
      transform 0.35s cubic-bezier(0.22, 1, 0.36, 1),
      width 0.35s cubic-bezier(0.22, 1, 0.36, 1),
      opacity 0.2s ease;
  }
  .tabs-center.has-thumb .tabs-thumb {
    opacity: 1;
  }
  .tabs-center.thumb-settling .tabs-thumb {
    transition: none;
  }
  :host([dark]) .tabs-thumb {
    background: linear-gradient(
      180deg,
      rgba(253, 224, 71, 0.26) 0%,
      rgba(252, 211, 77, 0.12) 100%
    );
    box-shadow:
      inset 0 0 0 1px rgba(253, 224, 71, 0.55),
      var(--selora-glass-edges-gold),
      0 0 18px -6px rgba(253, 224, 71, 0.5);
  }
  @media (prefers-reduced-motion: reduce) {
    .tabs-thumb {
      transition: opacity 0.2s ease;
    }
  }
  .tab {
    position: relative;
    z-index: 1;
    padding: 6px 14px;
    cursor: pointer;
    font-size: 13px;
    font-weight: 500;
    letter-spacing: 0.03em;
    text-transform: uppercase;
    color: var(--app-header-text-color, var(--primary-text-color));
    opacity: 0.55;
    border-radius: 999px;
    transition:
      opacity 0.25s,
      color 0.25s;
    white-space: nowrap;
    user-select: none;
    display: flex;
    align-items: center;
  }
  .tab:hover {
    opacity: 0.85;
  }
  .tab.active {
    opacity: 1;
    color: var(--primary-text-color);
  }
  :host([dark]) .tab.active {
    color: #fff;
  }
  .tab-inner {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .tab-icon {
    --mdc-icon-size: 16px;
  }
  .header-spacer {
    flex: 1;
  }
  /* New-chat header button (visible when there's a chat to leave behind).
     Mobile: icon-only circle. Desktop: pill with icon + "New chat" label. */
  .header-new-chat {
    background: none;
    border: none;
    cursor: pointer;
    height: 40px;
    border-radius: 999px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 0 14px;
    flex-shrink: 0;
    width: auto;
    font-family: inherit;
    font-size: 13px;
    font-weight: 500;
    line-height: 1;
    white-space: nowrap;
    color: var(
      --sidebar-icon-color,
      var(--app-header-text-color, var(--primary-text-color))
    );
    --mdc-icon-size: 20px;
    transition:
      background 0.2s,
      color 0.2s;
  }
  .header-new-chat:hover {
    background: rgba(251, 191, 36, 0.12);
    color: var(--selora-accent-text, #f59e0b);
  }
  :host(:not([dark])) .header-new-chat:hover {
    background: rgba(0, 0, 0, 0.06);
    color: var(--primary-text-color);
  }
  .header-new-chat-label {
    white-space: nowrap;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  /* Narrow: collapse back to a 44×44 icon-only circle */
  :host([narrow]) .header-new-chat {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    padding: 0;
    --mdc-icon-size: 22px;
  }
  :host([narrow]) .header-new-chat-label {
    display: none;
  }

  /* Selora (right-side) menu — gold-accented to differentiate from HA burger */
  .overflow-btn-wrap {
    position: relative;
  }
  .overflow-btn {
    background: none;
    border: none;
    cursor: pointer;
    width: 44px;
    height: 44px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(
      --sidebar-icon-color,
      var(--app-header-text-color, var(--primary-text-color))
    );
    --mdc-icon-size: 22px;
    transition:
      background 0.2s,
      color 0.2s,
      box-shadow 0.2s;
  }
  .selora-menu-btn {
    color: var(--selora-accent-text, #f59e0b);
  }
  .selora-menu-btn:hover {
    background: rgba(251, 191, 36, 0.12);
    box-shadow: 0 0 14px rgba(251, 191, 36, 0.25);
  }
  :host(:not([dark])) .selora-menu-btn {
    color: var(--primary-text-color);
  }
  :host(:not([dark])) .selora-menu-btn:hover {
    background: rgba(0, 0, 0, 0.06);
    box-shadow: none;
  }
  .overflow-menu {
    position: absolute;
    top: calc(100% + 4px);
    right: 0;
    min-width: 220px;
    background: var(--card-background-color, #fff);
    border-radius: 12px;
    box-shadow:
      0 8px 24px rgba(0, 0, 0, 0.35),
      0 2px 8px rgba(0, 0, 0, 0.18);
    padding: 6px;
    /* Sit above the narrow-mode conversations drawer (z-index: 10);
       otherwise the menu reopens behind the sidebar after navigating
       to Conversations on mobile and is invisible. */
    z-index: 20;
  }
  .selora-menu {
    border: 1px solid rgba(251, 191, 36, 0.25);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
  }
  :host([dark]) .selora-menu {
    background: rgba(20, 20, 22, 0.92);
    box-shadow:
      0 12px 32px rgba(0, 0, 0, 0.55),
      0 0 24px rgba(251, 191, 36, 0.08);
  }
  :host(:not([dark])) .selora-menu {
    border-color: rgba(0, 0, 0, 0.1);
  }
  .overflow-section {
    display: flex;
    flex-direction: column;
  }
  /* Mobile-only nav section inside the menu (Automations / Scenes) */
  .overflow-section.narrow-only {
    display: none;
  }
  :host([narrow]) .overflow-section.narrow-only {
    display: flex;
  }
  /* When the header itself is too narrow to fit the centered tab strip
     without colliding with the title / right-side buttons, collapse the
     tabs into the Selora menu (which surfaces its narrow-only nav
     section here). Covers the docked-sidebar case where [narrow] is
     false but the panel is still cramped. Placed AFTER the base
     .overflow-section.narrow-only { display: none } and .tabs-center
     rules so it wins on source order — otherwise the later base rule
     re-hides the menu's nav section and the homeowner loses navigation
     entirely once the header collapses. Breakpoint sized for the 5-tab
     strip (Conversations / Automations / Scenes / Recipes / Insights)
     plus the title and New Chat button — below this they overlap. */
  @container selora-header (max-width: 1150px) {
    .tabs-center {
      display: none;
    }
    .overflow-section.narrow-only {
      display: flex;
    }
  }
  .overflow-item {
    display: flex;
    align-items: center;
    gap: 14px;
    width: 100%;
    padding: 0 14px;
    height: 44px;
    background: none;
    border: none;
    border-radius: 8px;
    cursor: pointer;
    font-size: var(--ha-font-size-m, 14px);
    font-family: var(--ha-font-family-body, Roboto, Noto, sans-serif);
    color: var(--primary-text-color);
    text-decoration: none;
    transition:
      background 0.15s,
      color 0.15s;
    box-sizing: border-box;
    --mdc-icon-size: 20px;
  }
  .overflow-item:hover {
    background: rgba(251, 191, 36, 0.08);
  }
  :host(:not([dark])) .overflow-item:hover {
    background: rgba(0, 0, 0, 0.05);
  }
  .overflow-item ha-icon {
    color: var(--secondary-text-color);
  }
  .overflow-item-label {
    flex: 1;
    text-align: left;
  }
  .overflow-item-external {
    --mdc-icon-size: 14px;
    opacity: 0.5;
  }
  .overflow-item.active {
    color: var(--selora-accent-text, #f59e0b);
    background: rgba(251, 191, 36, 0.1);
    font-weight: 600;
  }
  .overflow-item.active ha-icon {
    color: var(--selora-accent-text, #f59e0b);
  }
  :host(:not([dark])) .overflow-item.active {
    color: var(--primary-text-color);
    background: rgba(0, 0, 0, 0.08);
  }
  :host(:not([dark])) .overflow-item.active ha-icon {
    color: var(--primary-text-color);
  }
  .overflow-divider {
    height: 1px;
    margin: 6px 4px;
    background: var(--divider-color, rgba(0, 0, 0, 0.12));
  }
  :host([dark]) .overflow-divider {
    background: rgba(251, 191, 36, 0.15);
  }
  /* card-tab underline used elsewhere — keep */
  .card-tab::after {
    content: "";
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    height: 2px;
    background: var(--selora-accent);
    transform: scaleX(0);
    transform-origin: center;
    transition: transform 0.3s ease;
  }
  .card-tab.active::after {
    transform: scaleX(1);
  }
  .card-tab:hover::after {
    transform: scaleX(0.6);
  }
`;
