import { css } from "lit";

// The Dashboards page (`panel/render-dashboards.js`). A dashboard is
// chosen by how it looks, so the gallery's picture takes the card's
// whole width at a screen's proportions; "Your dashboards" are rows
// whose one job is to open the dashboard.
export const dashboardsStyles = css`
  .dash-section {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .dash-all-installed {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    font-size: 13px;
    color: var(--secondary-text-color);
  }
  .dash-all-installed ha-icon {
    --mdc-icon-size: 16px;
    color: var(--success-color, #2e7d32);
  }
  .dash-section-title {
    margin: 0;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--secondary-text-color);
  }

  /* Your dashboards */
  .dash-mine-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .dash-mine {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 10px 14px 10px 10px;
    border: 1px solid var(--divider-color);
    border-radius: 14px;
    background: var(--card-background-color);
  }
  .dash-mine-thumb {
    flex-shrink: 0;
    width: 128px;
    aspect-ratio: 16 / 10;
    padding: 0;
    border: none;
    border-radius: 9px;
    overflow: hidden;
    background: none;
    cursor: pointer;
    transition: transform 0.15s ease;
  }
  .dash-mine-thumb:hover {
    transform: scale(1.03);
  }
  .dash-mine-img,
  .dash-card-img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: top;
  }
  .dash-mine-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }
  .dash-mine-title {
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-size: 15px;
    font-weight: 600;
    color: var(--primary-text-color);
  }
  .dash-mine-title-row {
    display: flex;
    align-items: baseline;
    gap: 8px;
    min-width: 0;
    max-width: 100%;
  }
  .dash-mine-version {
    flex-shrink: 0;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
    color: var(--secondary-text-color);
  }
  /* The update is offered under the name, so Manage and Open stay put. */
  .dash-update-pill {
    gap: 5px;
    padding: 4px 10px 4px 6px;
    border: 1px solid color-mix(in srgb, var(--selora-accent) 45%, transparent);
    font: inherit;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s ease;
  }
  .dash-update-pill:hover:not(:disabled) {
    background: color-mix(in srgb, var(--selora-accent) 30%, transparent);
  }
  .dash-update-pill:disabled {
    cursor: default;
    opacity: 0.7;
  }
  .dash-update-pill ha-icon {
    --mdc-icon-size: 16px;
    color: var(--selora-accent-text);
  }
  .dash-mine-tagline {
    font-size: 13px;
    color: var(--secondary-text-color);
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    max-width: 100%;
  }
  .dash-mine-actions {
    display: flex;
    gap: 8px;
    flex-shrink: 0;
  }
  .dash-mine-actions .btn,
  .dash-card-action.btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 7px 14px;
    font-size: 13px;
  }
  .dash-mine-actions ha-icon {
    --mdc-icon-size: 16px;
  }
  /* The placeholder row's lines sit at the real words' widths, and its
     buttons at the real ones' height. */
  .dash-mine.is-skeleton .dash-mine-body {
    align-items: stretch;
    gap: 8px;
  }
  .dash-mine.is-skeleton .skel-title {
    width: 40%;
  }
  .dash-mine.is-skeleton .skel-short {
    width: 65%;
  }
  .dash-mine.is-skeleton .dash-mine-thumb {
    border-radius: 9px;
    cursor: default;
  }
  .dash-mine.is-skeleton .skel-btn {
    height: 32px;
  }

  /* No picture: the dashboard's icon on the Selora gold. */
  .is-blank {
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--selora-accent-text);
    background:
      radial-gradient(
        circle at 50% 120%,
        color-mix(in srgb, var(--selora-accent) 35%, transparent),
        transparent 70%
      ),
      color-mix(in srgb, var(--selora-accent) 10%, var(--card-background-color));
  }
  .is-blank ha-icon {
    --mdc-icon-size: 32px;
  }

  /* The gallery */
  .dash-gallery {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr));
    gap: 18px;
  }
  .dash-card {
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border: 1px solid var(--divider-color);
    border-radius: 14px;
    background: var(--card-background-color);
    cursor: pointer;
    transition:
      transform 0.15s ease,
      border-color 0.15s ease,
      box-shadow 0.15s ease;
  }
  .dash-card:hover,
  .dash-card:focus-visible {
    transform: translateY(-2px);
    border-color: color-mix(in srgb, var(--selora-accent) 45%, transparent);
    box-shadow: 0 10px 28px rgb(0 0 0 / 28%);
  }
  .dash-card:focus-visible {
    outline: 2px solid var(--selora-accent);
    outline-offset: 2px;
  }
  .dash-card.is-staging {
    cursor: progress;
    opacity: 0.7;
  }
  .dash-card-media {
    position: relative;
    aspect-ratio: 16 / 10;
    border-bottom: 1px solid var(--divider-color);
    overflow: hidden;
  }
  .dash-card-media .dash-card-img {
    transition: transform 0.4s ease;
  }
  .dash-card:hover .dash-card-media .dash-card-img,
  .dash-card:focus-visible .dash-card-media .dash-card-img {
    transform: scale(1.03);
  }
  .dash-card-spinner {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    --mdc-icon-size: 32px;
    color: var(--selora-accent-text);
  }
  .dash-card-body {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 6px;
    padding: 14px 16px;
  }
  .dash-card-title {
    font-size: 17px;
    font-weight: 700;
    color: var(--primary-text-color);
  }
  .dash-card-tagline {
    font-size: 13px;
    line-height: 1.45;
    color: var(--secondary-text-color);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .dash-card-footer {
    margin-top: auto;
    padding-top: 8px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .dash-card-fit {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .dash-card-fit.is-ok > ha-icon {
    color: var(--success-color, #2e7d32);
  }
  .dash-card-fit.is-missing {
    color: var(--warning-color, #b45309);
  }
  .dash-card-fit ha-icon {
    --mdc-icon-size: 15px;
    flex-shrink: 0;
  }
  .dash-card-fit-text {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .dash-card-logos {
    display: inline-flex;
    gap: 4px;
    flex-shrink: 0;
  }
  .dash-card-logos .recipe-brand-logo {
    width: 22px;
    height: 22px;
    padding: 2px;
    border-radius: 6px;
  }
  .dash-card-action {
    flex-shrink: 0;
  }

  @media (max-width: 600px) {
    /* The picture leads the row; the words and two small buttons sit
       beside it, so the buttons never outweigh the dashboard. */
    .dash-mine {
      display: grid;
      grid-template-columns: 104px minmax(0, 1fr);
      grid-template-areas:
        "thumb body"
        "thumb actions";
      align-items: center;
      gap: 6px 12px;
      padding: 10px;
    }
    .dash-mine-thumb {
      grid-area: thumb;
      width: 104px;
      align-self: center;
    }
    .dash-mine-body {
      grid-area: body;
      align-self: end;
      gap: 2px;
    }
    .dash-mine-title {
      font-size: 14px;
    }
    .dash-mine-tagline {
      font-size: 12px;
    }
    .dash-mine-actions {
      grid-area: actions;
      align-self: start;
      gap: 6px;
    }
    .dash-mine-actions .btn {
      padding: 4px 12px;
      min-height: 0;
      font-size: 12px;
    }
    .dash-mine-actions ha-icon {
      --mdc-icon-size: 14px;
    }
    .dash-mine.is-skeleton .dash-mine-body {
      gap: 6px;
    }
    .dash-mine.is-skeleton .skel-btn {
      width: 60px;
      height: 24px;
    }
    .dash-gallery {
      gap: 14px;
    }
  }
`;
