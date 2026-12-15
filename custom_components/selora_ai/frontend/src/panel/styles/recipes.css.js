import { css } from "lit";

// The Recipes grid (`panel/recipe-grid.js`). Every card has the same
// shape, so a row lines up whatever the recipe: a fixed-height media
// strip, the body, and a footer pinned to the bottom.
export const recipeGridStyles = css`
  .recipes-header-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  /* The shared search box sizes itself for a row (flex-basis 400px);
     in the page's column that basis became its height. */
  .recipes-search.filter-input-wrap {
    flex: none;
    box-sizing: border-box;
    height: 38px;
    padding: 0 12px;
  }
  .recipe-chips {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }
  .recipe-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 999px;
    border: 1px solid var(--divider-color);
    background: transparent;
    color: var(--primary-text-color);
    font: inherit;
    font-size: 12px;
    line-height: 1.2;
    cursor: pointer;
  }
  .recipe-chip:hover {
    border-color: color-mix(in srgb, var(--selora-accent) 50%, transparent);
  }
  .recipe-chip.active {
    background: color-mix(in srgb, var(--selora-accent) 16%, transparent);
    border-color: color-mix(in srgb, var(--selora-accent) 55%, transparent);
  }
  .recipe-chip-count {
    color: var(--secondary-text-color);
  }
  .recipe-chips-divider {
    width: 1px;
    height: 20px;
    margin: 0 4px;
    background: var(--divider-color);
  }
  .recipe-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr));
    gap: 16px;
  }
  .recipe-tile {
    /* Fills, borders and glow take the bright gold; words and icons the
       darker one, readable on white. The darker gold mixed into a fill
       reads as brown. */
    --tile-tint: var(--selora-accent);
    --tile-ink: var(--selora-accent-text);
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border: 1px solid var(--divider-color);
    border-radius: 12px;
    background: var(--card-background-color);
    cursor: pointer;
    transition:
      border-color 220ms ease,
      box-shadow 220ms ease,
      transform 220ms ease;
  }
  /* Every card is neutral at rest; the one you point at (or tab to)
     takes its category's colour, so the grid never pulls the eye
     everywhere at once. */
  .recipe-tile:hover,
  .recipe-tile:focus-visible {
    transform: translateY(-2px);
    border-color: color-mix(in srgb, var(--tile-tint) 45%, transparent);
    box-shadow: 0 6px 20px color-mix(in srgb, var(--tile-tint) 16%, transparent);
  }
  .recipe-tile:focus-visible {
    outline: 2px solid var(--selora-accent);
    outline-offset: 2px;
  }
  .recipe-tile.is-staging {
    cursor: progress;
    opacity: 0.7;
  }
  .recipe-tile-media {
    height: 96px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    background: color-mix(
      in srgb,
      var(--primary-text-color) 3%,
      var(--card-background-color)
    );
    border-bottom: 1px solid var(--divider-color);
    color: var(--secondary-text-color);
    position: relative;
    isolation: isolate;
    overflow: hidden;
  }
  /* The colour grows out of the icon: a disc centred on it, wide enough
     to cover the strip's corners, scaled up from nothing. */
  .recipe-tile-media::before {
    content: "";
    position: absolute;
    left: 50%;
    top: 50%;
    z-index: -1;
    width: max(150%, 320px);
    aspect-ratio: 1;
    border-radius: 50%;
    background: radial-gradient(
      circle,
      color-mix(in srgb, var(--tile-tint) 34%, transparent) 0,
      color-mix(in srgb, var(--tile-tint) 14%, transparent) 30%,
      color-mix(in srgb, var(--tile-tint) 9%, transparent) 70%
    );
    opacity: 0;
    transform: translate(-50%, -50%) scale(0);
    transition:
      transform 520ms cubic-bezier(0.2, 0.7, 0.2, 1),
      opacity 180ms ease;
  }
  .recipe-tile:hover .recipe-tile-media::before,
  .recipe-tile:focus-visible .recipe-tile-media::before {
    opacity: 1;
    transform: translate(-50%, -50%) scale(1);
  }
  .recipe-tile-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 52px;
    height: 52px;
    border-radius: 14px;
    background: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
    border: 1px solid var(--divider-color);
    transition:
      background-color 260ms ease,
      border-color 260ms ease,
      color 260ms ease,
      transform 260ms cubic-bezier(0.34, 1.56, 0.64, 1);
  }
  .recipe-tile-icon ha-icon {
    --mdc-icon-size: 28px;
  }
  .recipe-tile:hover .recipe-tile-icon,
  .recipe-tile:focus-visible .recipe-tile-icon {
    background-color: color-mix(in srgb, var(--tile-tint) 22%, transparent);
    border-color: color-mix(in srgb, var(--tile-tint) 35%, transparent);
    color: var(--tile-ink);
    transform: scale(1.08);
  }
  .recipe-tile-media > img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: top;
    transition: transform 400ms ease;
  }
  .recipe-tile:hover .recipe-tile-media > img,
  .recipe-tile:focus-visible .recipe-tile-media > img {
    transform: scale(1.04);
  }
  .recipe-brand-logo {
    transition: transform 260ms cubic-bezier(0.34, 1.56, 0.64, 1);
  }
  .recipe-tile:hover .recipe-tile-logos .recipe-brand-logo,
  .recipe-tile:focus-visible .recipe-tile-logos .recipe-brand-logo {
    transform: scale(1.08);
  }
  @media (prefers-reduced-motion: reduce) {
    .recipe-tile,
    .recipe-tile-icon,
    .recipe-tile-media > img,
    .recipe-brand-logo {
      transition: none;
      transform: none !important;
    }
    .recipe-tile-media::before {
      transform: translate(-50%, -50%) scale(1);
      transition: opacity 180ms ease;
    }
  }
  /* Brand logos: app-icon tiles with a white ground, so a coloured mark
     reads on any tint and theme. */
  .recipe-tile-media.has-brands {
    flex-direction: column;
    gap: 6px;
  }
  .recipe-tile-logos,
  .recipe-tile-corner {
    display: flex;
    gap: 6px;
  }
  .recipe-brand-logo {
    width: 40px;
    height: 40px;
    box-sizing: border-box;
    padding: 3px;
    border-radius: 10px;
    background: #fff;
    object-fit: contain;
    box-shadow: 0 1px 3px rgb(0 0 0 / 18%);
  }
  .recipe-tile-brand-names {
    font-size: 12px;
    font-weight: 600;
    color: var(--primary-text-color);
  }
  .recipe-tile-corner {
    position: absolute;
    left: 8px;
    bottom: 8px;
  }
  .recipe-tile-corner .recipe-brand-logo {
    width: 28px;
    height: 28px;
    border-radius: 7px;
    padding: 2px;
  }
  .recipe-tile-body {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 12px 14px 10px;
  }
  .recipe-tile-pills {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    min-height: 20px;
  }
  .recipe-tile-kind,
  .recipe-tile-status {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    white-space: nowrap;
  }
  .recipe-tile-kind {
    padding-left: 0;
    color: var(--secondary-text-color);
    transition: color 260ms ease;
  }
  .recipe-tile:hover .recipe-tile-kind,
  .recipe-tile:focus-visible .recipe-tile-kind {
    color: var(--tile-ink);
  }
  .recipe-tile-status ha-icon {
    --mdc-icon-size: 12px;
  }
  /* Words, not badges: only an update, the one thing asking to be done,
     keeps a filled pill. */
  .recipe-tile-status {
    padding-right: 0;
    font-weight: 500;
    color: var(--secondary-text-color);
  }
  .recipe-tile-status.is-installed ha-icon {
    color: var(--success-color, #2e7d32);
  }
  .recipe-tile-status.is-update {
    padding-right: 8px;
    font-weight: 600;
    background: color-mix(in srgb, var(--selora-accent) 16%, transparent);
    color: var(--primary-text-color);
  }
  .recipe-tile-spinner {
    --mdc-icon-size: 18px;
    color: var(--selora-accent-text);
  }
  .recipe-tile-title {
    font-size: 15px;
    font-weight: 600;
    line-height: 1.3;
    color: var(--primary-text-color);
  }
  .recipe-tile-desc {
    font-size: 13px;
    line-height: 1.45;
    color: var(--secondary-text-color);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .recipe-tile-footer {
    margin-top: auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 10px 14px;
    border-top: 1px solid var(--divider-color);
  }
  .recipe-need {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    min-width: 0;
    padding: 3px 9px;
    border-radius: 999px;
    border: 1px solid var(--divider-color);
    font-size: 12px;
    color: var(--secondary-text-color);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .recipe-need ha-icon {
    --mdc-icon-size: 13px;
    flex-shrink: 0;
  }
  .recipe-need.is-met ha-icon {
    color: var(--success-color, #2e7d32);
  }
  .recipe-tile-action {
    flex-shrink: 0;
  }

  /* A gold disc with a tick that draws itself in: an update landed. */
  .update-done-mark {
    flex-shrink: 0;
    width: 28px;
    height: 28px;
    border-radius: 50%;
    background: var(--selora-accent);
    display: grid;
    place-items: center;
    animation: update-mark-pop 520ms cubic-bezier(0.34, 1.56, 0.64, 1);
  }
  .update-done-mark svg {
    width: 16px;
    height: 16px;
  }
  .update-done-mark path {
    fill: none;
    stroke: #000;
    stroke-width: 2.6;
    stroke-linecap: round;
    stroke-linejoin: round;
    stroke-dasharray: 20;
    stroke-dashoffset: 20;
    animation: update-tick-draw 360ms 260ms ease-out forwards;
  }
  /* On a row or tile: a smaller mark beside "Updated to v…". */
  .update-done {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    font-weight: 600;
    color: var(--primary-text-color);
  }
  .update-done .update-done-mark {
    width: 20px;
    height: 20px;
  }
  .update-done .update-done-mark svg {
    width: 12px;
    height: 12px;
  }
  @keyframes update-mark-pop {
    from {
      transform: scale(0);
    }
  }
  @keyframes update-tick-draw {
    to {
      stroke-dashoffset: 0;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .update-done-mark {
      animation: none;
    }
    .update-done-mark path {
      animation: none;
      stroke-dashoffset: 0;
    }
  }

  /* Loading placeholders: grey bars where the words will be, with a
     slow sheen passing over them. */
  .recipe-tile.is-skeleton,
  .dash-card.is-skeleton,
  .dash-mine.is-skeleton {
    pointer-events: none;
    cursor: default;
  }
  .skel,
  .skel-block {
    display: block;
    border-radius: 6px;
    background:
      linear-gradient(
          90deg,
          transparent 0,
          color-mix(in srgb, var(--primary-text-color) 7%, transparent) 50%,
          transparent 100%
        )
        0 0 / 200% 100% no-repeat,
      color-mix(in srgb, var(--primary-text-color) 7%, transparent);
    animation: skel-sheen 1.4s ease-in-out infinite;
  }
  .skel-block {
    border-radius: 0;
  }
  .skel {
    height: 12px;
    width: 100%;
  }
  /* The icon box keeps its real size and shape. */
  .recipe-tile-icon.skel {
    width: 52px;
    height: 52px;
    border: none;
    border-radius: 14px;
  }
  .skel-pill {
    width: 64px;
    height: 10px;
  }
  .skel-title {
    width: 70%;
    height: 16px;
  }
  .skel-short {
    width: 45%;
  }
  .skel-chip {
    width: 96px;
    height: 22px;
    border-radius: 999px;
  }
  .skel-btn {
    width: 76px;
    height: 34px;
    border-radius: 999px;
  }
  @keyframes skel-sheen {
    from {
      background-position:
        150% 0,
        0 0;
    }
    to {
      background-position:
        -50% 0,
        0 0;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .skel,
    .skel-block {
      animation: none;
    }
  }

  /* A phone: the header's actions become round icon buttons beside the
     title (their names stay as tooltips and labels), and the chips run
     in one row that scrolls sideways instead of filling the screen. */
  @media (max-width: 600px) {
    .recipes-header-actions {
      flex-wrap: nowrap;
    }
    .recipes-header-actions .filter-row-action {
      width: 36px;
      padding: 0;
    }
    .recipes-action-label {
      display: none;
    }
    .recipe-chips {
      flex-wrap: nowrap;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .recipe-chips::-webkit-scrollbar {
      display: none;
    }
    .recipe-chip {
      flex-shrink: 0;
      white-space: nowrap;
    }
    .recipe-chips-divider {
      flex-shrink: 0;
    }
    /* A row per recipe: the picture, logo or icon as a thumbnail on the
       left, the words and the action beside it, so a screen holds five
       or six recipes instead of two. */
    .recipe-grid {
      gap: 10px;
    }
    .recipe-tile {
      display: grid;
      grid-template-columns: 76px minmax(0, 1fr);
      grid-template-areas:
        "media body"
        "media footer";
    }
    .recipe-tile-media {
      grid-area: media;
      height: auto;
      min-height: 100%;
      border-bottom: none;
      border-right: 1px solid var(--divider-color);
    }
    .recipe-tile-media.has-brands {
      gap: 0;
    }
    .recipe-tile-brand-names,
    .recipe-tile-logos .recipe-brand-logo ~ .recipe-brand-logo {
      display: none;
    }
    .recipe-tile-icon {
      width: 40px;
      height: 40px;
      border-radius: 11px;
    }
    .recipe-tile-icon ha-icon {
      --mdc-icon-size: 22px;
    }
    .recipe-tile-media > img {
      object-position: left top;
    }
    .recipe-tile-corner {
      left: 6px;
      bottom: 6px;
    }
    .recipe-tile-corner .recipe-brand-logo ~ .recipe-brand-logo {
      display: none;
    }
    .recipe-tile-corner .recipe-brand-logo {
      width: 22px;
      height: 22px;
      border-radius: 6px;
    }
    .recipe-tile-body {
      grid-area: body;
      gap: 3px;
      padding: 10px 12px 4px;
    }
    .recipe-tile-pills {
      min-height: 0;
    }
    .recipe-tile-kind,
    .recipe-tile-status {
      padding: 1px 7px;
      font-size: 10px;
    }
    .recipe-tile-title {
      font-size: 14px;
    }
    .recipe-tile-desc {
      font-size: 12px;
      -webkit-line-clamp: 1;
    }
    .recipe-tile-footer {
      grid-area: footer;
      padding: 4px 12px 10px;
      border-top: none;
    }
    .recipe-need {
      padding: 2px 8px;
      font-size: 11px;
    }
    /* Placeholders sized like the compact card: one line of text, a
       small button. */
    .recipe-tile-icon.skel {
      width: 40px;
      height: 40px;
      border-radius: 11px;
    }
    .recipe-tile.is-skeleton .skel-short {
      display: none;
    }
    .recipe-tile.is-skeleton .skel-pill {
      height: 9px;
    }
    .recipe-tile.is-skeleton .skel-title {
      height: 14px;
      margin: 2px 0;
    }
    .recipe-tile.is-skeleton .skel-chip {
      height: 20px;
      width: 84px;
    }
    .recipe-tile.is-skeleton .skel-btn {
      height: 28px;
      width: 68px;
    }
    .btn.recipe-tile-action {
      padding: 4px 12px;
      min-height: 0;
      font-size: 12px;
    }
  }
`;
