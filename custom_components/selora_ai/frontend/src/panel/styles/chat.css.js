import { css } from "lit";

export const chatStyles = css`
  .chat-pane {
    flex: 1;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    position: relative;
    z-index: 1;
  }
  .chat-messages {
    flex: 1;
    overflow-y: auto;
    padding: 20px 24px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    max-width: 1200px;
    margin: 0 auto;
    box-sizing: border-box;
    width: 100%;
  }

  .chat-jump-bottom {
    position: absolute;
    right: 24px;
    bottom: calc(100% + 8px);
    width: 36px;
    height: 36px;
    border-radius: 50%;
    border: 1px solid var(--divider-color);
    background: var(--card-background-color);
    color: var(--primary-text-color);
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
    transition:
      background-color 0.15s,
      transform 0.15s;
    z-index: 2;
  }
  .chat-jump-bottom:hover {
    background: var(--secondary-background-color);
    transform: translateY(-1px);
  }
  .chat-jump-bottom ha-icon {
    --mdc-icon-size: 22px;
  }

  /* ---- Welcome: composer-centered layout ---- */
  .chat-welcome-center {
    flex: 1;
    display: flex;
    /* Centred by the child's auto margins rather than align-items: centre
       alignment pushes content taller than the pane above its scroll origin,
       out of reach. */
    align-items: flex-start;
    justify-content: center;
    overflow-y: auto;
    padding: 24px;
  }
  .welcome-center-content {
    margin-block: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    max-width: 560px;
    width: 100%;
    /* Not "both": a held opacity animation makes this a backdrop root in
       Chrome for good, and the composer's glass inside it stops blurring. */
    animation: fadeInUp 0.5s ease backwards;
  }
  .welcome-center-content > img {
    animation: logoEntrance 0.7s cubic-bezier(0.34, 1.56, 0.64, 1) both;
  }
  .welcome-center-content .chat-input {
    width: 100%;
  }
  .welcome-center-content .qa-group {
    width: 100%;
    justify-content: center;
  }

  /* "I noticed a few things I can help with" on the welcome screen */
  .home-suggestions-reveal {
    width: 100%;
    display: grid;
    grid-template-rows: 1fr;
  }
  .home-suggestions-reveal.entering {
    animation: homeSuggestionsGrow 0.45s cubic-bezier(0.2, 0, 0, 1) both;
  }
  .home-suggestions-reveal.entering .home-suggestions {
    overflow: hidden;
  }
  .home-suggestions-reveal.entering .home-suggestions-heading,
  .home-suggestions-reveal.entering .home-suggestion {
    animation: homeSuggestionIn 0.35s ease-out both;
    animation-delay: 0.2s;
  }
  .home-suggestions-reveal.entering .home-suggestion:nth-of-type(2) {
    animation-delay: 0.3s;
  }
  .home-suggestions-reveal.entering .home-suggestion:nth-of-type(3) {
    animation-delay: 0.4s;
  }
  .home-suggestions-reveal.entering .home-suggestion:nth-of-type(4) {
    animation-delay: 0.5s;
  }
  @keyframes homeSuggestionsGrow {
    from {
      grid-template-rows: 0fr;
    }
    to {
      grid-template-rows: 1fr;
    }
  }
  @keyframes homeSuggestionIn {
    from {
      opacity: 0;
      transform: translateY(8px);
    }
    to {
      opacity: 1;
      transform: none;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .home-suggestions-reveal.entering,
    .home-suggestions-reveal.entering .home-suggestions-heading,
    .home-suggestions-reveal.entering .home-suggestion {
      animation: none;
    }
  }
  .home-suggestions {
    min-height: 0;
    width: 100%;
    padding-top: 20px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    text-align: left;
  }
  .home-suggestions-heading {
    padding: 0 4px;
    margin-bottom: 4px;
    font-size: 15px;
    color: var(--secondary-text-color);
  }
  .home-suggestions-page {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  /* "Other ideas": the next page comes in like the first one did. */
  .home-suggestions-page.turned .home-suggestion {
    animation: homeSuggestionIn 0.3s ease-out both;
  }
  .home-suggestions-page.turned .home-suggestion:nth-of-type(2) {
    animation-delay: 0.05s;
  }
  .home-suggestions-page.turned .home-suggestion:nth-of-type(3) {
    animation-delay: 0.1s;
  }
  @media (prefers-reduced-motion: reduce) {
    .home-suggestions-page.turned .home-suggestion {
      animation: none;
    }
  }
  /* Agent steps above a reply (render-agent-steps.js). While the reply waits
     for words, one line names the current step: the old label is wiped off
     left to right and the next one written in the same way. The summary
     fades in when that line folds into it, its chevron turns rather than
     swapping, and opening it cascades the rows, each rail drawing down. */
  .agent-steps-live {
    display: flex;
    align-items: center;
    gap: 9px;
    margin: 2px 2px 10px;
    font-size: 12px;
    line-height: 1.3;
    color: var(--secondary-text-color);
  }
  .agent-steps-live-text {
    display: grid;
    min-width: 0;
  }
  .agent-steps-live-in,
  .agent-steps-live-out {
    grid-area: 1 / 1;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    opacity: 0.9;
  }
  .agent-steps-live-out {
    animation: agentLabelWipeOut 0.28s ease-in both;
  }
  .agent-steps-live-in {
    animation: agentLabelWipeIn 0.36s ease-out both;
  }
  .agent-steps-live-in.after-out {
    animation-delay: 0.2s;
  }
  @keyframes agentLabelWipeOut {
    from {
      clip-path: inset(0 0 0 0);
    }
    to {
      clip-path: inset(0 0 0 100%);
    }
  }
  @keyframes agentLabelWipeIn {
    from {
      clip-path: inset(0 100% 0 0);
    }
    to {
      clip-path: inset(0 0 0 0);
    }
  }
  .agent-step {
    animation: agentStepIn 0.24s ease-out both;
    animation-delay: calc(min(var(--i, 0), 8) * 35ms);
  }
  .agent-step-rail {
    transform-origin: top;
    animation: agentRailDraw 0.24s ease-out both;
  }
  .agent-step-spin {
    animation: agentStepSpin 0.9s linear infinite;
  }
  .agent-steps-summary {
    animation: agentStepIn 0.24s ease-out both;
  }
  .agent-steps-chevron {
    transition: rotate 0.2s ease;
  }
  .agent-steps-summary[aria-expanded="true"] .agent-steps-chevron {
    rotate: 180deg;
  }
  /* No "to": the row ends on its own opacity (the summary's is 0.9). */
  @keyframes agentStepIn {
    from {
      opacity: 0;
      translate: 0 4px;
    }
  }
  @keyframes agentRailDraw {
    from {
      scale: 1 0;
    }
    to {
      scale: 1 1;
    }
  }
  @keyframes agentStepSpin {
    to {
      rotate: 360deg;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .agent-step,
    .agent-step-rail,
    .agent-steps-summary,
    .agent-steps-live-in {
      animation: none;
    }
    .agent-steps-live-out {
      animation: none;
      visibility: hidden;
    }
    .agent-steps-chevron {
      transition: none;
    }
  }
  .home-suggestions-other {
    align-self: flex-start;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px;
    background: none;
    border: none;
    font: inherit;
    font-size: 14px;
    color: var(--secondary-text-color);
    cursor: pointer;
    --mdc-icon-size: 16px;
  }
  .home-suggestions-other:hover {
    color: var(--primary-text-color);
  }
  .home-suggestion {
    border: 1px solid var(--divider-color);
    border-radius: 14px;
    background: var(--card-background-color);
    transition:
      border-color 0.15s,
      background 0.15s;
  }
  .home-suggestion-row {
    display: flex;
    align-items: center;
  }
  .home-suggestion:hover,
  .home-suggestion.open {
    border-color: rgba(251, 191, 36, 0.4);
    background: rgba(251, 191, 36, 0.04);
  }
  .home-suggestion-main {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 12px;
    background: none;
    border: none;
    font: inherit;
    color: var(--primary-text-color);
    text-align: left;
    cursor: pointer;
  }
  .home-suggestion-title {
    flex: 1;
    font-size: 15px;
    font-weight: 500;
    line-height: 1.35;
  }
  .home-suggestion-chevron {
    flex-shrink: 0;
    --mdc-icon-size: 18px;
    color: var(--secondary-text-color);
    transition: transform 0.2s;
  }
  .home-suggestion.open .home-suggestion-chevron {
    transform: rotate(180deg);
  }
  .home-suggestion-detail {
    padding: 0 14px 14px 56px;
    font-size: 14px;
    line-height: 1.55;
    color: var(--primary-text-color);
  }
  .home-suggestion-detail p {
    margin: 0 0 8px;
    opacity: 0.8;
  }
  .home-suggestion-footer {
    display: flex;
    justify-content: flex-end;
    margin-top: 20px;
  }
  .home-suggestion-dismiss {
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    margin-right: 6px;
    background: none;
    border: none;
    border-radius: 50%;
    color: var(--secondary-text-color);
    cursor: pointer;
    opacity: 0.6;
    --mdc-icon-size: 16px;
  }
  .home-suggestion-dismiss:hover {
    opacity: 1;
    background: rgba(127, 127, 127, 0.12);
  }

  /* The full request behind a summary the panel sent for the user. */
  .msg-details {
    margin-top: 6px;
    font-size: 13px;
  }
  .msg-details summary {
    cursor: pointer;
    opacity: 0.6;
    user-select: none;
  }
  .msg-details summary:hover {
    opacity: 0.9;
  }
  .msg-details-body {
    margin-top: 6px;
    opacity: 0.75;
    white-space: pre-wrap;
  }

  /* Embossed sub-card used by chat-driven automation proposals (and
     saved / refining states). Mirrors the layered shadow used by the
     entity tiles in .selora-entity-grid so an automation summary
     visually "lifts" out of the chat bubble the same way an entity
     card does. The action button (Accept & Save, Enable) sits OUTSIDE
     this wrapper, on the chat bubble itself. */
  .automation-subcard {
    margin-top: 12px;
    padding: 14px 16px;
    border-radius: 12px;
    background: var(--card-background-color, rgba(255, 255, 255, 0.02));
    border: 1px solid var(--selora-zinc-700);
    box-shadow:
      inset 0 1px 0 rgba(255, 255, 255, 0.04),
      0 1px 2px rgba(0, 0, 0, 0.3),
      0 6px 16px rgba(0, 0, 0, 0.35);
  }
  /* No prose above it (a loaded automation), so no gap to separate it from. */
  .bubble > .automation-subcard:first-child {
    margin-top: 0;
  }
  /* Matches from Recently deleted, one subcard each (panel/restore-card.js). */
  .restore-card {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 12px;
  }
  .restore-card .automation-subcard {
    margin-top: 0;
  }
  .restore-card-actions {
    display: flex;
    justify-content: flex-end;
    margin-top: 12px;
  }
  .restore-card-state {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--secondary-text-color);
    --mdc-icon-size: 16px;
  }
  :host(:not([dark])) .automation-subcard {
    border-color: var(--divider-color);
    box-shadow:
      inset 0 1px 0 rgba(255, 255, 255, 0.6),
      0 1px 2px rgba(0, 0, 0, 0.06),
      0 4px 12px rgba(0, 0, 0, 0.1);
  }
  .automation-subcard-header {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    /* The identity block carries its own icon-to-name gap; keep the card's
       tighter 8px rather than the list row's 12px. */
    --auto-row-lead-gap: 8px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--divider-color);
  }
  .automation-subcard-body {
    padding-top: 12px;
  }
  .automation-card-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 12px;
  }

  /* Accept-button exit animation. Triggered the moment the user
     clicks Accept, BEFORE the WS save round-trip — so the button
     dissolving down feels like the cause of the chat card flipping
     to its saved state. Duration mirrors ACCEPT_ANIM_MS in
     automation-crud.js (240ms). The fill-mode keeps the button
     invisible during the brief gap between the animation ending and
     the saved card mounting. */
  @keyframes accept-button-exit {
    from {
      opacity: 1;
      transform: translateY(0) scale(1);
    }
    to {
      opacity: 0;
      transform: translateY(8px) scale(0.96);
    }
  }
  .automation-card-actions.exiting {
    animation: accept-button-exit 240ms cubic-bezier(0.4, 0, 0.6, 1) forwards;
    pointer-events: none;
  }
  /* Entrance animation for the saved-state workflow row. Slides up
     from below and fades in, taking visual ownership of the spot
     the Accept button just vacated. Slightly longer than the exit
     so it lands settled (240 exit + 280 enter ≈ half-second total). */
  @keyframes workflow-enter {
    from {
      opacity: 0;
      transform: translateY(10px);
    }
    to {
      opacity: 1;
      transform: translateY(0);
    }
  }
  .automation-workflow {
    animation: workflow-enter 280ms cubic-bezier(0.16, 1, 0.3, 1) both;
  }
  /* Enable → Enabled swap: the Enabled status text fades in when the
     toggle completes (the button vanishes the moment _loadAutomations
     resolves; this softens the hand-off). */
  @keyframes workflow-done-enter {
    from {
      opacity: 0;
      transform: scale(0.95);
    }
    to {
      opacity: 1;
      transform: scale(1);
    }
  }
  .automation-workflow-done {
    animation: workflow-done-enter 220ms cubic-bezier(0.16, 1, 0.3, 1) both;
  }

  /* Two-step lifecycle row shown beneath the saved automation
     sub-card: Accepted ✓  →  Enable automation. The completed step
     reads as a quiet checkmark chip on the left, an arrow points
     across to the active step (the green CTA on the right). Once the
     user clicks Enable, the right side flips to its own completed
     chip so the whole row reads "Accepted → Enabled". Replaces the
     louder yellow info banner that read like an error message. */
  .automation-workflow {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 14px;
    flex-wrap: wrap;
  }
  .automation-workflow-arrow {
    color: var(--secondary-text-color);
    opacity: 0.6;
    flex-shrink: 0;
  }
  /* "Accepted" / "Enabled" status indicator on the workflow row. NOT
     a button — just a quiet check + label that reads as state, with
     the live action (Enable automation) staying the chat's action
     button. */
  .automation-workflow-done {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    font-weight: 600;
    color: var(--success-color, #4caf50);
    line-height: 1.2;
  }
  .automation-workflow-done ha-icon {
    color: inherit;
    flex-shrink: 0;
  }
  /* Edge case: created-disabled state where we haven't resolved the
     freshly-created automation yet (between WS create and the next
     _loadAutomations). Just a muted "Disabled" label, not a CTA. */
  .automation-workflow-done.muted {
    color: var(--secondary-text-color);
  }
  /* CSS-only hover tooltip. Used on the "Accepted" chip to explain
     why the automation lands disabled — the chip alone is succinct,
     the tooltip carries the safety rationale for users who want to
     understand the default. Positioned above the host, fades in on
     hover, and stays out of the click target with pointer-events
     none so it never blocks the underlying button beneath it. */
  .has-tooltip {
    position: relative;
  }
  .has-tooltip::after {
    content: attr(data-tooltip);
    position: absolute;
    bottom: calc(100% + 8px);
    left: 50%;
    transform: translateX(-50%) translateY(4px);
    width: max-content;
    max-width: 280px;
    padding: 8px 12px;
    background: var(--card-background-color, #1f1f1f);
    color: var(--primary-text-color);
    border: 1px solid var(--divider-color);
    border-radius: 8px;
    font-size: 12px;
    font-weight: 500;
    line-height: 1.4;
    white-space: normal;
    text-align: center;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
    pointer-events: none;
    opacity: 0;
    transition:
      opacity 0.18s ease,
      transform 0.18s ease;
    z-index: 20;
  }
  .has-tooltip::before {
    content: "";
    position: absolute;
    bottom: calc(100% + 2px);
    left: 50%;
    transform: translateX(-50%) translateY(4px);
    border: 6px solid transparent;
    border-top-color: var(--divider-color);
    pointer-events: none;
    opacity: 0;
    transition:
      opacity 0.18s ease,
      transform 0.18s ease;
    z-index: 20;
  }
  .has-tooltip:hover::after,
  .has-tooltip:focus-visible::after,
  .has-tooltip:hover::before,
  .has-tooltip:focus-visible::before {
    opacity: 1;
    transform: translateX(-50%) translateY(0);
  }

  /* Optional one-line caveat printed under the workflow row when the
     automation uses elevated-risk actions. Subtle warning tint —
     much smaller footprint than the previous banner. */
  .automation-workflow-note {
    display: flex;
    align-items: center;
    gap: 6px;
    justify-content: flex-end;
    margin: 8px 0 0;
    font-size: 12px;
    color: var(--warning-color, #ff9800);
    opacity: 0.85;
  }

  /* "Suggest one for me" button shown under the composer in
     new-automation mode. Sits below the particle field, doesn't
     wrap, and uses a subtle outlined treatment so the composer
     still owns the visual focus. */
  .welcome-suggest-btn {
    /* Pulled up into the bottom of the composer's particle padding so
       it visually hugs the composer. Must claim its own stacking
       context (position+z-index) — without it the sibling
       .welcome-composer-area (position:relative) renders on top of
       the overlapping band and swallows clicks on everything but the
       text/border edges that poke above the overlap. */
    position: relative;
    z-index: 2;
    margin-top: -24px;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 14px;
    border-radius: 999px;
    background: transparent;
    border: 1px solid var(--divider-color);
    color: var(--secondary-text-color);
    font-size: 13px;
    font-family: inherit;
    cursor: pointer;
    white-space: nowrap;
    transition:
      border-color 0.15s,
      color 0.15s,
      background 0.15s;
  }
  .welcome-suggest-btn:hover:not(:disabled) {
    border-color: var(--selora-accent, #fbbf24);
    color: var(--primary-text-color);
    background: rgba(251, 191, 36, 0.06);
  }
  .welcome-suggest-btn:disabled {
    opacity: 0.55;
    cursor: progress;
  }

  /* Particle field surrounding the welcome composer */
  .welcome-composer-area {
    position: relative;
    width: 100%;
    padding: 56px 0;
    margin-top: 24px;
    box-sizing: border-box;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .welcome-composer-particles {
    position: absolute;
    top: 0;
    bottom: 0;
    left: -20%;
    right: -20%;
    pointer-events: none;
    opacity: 0;
    transition: opacity 1.2s ease;
    mask-image: radial-gradient(
      ellipse 70% 80% at center,
      black 25%,
      rgba(0, 0, 0, 0.6) 55%,
      transparent 85%
    );
    -webkit-mask-image: radial-gradient(
      ellipse 70% 80% at center,
      black 25%,
      rgba(0, 0, 0, 0.6) 55%,
      transparent 85%
    );
  }
  .welcome-composer-particles.visible {
    opacity: 1;
  }

  /* Particles above docked composer in ongoing chat */
  .chat-input-wrapper {
    position: relative;
    flex-shrink: 0;
    /* No bottom inset here — the shell reserves it for every tab at once
       (layout.css.js), in this same background colour. */
    background: var(--primary-background-color);
  }
  /* The docked composer keeps the welcome screen's glow. flow-root keeps
     the composer's vertical margin inside this box, so the halos below can
     be placed against the composer's edges from the box's own edges. */
  .dock-composer-area {
    --dock-composer-gap: 10px;
    /* Room under the composer for the lower halo to show. */
    --dock-composer-gap-bottom: 24px;
    position: relative;
    display: flow-root;
  }
  .dock-composer-particles {
    position: absolute;
    top: -16px;
    bottom: 0;
    left: 0;
    right: 0;
    pointer-events: none;
    opacity: 0;
    transition: opacity 1.2s ease;
    mask-image: radial-gradient(
      ellipse 60% 80% at center,
      black 20%,
      rgba(0, 0, 0, 0.5) 50%,
      transparent 80%
    );
    -webkit-mask-image: radial-gradient(
      ellipse 60% 80% at center,
      black 20%,
      rgba(0, 0, 0, 0.5) 50%,
      transparent 80%
    );
  }
  .dock-composer-particles.visible {
    opacity: 1;
  }
  .dock-composer-area .composer-wrap {
    z-index: 1;
  }

  @media (max-width: 600px) {
    .chat-welcome-center {
      padding: 16px 12px;
    }
  }
  .message-row {
    display: flex;
    flex-direction: column;
  }
  .assistant-wrap {
    display: inline-flex;
    flex-direction: column;
    max-width: 82%;
    align-self: flex-start;
  }
  /* Approval / proposal cards bring their own card chrome. On narrow
     viewports the 82% cap leaves a wasteful right gutter and crunches
     the flowchart, so let the proposal stretch to the full chat
     column. Desktop keeps the standard bubble width. */
  @media (max-width: 870px) {
    .assistant-wrap--approval {
      display: flex;
      max-width: 100%;
      width: 100%;
      align-self: stretch;
    }
  }
  /* A scene card lays its tiles out in fixed-width grid tracks, and this
     wrap is inline-flex — sized to its widest content, which is the sentence
     above the card far more often than the card itself. So the column count
     followed the prose: the same scene read as two columns under "I've
     loaded the scene X for refinement. What changes would you like to make?"
     and as one under "I've updated it so both stores open to 45%", one
     message apart in the same conversation.

     The bubble is given the width the TILES ask for instead, so the grid
     decides its own layout. Two of .scene-ent-list's 280px tracks, their
     10px gap, and this bubble's 16px padding and 1px border on each side:
     570 + 34. Below that the min() hands the row back to the tiles, which is
     what the narrow-viewport rule above already does — and this must stay
     after that rule to win the width on a scene card. */
  .assistant-wrap--scene {
    max-width: 100%;
    width: min(100%, 604px);
  }
  /* One tile asks for one track: a lone entity gains no dead column. */
  .assistant-wrap--scene-single {
    width: min(100%, 314px);
  }
  .bubble {
    max-width: 82%;
    padding: 12px 16px;
    border-radius: 16px;
    font-size: 14px;
    line-height: 1.5;
    word-wrap: break-word;
  }
  .bubble.user {
    align-self: flex-end;
    background: var(--selora-zinc-800) !important;
    color: var(--selora-zinc-200) !important;
    border: 1px solid var(--selora-accent) !important;
    border-bottom-right-radius: 4px;
  }
  /* User messages are inserted verbatim via textContent, so newlines
     are real text nodes. Preserve them (and wrap long lines) instead of
     collapsing the message to a single line. */
  .bubble.user .msg-content {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  /* Shrink-to-fit gives an auto-fill grid one column: a reply with tiles
     takes the room it is allowed (the wrap's 82%), so they sit side by side.
     Tiles in the reply's own text only: scene and approval cards size
     themselves. */
  .assistant-wrap:not(.assistant-wrap--scene):not(
      .assistant-wrap--approval
    ):has(.msg-content .selora-entity-grid) {
    width: 82%;
  }
  .assistant-wrap:not(.assistant-wrap--scene):not(.assistant-wrap--approval)
    .bubble.assistant:has(.msg-content .selora-entity-grid) {
    align-self: stretch;
    max-width: 100%;
  }
  .bubble.assistant {
    align-self: flex-start;
    background: var(--card-background-color);
    box-shadow: var(--card-box-shadow);
    border: 1px solid var(--selora-zinc-700);
    border-bottom-left-radius: 4px;
  }
  /* When the assistant bubble's only content is an approval card, the
     card already provides its own border + background — wrapping it
     in the standard bubble shell would nest two cards. Strip the
     bubble chrome so the card sits flush against the chat column. */
  .bubble.assistant.bubble--approval {
    background: transparent;
    box-shadow: none;
    border: none;
    padding: 0;
  }
  /* While drafting an automation/scene the bubble's only content is the
     amber progress box, which has its own border + background. Wrapping it
     in the standard bubble shell nests two rounded boxes — strip the bubble
     chrome so only the progress box shows. */
  .bubble.assistant.bubble--spinner-only {
    background: transparent;
    box-shadow: none;
    border: none;
    padding: 0;
  }
  .bubble-meta {
    font-size: 10px;
    opacity: 0.5;
    margin-top: 0;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  /* The meta row only adds space above itself when it actually shows
     something: the streaming label (a bare span), a REAL action group
     (proposal/quick chips actually rendered — not an empty .msg-quick
     wrapper), a hovered feedback cluster, or a chosen/just-copied state.
     Keyed on the rendered group classes, not .msg-quick, because that
     wrapper is present even when renderProposalActions yields nothing —
     which would otherwise pad empty space above the next message. */
  .bubble-meta:has(> span),
  .bubble-meta:has(.qa-group),
  .bubble-meta:has(.automation-card-actions),
  .bubble-meta:has(.automation-workflow),
  .bubble-meta:has(.msg-actions) {
    margin-top: 8px;
  }
  /* The action group inside msg-quick brings its own top margin meant
     for when it sat on the bubble; the meta row now owns that spacing. */
  .msg-quick .automation-card-actions,
  .msg-quick .automation-workflow,
  .msg-quick .qa-group {
    margin-top: 0;
  }
  .bubble.user + .bubble-meta {
    align-self: flex-end;
  }
  .bubble.assistant + .bubble-meta {
    align-self: flex-start;
  }
  .copy-msg-row {
    display: flex;
    justify-content: flex-end;
    margin-top: 4px;
  }
  /* The feedback cluster always reserves its vertical space (the row keeps
     its natural height whether or not the buttons are visible), so hovering
     only fades the buttons in — it never grows the layout and shifts the
     messages below. Hidden via opacity alone, not max-height/display, so
     the space stays claimed and the fade still animates. */
  .msg-actions {
    display: flex;
    align-items: center;
    gap: 2px;
    opacity: 0;
    transition: opacity 0.15s ease;
    /* Linger on mouse-leave so the cursor can travel down to a button
       without the row losing :hover snatching it away mid-click. */
    transition-delay: 0.6s;
  }
  .message-row:hover .msg-actions,
  .msg-actions:has(.active),
  .msg-actions:has(.copied) {
    opacity: 1;
    transition-delay: 0s;
  }
  /* Touch devices have no real hover — reveal the buttons permanently so
     they're reachable without a hover state to trigger them. */
  @media (hover: none) {
    .msg-actions {
      opacity: 1;
      transition-delay: 0s;
    }
  }
  /* Quick-action chips share the row with the feedback buttons, pinned
     right. Drop the chip group's standalone top margin so it lines up
     with the buttons; on a narrow screen the meta row wraps and this
     block keeps its own gap consistent. */
  .msg-quick {
    margin-left: auto;
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 8px;
  }
  .msg-quick .qa-group {
    margin-top: 0;
    justify-content: flex-end;
  }
  .msg-action-btn {
    background: none;
    border: none;
    padding: 4px;
    cursor: pointer;
    opacity: 0.6;
    transition:
      opacity 0.15s,
      color 0.15s,
      background 0.15s;
    color: inherit;
    line-height: 1;
    border-radius: 6px;
    display: inline-flex;
    align-items: center;
  }
  .msg-action-btn:hover {
    opacity: 1;
    background: var(--secondary-background-color, rgba(0, 0, 0, 0.06));
  }
  .msg-action-btn:active {
    transform: scale(0.85);
  }
  .msg-action-btn.active {
    opacity: 1;
    color: var(--selora-accent, #fbbf24);
  }
  .msg-action-btn.copied {
    opacity: 1;
    color: var(--success-color, #4caf50);
  }
  /* Click feedback: a quick pop on the icon. Applied via a transient
     .pulse class (re-added on every click) so repeated clicks re-fire. */
  .msg-action-btn.pulse ha-icon,
  .selora-code-copy.pulse svg {
    animation: msg-action-pop 0.3s ease;
  }
  @keyframes msg-action-pop {
    0% {
      transform: scale(1);
    }
    40% {
      transform: scale(1.35);
    }
    100% {
      transform: scale(1);
    }
  }
  /* Per-fence copy button overlaid top-right of a code block. The
     button lives inside an innerHTML blob so it has no lit listener —
     clicks bubble to the message span (see _onCodeCopyClick). */
  .selora-code-block {
    position: relative;
  }
  .selora-code-block .selora-code-copy {
    position: absolute;
    top: 6px;
    right: 6px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    border: none;
    border-radius: 6px;
    background: var(--secondary-background-color, rgba(255, 255, 255, 0.1));
    color: var(--primary-text-color, #e4e4e7);
    cursor: pointer;
    opacity: 0;
    line-height: 0;
    transition:
      opacity 0.15s,
      color 0.15s;
  }
  .selora-code-block:hover .selora-code-copy {
    opacity: 0.7;
  }
  .selora-code-block .selora-code-copy:hover {
    opacity: 1;
  }
  .selora-code-block .selora-code-copy:active {
    transform: scale(0.85);
  }
  .selora-code-block .selora-code-copy.copied {
    opacity: 1;
    color: var(--success-color, #4caf50);
  }
  .bubble.assistant strong {
    color: var(--primary-text-color);
    font-weight: 700;
  }
  /* Entity-list grid: hosts real HA hui-tile-card elements. Cards
     bring their own borders, padding, theming, click target — the
     grid only handles layout. Single-entity references render here
     too as a one-card grid; uniform look across all mentions. The
     minmax(240px, 1fr) sizing matches the default cell width HA uses
     on tile-style dashboard sections, so chat tiles don't truncate
     the friendly name (180px was too tight for long room names). */
  /* A page, not a device. Deliberately smaller and quieter than an entity
     tile: one row, link-coloured on hover, so a glance tells the two apart. */
  .selora-dashboard-link {
    /* Block-level, shrink-to-fit. As an inline-flex box it sat on the last
       line of the prose — a top margin does not move an inline box onto a new
       line — so the card landed mid-sentence, and a paragraph that wrapped
       put it beside the last two words. fit-content keeps it card-shaped
       rather than stretching to the bubble, and being block-level is also
       what stacks two of them without a <br> to carry the layout. */
    display: flex;
    width: fit-content;
    align-items: center;
    gap: 10px;
    margin: 8px 0 2px;
    padding: 8px 12px;
    border: 1px solid
      var(--selora-inner-card-border, var(--divider-color, #3f3f46));
    border-radius: 8px;
    background: var(--card-background-color, rgba(255, 255, 255, 0.02));
    color: var(--primary-text-color);
    text-decoration: none;
    max-width: 100%;
    transition:
      border-color 0.15s,
      background 0.15s;
  }
  .selora-dashboard-link:hover {
    border-color: var(--selora-accent);
    background: rgba(251, 191, 36, 0.06);
  }
  .selora-dashboard-link ha-icon {
    --mdc-icon-size: 20px;
    /* ha-icon is inline by default, so its svg sits on the text baseline and
       rides high against a two-line label. A fixed box, centred, aligns it to
       the middle of the label instead of to the first line. */
    display: flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    color: var(--selora-accent-text);
    flex-shrink: 0;
  }
  .selora-dashboard-link-text {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .selora-dashboard-link-label {
    font-size: 13px;
    font-weight: 600;
    line-height: 1.2;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .selora-dashboard-link-path {
    font-size: 11px;
    opacity: 0.6;
    line-height: 1.2;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .selora-entity-grid {
    display: grid;
    /* minmax(240px, 280px) caps tile width at 280px even in a row
       with empty cells, so a single-tile row does not blow up the
       tile to the full bubble width while a multi-tile row keeps
       its cells at ~260px. Without the upper cap (previously 1fr),
       a lone tile in a wide bubble stretched 2x wider than a tile
       in a denser row, and the inconsistency read as a bug.
       align-items: stretch (default) still matches tiles to the
       tallest item in their row. Rows size to their natural
       content — we deliberately do NOT set grid-auto-rows: 1fr
       because that also stretches the area-header rows. */
    grid-template-columns: repeat(auto-fill, minmax(240px, 280px));
    gap: 8px;
    margin: 12px 0;
    width: 100%;
  }
  .selora-entity-grid > * {
    /* Let each tile size itself to its natural content height. A
       previous version forced height: 100% so feature-less tiles
       would match the height of light tiles in the same row, but
       HA's light-brightness feature interprets the extra row
       height as room to grow and renders a comically oversized
       slider. Natural sizing keeps every feature rendering at HA's
       intended thickness, even if it means a switch tile is
       shorter than a neighbouring light tile in the same row. */
    min-width: 0;
    /* Lift the card off the chat bubble. Layered shadow (tight inner
       contact + softer ambient drop) reads as physical depth so the
       embedded widget visibly pops rather than sitting flush. The top
       border-color highlight reinforces the upper edge to sell the
       lifted look in dark mode. */
    --ha-card-border-color: var(--selora-zinc-700);
    --ha-card-box-shadow:
      0 1px 2px rgba(0, 0, 0, 0.3), 0 6px 16px rgba(0, 0, 0, 0.35);
  }
  :host(:not([dark])) .selora-entity-grid > * {
    --ha-card-border-color: var(--divider-color);
    --ha-card-box-shadow:
      0 1px 2px rgba(0, 0, 0, 0.06), 0 4px 12px rgba(0, 0, 0, 0.1);
  }
  /* Suppress the stuck hover/focus tint that hui-entities-card paints
     on a row after the user taps it (the more-info dialog closes but
     the row keeps :focus-visible, leaving one card darker than the
     rest). Chat doesn't need a row-level affordance — the toggle/
     control inside the row is the click target. */
  .selora-entity-grid > *::part(content),
  .selora-entity-grid > * div.entity {
    background: transparent !important;
  }
  /* Area sub-headers in multi-area entity grids. The grid-column rule
     spans the header across the full row so the next row of tiles
     starts cleanly under it. Layout matches HA dashboard section
     headers: small uppercase label with the area icon to its left. */
  .selora-tiles-more {
    grid-column: 1 / -1;
    justify-self: start;
  }
  .selora-entity-grid > [hidden] {
    display: none !important;
  }
  /* A collapsed area: the header becomes a row that opens its tiles. */
  .selora-area-header.selora-area-toggle {
    width: 100%;
    margin: 0;
    padding: 10px 12px;
    border: 1px solid var(--divider-color);
    border-radius: 10px;
    background: transparent;
    font-family: inherit;
    cursor: pointer;
    text-align: left;
  }
  .selora-area-header.selora-area-toggle:hover {
    background: var(--secondary-background-color);
  }
  .selora-area-header.selora-area-toggle:first-child {
    margin-top: 0;
  }
  .selora-area-count {
    margin-left: auto;
    font-variant-numeric: tabular-nums;
  }
  .selora-area-chevron {
    --mdc-icon-size: 18px;
    width: 18px;
    height: 18px;
    display: inline-flex;
    transition: transform 0.15s ease;
  }
  .selora-area-toggle[aria-expanded="true"] .selora-area-chevron {
    transform: rotate(180deg);
  }
  .selora-area-header {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    font-weight: 600;
    line-height: 1;
    color: var(--secondary-text-color);
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin-top: 8px;
    margin-bottom: -2px;
  }
  .selora-area-header:first-child {
    margin-top: 0;
  }
  .selora-area-icon {
    /* Match the cap-height of the 12px uppercase label so the icon
       sits flush with the text, not floating above it. ha-icon needs
       both the CSS variable AND an explicit box size — the variable
       controls the SVG glyph, the box prevents the host element from
       reserving its 24px default and pushing the label down. */
    --mdc-icon-size: 14px;
    width: 14px;
    height: 14px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    color: var(--secondary-text-color);
    flex-shrink: 0;
  }
  /* ---- Stream interruption notice ---- */
  .stream-interrupt {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 12px;
    padding: 8px 10px;
    border-radius: 8px;
    background: rgba(244, 67, 54, 0.08);
    border: 1px solid rgba(244, 67, 54, 0.25);
    color: var(--error-color, #f44336);
    font-size: 13px;
  }
  .stream-interrupt-text {
    flex: 1;
    color: var(--primary-text-color);
  }
  /* Retry link in the bubble-meta — matches "Selora AI · time" rhythm
     but uses the accent colour so the failure state is visible without
     resorting to a button-style chip. */
  .stream-interrupt-retry {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 0;
    border: none;
    background: none;
    color: var(--selora-accent, #fbbf24);
    font: inherit;
    font-weight: 600;
    cursor: pointer;
    opacity: 0.85;
    transition: opacity 120ms ease;
  }
  .stream-interrupt-retry:hover,
  .stream-interrupt-retry:focus-visible {
    opacity: 1;
    text-decoration: underline;
    outline: none;
  }
  .stream-interrupt-retry ha-icon {
    color: var(--selora-accent, #fbbf24);
  }

  /* ---- Chat input ---- */
  .chat-input {
    max-width: 1200px;
    margin: 0 auto;
    box-sizing: border-box;
    width: 100%;
    background: transparent;
    display: block;
    padding: 0;
  }

  .composer-styled {
    position: relative;
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 56px;
    border: 1px solid rgba(251, 191, 36, 0.5);
    border-radius: 18px;
    padding: 10px 10px 10px 24px;
    background: var(--card-background-color, #27272a);
    box-sizing: border-box;
    overflow: hidden;
    box-shadow:
      0 1px 2px rgba(0, 0, 0, 0.18),
      inset 0 1px 0 rgba(255, 255, 255, 0.03);
    transition:
      border-color 0.25s ease,
      box-shadow 0.25s ease;
  }
  .composer-styled:focus-within {
    border-color: rgba(251, 191, 36, 0.55);
    box-shadow:
      0 0 0 1px rgba(251, 191, 36, 0.14),
      0 10px 30px rgba(0, 0, 0, 0.18),
      inset 0 1px 0 rgba(255, 255, 255, 0.04);
  }
  /* Welcome variant: a contained, centred input. */
  .composer-welcome {
    position: relative;
    z-index: 1;
    width: 100%;
    max-width: 640px;
  }
  /* Top edge: 1px gradient line, brightest in the middle */
  .composer-styled::before {
    content: "";
    position: absolute;
    top: 0;
    left: 24px;
    right: 24px;
    height: 1px;
    background: linear-gradient(
      90deg,
      transparent 0%,
      rgba(245, 158, 11, 0.85) 50%,
      transparent 100%
    );
    pointer-events: none;
    z-index: 0;
  }
  /* Bottom edge: matching 1px gradient line */
  .composer-styled::after {
    content: "";
    position: absolute;
    bottom: 0;
    left: 24px;
    right: 24px;
    height: 1px;
    background: linear-gradient(
      90deg,
      transparent 0%,
      rgba(245, 158, 11, 0.85) 50%,
      transparent 100%
    );
    pointer-events: none;
    z-index: 0;
  }
  /* Soft halos sitting above and below the composer, centered on the glow line */
  .welcome-composer-area::before,
  .welcome-composer-area::after {
    content: "";
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    width: 70%;
    max-width: 520px;
    height: 32px;
    background: radial-gradient(
      ellipse 50% 100% at center,
      rgba(251, 191, 36, 0.55) 0%,
      rgba(245, 158, 11, 0.22) 35%,
      rgba(245, 158, 11, 0.06) 65%,
      transparent 100%
    );
    filter: blur(5px);
    pointer-events: none;
    z-index: 0;
  }
  .welcome-composer-area::before {
    top: calc(50% - 27px - 16px);
  }
  .welcome-composer-area::after {
    top: calc(50% + 27px - 16px);
  }
  /* Docked halos are shorter: the quick actions sit right above. */
  .dock-composer-area::before,
  .dock-composer-area::after {
    content: "";
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    width: 60%;
    max-width: 520px;
    height: 24px;
    background: radial-gradient(
      ellipse 50% 100% at center,
      rgba(251, 191, 36, 0.5) 0%,
      rgba(245, 158, 11, 0.2) 35%,
      rgba(245, 158, 11, 0.05) 65%,
      transparent 100%
    );
    filter: blur(5px);
    pointer-events: none;
    z-index: 0;
  }
  .dock-composer-area::before {
    top: calc(var(--dock-composer-gap) - 12px);
  }
  .dock-composer-area::after {
    bottom: calc(var(--dock-composer-gap-bottom) - 12px);
  }
  .composer-styled:focus-within::before,
  .composer-styled:focus-within::after {
    background: linear-gradient(
      90deg,
      transparent 0%,
      rgba(251, 191, 36, 1) 50%,
      transparent 100%
    );
  }
  .welcome-center-content .composer-styled {
    margin: 0;
  }
  .chat-input-wrapper .composer-styled {
    margin: var(--dock-composer-gap, 10px) auto
      var(--dock-composer-gap-bottom, 10px);
    max-width: calc(1200px - 48px);
    width: calc(100% - 48px);
  }
  @media (max-width: 600px) {
    .dock-composer-area {
      --dock-composer-gap: 8px;
      --dock-composer-gap-bottom: 18px;
    }
    .chat-input-wrapper .composer-styled {
      margin: var(--dock-composer-gap, 8px) auto
        var(--dock-composer-gap-bottom, 8px);
      width: calc(100% - 24px);
    }
  }

  .composer-textarea {
    position: relative;
    z-index: 1;
    flex: 1 1 auto;
    min-width: 0;
    width: auto;
    min-height: 36px;
    resize: none;
    border: none;
    outline: none;
    background: transparent;
    color: var(--primary-text-color);
    font-family: inherit;
    font-size: 15px;
    /* The caret is drawn the full height of the line box, so a loose
       line-height leaves a bare bar towering over the placeholder's
       ~12px glyphs. 20px keeps multi-line text comfortable while the
       caret stays close to the text it belongs to; the padding makes up
       the difference so the one-row box is still 36px. */
    line-height: 20px;
    padding: 8px 0;
    margin: 0;
    max-height: 200px;
    overflow-y: auto;
    box-sizing: border-box;
    display: block;
    vertical-align: middle;
    /* Amber rather than the default white bar: against the faint grey
       placeholder it reads as part of the composer instead of a stray
       mark sitting on top of the text. */
    caret-color: var(--selora-accent, #fbbf24);
  }
  .composer-textarea::placeholder {
    color: var(--secondary-text-color);
    opacity: 0.7;
  }
  .composer-textarea:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .composer-send {
    position: relative;
    z-index: 1;
    flex: 0 0 36px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(135deg, #fcd34d 0%, #fbbf24 50%, #f59e0b 100%);
    border: none;
    cursor: pointer;
    width: 36px;
    height: 36px;
    border-radius: 50%;
    color: #1a1300;
    --mdc-icon-size: 18px;
    margin: 0;
    padding: 0;
    box-shadow:
      0 1px 2px rgba(0, 0, 0, 0.35),
      0 0 12px -2px rgba(251, 191, 36, 0.55),
      inset 0 1px 0 rgba(255, 255, 255, 0.35);
    transition:
      transform 0.15s ease,
      box-shadow 0.2s ease,
      opacity 0.15s ease;
  }
  .composer-send ha-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    line-height: 0;
  }
  .composer-send:hover {
    transform: scale(1.06);
    box-shadow:
      0 2px 4px rgba(0, 0, 0, 0.4),
      0 0 18px -2px rgba(251, 191, 36, 0.7),
      inset 0 1px 0 rgba(255, 255, 255, 0.4);
  }
  .composer-send:active {
    transform: scale(0.96);
  }
  /* Hover, when there is something to send: light crosses the orb and the
     arrow takes off, coming back in from below. The sheen is a band on a
     layer three times the orb's width, moved across by background-position;
     the orb clips it (overflow) but not its own glow (box-shadow). */
  .composer-send {
    overflow: hidden;
  }
  .composer-send::after {
    content: "";
    position: absolute;
    inset: 0;
    border-radius: inherit;
    background: linear-gradient(
        105deg,
        transparent 38%,
        rgba(255, 255, 255, 0.55) 50%,
        transparent 62%
      )
      100% 0 / 300% 100% no-repeat;
    pointer-events: none;
  }
  .composer-send:hover:not(:disabled)::after {
    background-position: 0 0;
    transition: background-position 0.7s cubic-bezier(0.22, 1, 0.36, 1);
  }
  .composer-send:hover:not(:disabled) ha-icon[icon="mdi:arrow-up"] {
    animation: composer-send-launch 0.55s cubic-bezier(0.22, 1, 0.36, 1);
  }
  @keyframes composer-send-launch {
    0% {
      transform: translateY(0);
      opacity: 1;
    }
    40% {
      transform: translateY(-150%);
      opacity: 0;
    }
    41% {
      transform: translateY(150%);
      opacity: 0;
    }
    100% {
      transform: translateY(0);
      opacity: 1;
    }
  }
  /* Nothing to send: a quiet glass orb, so it reads as resting rather than as
     a gold button that ignores the pointer. It turns gold once there is
     something to send. */
  .composer-send:disabled {
    cursor: default;
    transform: none;
    background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
    color: var(--secondary-text-color);
    box-shadow: inset 0 0 0 1px
      color-mix(in srgb, var(--primary-text-color) 12%, transparent);
  }
  :host([dark]) .composer-send:disabled {
    background: rgba(255, 244, 222, 0.07);
    color: rgba(255, 244, 222, 0.45);
    box-shadow:
      inset 0 0 0 1px rgba(255, 236, 200, 0.14),
      var(--selora-glass-edges, 0 0 #0000);
  }
  .composer-send:disabled:hover {
    transform: none;
  }
  .typing-bubble {
    align-self: flex-start;
    background-color: var(--card-background-color);
    box-shadow: var(--card-box-shadow);
    border-radius: 18px;
    border-bottom-left-radius: 4px;
    padding: 16px 22px;
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .typing-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background-color: var(--secondary-text-color);
    animation: typingBounce 1.4s infinite ease-in-out both;
  }
  .typing-dot:nth-child(1) {
    animation-delay: 0s;
  }
  .typing-dot:nth-child(2) {
    animation-delay: 0.2s;
  }
  .typing-dot:nth-child(3) {
    animation-delay: 0.4s;
  }
  .streaming-cursor::after {
    content: "";
    display: inline-block;
    width: 2px;
    height: 1em;
    background-color: var(--primary-text-color);
    margin-left: 2px;
    vertical-align: text-bottom;
    animation: blink 0.7s step-end infinite;
  }

  /* ---- Composer autocomplete ---- */
  /* Positioned ancestor for the dropdown. The composer-styled element
     itself has overflow:hidden for the welcome-variant glow, which
     would clip the suggestions if anchored to it. */
  .composer-wrap {
    position: relative;
    width: 100%;
  }
  .composer-autocomplete {
    position: absolute;
    bottom: calc(100% + 6px);
    left: 0;
    right: 0;
    z-index: 10;
    background: var(--card-background-color, #27272a);
    border: 1px solid var(--divider-color);
    border-radius: 12px;
    box-shadow:
      0 8px 24px rgba(0, 0, 0, 0.3),
      0 1px 2px rgba(0, 0, 0, 0.18);
    /* overflow shorthand sets both axes in one go — clip horizontally,
       scroll vertically. Previous ordering ("overflow: hidden" then
       "overflow-y: auto") was overriding in some browsers so the body
       couldn't scroll when results spilled past max-height. */
    overflow: hidden auto;
    max-height: 320px;
    /* Round the inner content corners too so the scroll thumb doesn't
       paint over the dropdown's border radius. */
    overscroll-behavior: contain;
  }
  .composer-autocomplete-header {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--secondary-text-color);
    background: rgba(255, 255, 255, 0.02);
    border-bottom: 1px solid var(--divider-color);
  }
  /* Add breathing room and a clear divider before secondary section
     headers (Areas after Devices) so the two groups read as distinct
     instead of a single run of rows under a single label. */
  .composer-autocomplete-header:not(:first-child) {
    margin-top: 6px;
    border-top: 1px solid var(--divider-color);
  }
  .composer-autocomplete-header ha-icon {
    --mdc-icon-size: 14px;
  }
  .composer-autocomplete-item {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    cursor: pointer;
    font-size: 14px;
    color: var(--primary-text-color);
    border: none;
    background: transparent;
    width: 100%;
    text-align: left;
    font-family: inherit;
  }
  .composer-autocomplete-item:hover,
  .composer-autocomplete-item.active {
    background: rgba(251, 191, 36, 0.1);
  }
  .composer-autocomplete-item ha-icon {
    --mdc-icon-size: 18px;
    color: var(--secondary-text-color);
    flex-shrink: 0;
  }
  .composer-autocomplete-label {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .composer-autocomplete-area {
    font-size: 11px;
    color: var(--secondary-text-color);
    flex-shrink: 0;
  }
  .composer-autocomplete-hint {
    padding: 4px 12px 6px;
    font-size: 10px;
    color: var(--secondary-text-color);
    text-align: right;
    opacity: 0.7;
  }

  /* Wrap textarea + chips in a column so chips sit inside the rounded
     composer border instead of overflowing the page edge. */
  .composer-input-col {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  /* The textarea sits inside this relative wrapper so the ghost-text
     overlay can be absolutely positioned over the same area without
     affecting layout. */
  .composer-textarea-wrap {
    position: relative;
    display: flex;
  }
  .composer-textarea-wrap > .composer-textarea {
    flex: 1 1 auto;
    position: relative;
    z-index: 1;
    background: transparent;
  }
  /* Ghost suffix: absolutely positioned at the caret's measured pixel
     coordinates by _renderGhostOverlay (left/top/line-height inline).
     Pointer events pass through so clicks still focus the textarea. */
  .composer-ghost-suffix {
    position: absolute;
    pointer-events: none;
    z-index: 2;
    white-space: pre;
    font-family: inherit;
    font-size: 15px;
    color: var(--secondary-text-color);
    opacity: 0.5;
  }
  /* Accepts the predicted next message shown as the placeholder; doubles as
     the hint that Tab does the same. */
  .composer-next-accept {
    flex: 0 0 auto;
    align-self: center;
    margin-left: 6px;
    padding: 1px 6px;
    font: inherit;
    font-size: 11px;
    line-height: 16px;
    color: var(--secondary-text-color);
    background: transparent;
    border: 1px solid var(--divider-color);
    border-radius: 4px;
    cursor: pointer;
    position: relative;
    z-index: 2;
  }
  .composer-next-accept:hover {
    color: var(--primary-text-color);
    border-color: var(--secondary-text-color);
  }
  /* Touch screens have no Tab key: the button shows what it does instead,
     sized for a finger. */
  .composer-next-icon {
    display: none;
    --mdc-icon-size: 18px;
  }
  @media (hover: none) {
    .composer-next-accept {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 36px;
      height: 36px;
      padding: 0;
      border-radius: 50%;
    }
    .composer-next-key {
      display: none;
    }
    .composer-next-icon {
      display: inline-flex;
    }
  }
  /* Inline chips showing resolved entity selections, rendered just above
     the typed text inside the composer box. */
  .composer-selections-inline {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }
  .composer-selection-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    font-size: 11px;
    border-radius: 10px;
    background: rgba(251, 191, 36, 0.12);
    color: var(--primary-text-color);
    border: 1px solid rgba(251, 191, 36, 0.25);
  }
  .composer-selection-chip ha-icon {
    --mdc-icon-size: 12px;
    color: rgba(251, 191, 36, 0.9);
  }
  .composer-selection-chip button {
    background: none;
    border: none;
    cursor: pointer;
    color: var(--secondary-text-color);
    padding: 0 2px;
    font-size: 13px;
    line-height: 1;
  }
  .composer-selection-chip button:hover {
    color: var(--primary-text-color);
  } /* Quiet ghost sibling of .composer-send — opens the image file picker.
     Only rendered when the active model supports vision. */
  .composer-attach {
    position: relative;
    z-index: 1;
    flex: 0 0 36px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 36px;
    height: 36px;
    margin: 0;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: var(--secondary-text-color);
    cursor: pointer;
    --mdc-icon-size: 20px;
  }
  .composer-attach:hover:not(:disabled) {
    color: var(--primary-text-color);
    background: rgba(251, 191, 36, 0.12);
  }
  .composer-attach ha-icon {
    transition: transform 0.3s cubic-bezier(0.22, 1, 0.36, 1);
  }
  .composer-attach:hover:not(:disabled) ha-icon {
    transform: scale(1.1) rotate(-8deg);
  }
  @media (prefers-reduced-motion: reduce) {
    .composer-send:hover:not(:disabled)::after,
    .composer-attach ha-icon {
      transition: none;
    }
    .composer-send:hover:not(:disabled) ha-icon[icon="mdi:arrow-up"] {
      animation: none;
    }
    .composer-attach:hover:not(:disabled) ha-icon {
      transform: none;
    }
  }
  .composer-attach:disabled {
    opacity: 0.4;
    cursor: default;
  }
  /* Drag-and-drop target state while image files hover the composer. */
  .composer-styled.composer-dragover {
    border-color: rgba(251, 191, 36, 0.8);
    box-shadow: 0 0 0 1px rgba(251, 191, 36, 0.25);
  }
  /* Full-pane drop target shown while a file drag is in flight anywhere
     over the panel. Purely visual — pointer events pass through so the
     drop lands on the composer / global guard. */
  .chat-drop-overlay {
    position: absolute;
    inset: 8px;
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 2px dashed rgba(251, 191, 36, 0.65);
    border-radius: 18px;
    background: color-mix(
      in srgb,
      var(--card-background-color, #27272a) 78%,
      transparent
    );
    pointer-events: none;
  }
  .chat-drop-overlay-inner {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    font-size: 15px;
    font-weight: 600;
    color: var(--primary-text-color);
  }
  .chat-drop-overlay-inner ha-icon {
    --mdc-icon-size: 40px;
    color: rgba(251, 191, 36, 0.9);
  }
  /* Pending image attachments (dropped/pasted screenshots), rendered as
     thumbnails above the typed text inside the composer box. */
  .composer-attachments {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .composer-attachment {
    position: relative;
    display: inline-flex;
  }
  .composer-attachment img {
    width: 48px;
    height: 48px;
    object-fit: cover;
    border-radius: 8px;
    border: 1px solid var(--divider-color, rgba(255, 255, 255, 0.12));
  }
  .composer-attachment-remove {
    position: absolute;
    top: -6px;
    right: -6px;
    width: 16px;
    height: 16px;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: var(--secondary-background-color, #3f3f46);
    color: var(--primary-text-color);
    font-size: 11px;
    line-height: 16px;
    text-align: center;
    cursor: pointer;
  }
  .composer-attachment-remove:hover {
    background: var(--divider-color, #52525b);
  }
  .composer-attachment-notice {
    font-size: 11px;
    color: var(--secondary-text-color);
  }
  /* Screenshot thumbnails inside a sent user bubble. */
  .bubble-attachments {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
  }
  .bubble-attachments img {
    max-width: 180px;
    max-height: 140px;
    border-radius: 10px;
    border: 1px solid var(--divider-color, rgba(255, 255, 255, 0.12));
  }

  /* Login fields for a camera on the Frigate card (frigate-cameras.js): side
     by side under the camera's name, stacked full width on a phone, where two
     columns beside an indent leave each field too narrow to read. */
  .frigate-login {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin: 6px 0 2px 32px;
  }
  .frigate-login label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  /* The settings field style assumes the page behind it; on the card it
     disappears, so the fields get a border drawn from the text colour and
     an accent ring when focused. */
  .setup-step {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 4px 0;
    font-size: 13px;
    line-height: 1.5;
  }
  .setup-step p {
    margin: 0;
  }
  .setup-title {
    font-weight: 600;
  }
  .setup-field,
  .setup-choice {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .setup-choice {
    flex-direction: row;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    color: var(--primary-text-color);
  }
  .setup-section {
    display: flex;
    flex-direction: column;
    gap: 8px;
    border: none;
    padding: 0;
    margin: 0;
  }
  .setup-error {
    color: var(--error-color);
  }
  .setup-steps {
    margin: 0;
    padding-left: 20px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .setup-step code {
    font-size: 12px;
  }
  .setup-again {
    display: flex;
  }
  .setup-field input:not([type="checkbox"]),
  .setup-field select,
  .frigate-login input,
  .faces-name input {
    width: 100%;
    box-sizing: border-box;
    background: var(--primary-background-color, #18181b);
    border: 1px solid
      color-mix(in srgb, var(--secondary-text-color, #a1a1aa) 45%, transparent);
    cursor: text;
  }
  .setup-field input:hover,
  .setup-field select:hover,
  .frigate-login input:hover,
  .faces-name input:hover {
    border-color: color-mix(
      in srgb,
      var(--secondary-text-color, #a1a1aa) 70%,
      transparent
    );
  }
  .setup-field input:focus,
  .setup-field select:focus,
  .frigate-login input:focus,
  .faces-name input:focus {
    border-color: var(--selora-accent);
    box-shadow: 0 0 0 3px
      color-mix(in srgb, var(--selora-accent) 25%, transparent);
  }
  .frigate-login label {
    color: var(--primary-text-color);
  }
  .frigate-camera-error {
    margin: 4px 0 0 32px;
    font-size: 12px;
    color: var(--error-color, #ef4444);
  }
  .frigate-camera-fix {
    display: flex;
    gap: 6px;
    align-items: flex-start;
    font-size: 12px;
    line-height: 1.4;
    color: var(--secondary-text-color);
  }
  .frigate-camera-fix ha-icon {
    --mdc-icon-size: 16px;
    flex: none;
    color: var(--warning-color, #f59e0b);
  }
  @media (max-width: 600px) {
    .frigate-login {
      grid-template-columns: 1fr;
      margin-left: 0;
    }
    .frigate-camera-error {
      margin-left: 0;
    }
  }

  /* What the cameras saw (camera-events-card.js): snapshot tiles, and the
     one opened, large, above them. */
  .camera-events {
    margin-top: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .camera-events-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
    gap: 8px;
  }
  .camera-event {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 0;
    border: none;
    background: none;
    text-align: left;
    cursor: pointer;
    color: var(--primary-text-color);
    font: inherit;
    min-width: 0;
  }
  .camera-event-thumb {
    position: relative;
    aspect-ratio: 4 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: var(--secondary-background-color);
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--secondary-text-color);
  }
  .camera-event-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .camera-event-play {
    position: absolute;
    right: 6px;
    bottom: 6px;
    --mdc-icon-size: 22px;
    color: #fff;
    filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.6));
  }
  .camera-event-what,
  .camera-event-when {
    font-size: 12px;
    line-height: 1.3;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .camera-event-when,
  .camera-events-more {
    color: var(--secondary-text-color);
    font-size: 12px;
  }
  .camera-event-open img,
  .camera-event-open video {
    width: 100%;
    max-height: 420px;
    object-fit: contain;
    border-radius: 8px;
    background: #000;
    display: block;
  }
  /* Under the open event: what and when, then Frigate's pages as pills like
     the camera ideas, and a round close button. Wraps on a phone. */
  .camera-event-open-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 8px;
  }
  .camera-event-open-caption {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 8px;
    min-width: 0;
    margin-right: auto;
  }
  .camera-event-open-what {
    font-size: 13px;
    font-weight: 500;
    color: var(--primary-text-color);
  }
  .camera-event-open-when {
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .camera-event-links {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .camera-event-link {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    font: inherit;
    font-size: 12px;
    font-weight: 600;
    color: var(--primary-text-color);
    background: transparent;
    border: 1px solid
      var(--selora-inner-card-border, var(--divider-color, #3f3f46));
    border-radius: 999px;
    cursor: pointer;
    --mdc-icon-size: 16px;
    transition: border-color 0.15s;
  }
  .face-library {
    margin-top: 10px;
  }
  .camera-event-link ha-icon {
    color: var(--selora-accent-text);
  }
  .camera-event-close {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    padding: 0;
    color: var(--secondary-text-color);
    background: transparent;
    border: 1px solid
      var(--selora-inner-card-border, var(--divider-color, #3f3f46));
    border-radius: 50%;
    cursor: pointer;
    --mdc-icon-size: 16px;
    transition:
      border-color 0.15s,
      color 0.15s;
  }
  .camera-event-link:hover,
  .camera-event-close:hover {
    border-color: var(--selora-accent);
  }
  .camera-event-close:hover {
    color: var(--primary-text-color);
  }

  /* Frigate result card (render-frigate-result.js): the cameras added,
     changed or removed, what a changed one looks for now, then each live
     one's preview and controls once Frigate has brought it back. */
  .frigate-result {
    margin-top: 12px;
  }
  .frigate-result-camera + .frigate-result-camera {
    margin-top: 14px;
  }
  .frigate-result-name {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    font-weight: 600;
    color: var(--primary-text-color);
    --mdc-icon-size: 18px;
  }
  .frigate-result-name ha-icon {
    color: var(--secondary-text-color);
  }
  .frigate-result-name a {
    color: inherit;
    text-decoration: underline;
    text-decoration-color: var(--divider-color);
    text-underline-offset: 3px;
  }
  .frigate-result-name a:hover {
    text-decoration-color: currentColor;
  }
  .frigate-result-wait {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 8px 0 0 26px;
    font-size: 12px;
    color: var(--secondary-text-color);
    --mdc-icon-size: 16px;
  }
  .frigate-result-looks-for {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    margin: 8px 0 0 26px;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .frigate-result-object {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 10px;
    border: 1px solid var(--divider-color);
    border-radius: 999px;
    font-weight: 600;
    color: var(--primary-text-color);
    --mdc-icon-size: 14px;
  }
  .frigate-result-object ha-icon {
    color: var(--selora-accent-text);
  }
  .frigate-result-live {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 10px 0 0 26px;
    max-width: 420px;
  }
  .frigate-result-preview {
    display: block;
    width: 100%;
    padding: 0;
    border: 1px solid var(--divider-color);
    border-radius: 12px;
    overflow: hidden;
    aspect-ratio: 16 / 9;
    background: var(--secondary-background-color, rgba(255, 255, 255, 0.04));
    cursor: pointer;
  }
  .frigate-result-preview {
    position: relative;
  }
  .frigate-result-preview img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .frigate-result-no-picture {
    position: absolute;
    inset: 0;
    display: none;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 12px;
    font-size: 12px;
    text-align: center;
    color: var(--secondary-text-color);
    --mdc-icon-size: 28px;
  }
  .frigate-result-preview.is-missing img {
    visibility: hidden;
  }
  .frigate-result-preview.is-missing .frigate-result-no-picture {
    display: flex;
  }
  @media (max-width: 600px) {
    .frigate-result-wait,
    .frigate-result-looks-for,
    .frigate-result-live {
      margin-left: 0;
      max-width: none;
    }
  }

  /* A camera-descriptions question (render-describe-card.js): sections
     opened by the shared card heading, each with its picture beside its
     words, stacked on a phone. Pictures use the Frigate result
     card's frame. */
  /* The heading a guided conversation opens with (render-chat.js) tops
     Selora's first reply, as wide as the describe card, and runs to the
     bubble's border the same way. */
  .bubble--guided {
    width: 760px;
  }
  .chat-guide .card-heading--banner {
    margin: -12px -16px 0;
    padding: 16px;
    border-radius: 15px 15px 0 0;
  }
  .describe-card {
    display: flex;
    flex-direction: column;
    gap: 24px;
    width: 760px;
    max-width: 100%;
  }
  /* The opening banner runs to the reply's border: the bubble's padding
     (12px 16px) is taken back, and its words keep the 16px edge the
     content under it starts at. */
  .describe-card > .describe-section:first-child .card-heading--banner {
    margin: -12px -16px 0;
    padding: 16px;
    border-radius: 15px 15px 0 0;
  }
  .describe-section {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .describe-columns {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    align-items: start;
    gap: 20px;
  }
  .describe-side {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
  }
  @media (max-width: 700px) {
    .describe-columns {
      grid-template-columns: minmax(0, 1fr);
      gap: 12px;
    }
  }
  .describe-example-picture {
    cursor: default;
  }
  /* One icon column for the example and the points: every row an 18px icon
     on its first line of text, every text at the same left edge. */
  .describe-points {
    display: flex;
    flex-direction: column;
    gap: 12px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .describe-points li {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    font-size: 13px;
    line-height: 20px;
  }
  .describe-points li > ha-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 18px;
    height: 20px;
    --mdc-icon-size: 18px;
    color: var(--selora-accent-text);
  }
  .describe-point-pair {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }
  .describe-example-by {
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .describe-example-described {
    font-weight: 500;
    color: var(--primary-text-color);
  }
  .describe-done {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .describe-done-warn {
    color: var(--warning-color, #f59e0b);
  }
  .describe-question {
    font-size: 15px;
    font-weight: 600;
    line-height: 1.45;
  }

  /* Face recognition's people card (render-faces-card.js): who Frigate
     knows, then a name and the photos to add. */
  .faces-card--reply {
    margin-top: 10px;
  }
  .faces-status-icon {
    color: var(--success-color, #22c55e);
  }
  .faces-status-quiet {
    color: var(--secondary-text-color);
  }
  .faces-hint,
  .faces-nobody {
    font-size: 13px;
    line-height: 20px;
    color: var(--secondary-text-color);
  }
  .faces-wait {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    font-size: 13px;
  }
  .faces-people {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .faces-person {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    font: inherit;
    font-size: 13px;
    color: var(--primary-text-color);
    background: transparent;
    border: 1px solid
      var(--selora-inner-card-border, var(--divider-color, #3f3f46));
    border-radius: 999px;
    cursor: pointer;
    --mdc-icon-size: 16px;
    transition: border-color 0.15s;
  }
  .faces-person ha-icon {
    color: var(--selora-accent-text);
  }
  .faces-person:hover,
  .faces-person.is-picked {
    border-color: var(--selora-accent);
  }
  .faces-person-name {
    font-weight: 600;
  }
  .faces-person-count {
    color: var(--secondary-text-color);
  }
  .faces-form {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 10px;
  }
  .faces-name {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1 1 200px;
    max-width: 320px;
    font-size: 12px;
    color: var(--primary-text-color);
  }
  .faces-result {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .faces-failed {
    margin-left: 0;
  }

  /* Idea chips under a live camera on the Frigate result card
     (camera-ideas.js): automations its detection could drive. */
  .camera-ideas {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .camera-ideas-label {
    font-size: 12px;
    color: var(--secondary-text-color);
    margin-right: 2px;
  }
  .camera-idea-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
    color: var(--primary-text-color);
    background: transparent;
    border: 1px solid
      var(--selora-inner-card-border, var(--divider-color, #3f3f46));
    border-radius: 999px;
    cursor: pointer;
    --mdc-icon-size: 16px;
    transition: border-color 0.15s;
  }
  .camera-idea-chip:hover {
    border-color: var(--selora-accent);
  }
  .camera-idea-chip ha-icon {
    color: var(--selora-accent-text);
  }
`;
