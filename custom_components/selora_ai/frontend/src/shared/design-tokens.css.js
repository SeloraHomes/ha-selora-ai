// ---------------------------------------------------------------------------
// Shared CSS design tokens
// ---------------------------------------------------------------------------
import { css } from "lit";

export const seloraTokens = css`
  :host {
    color-scheme: light dark;
    --selora-accent: #fbbf24;
    --selora-accent-text: #fbbf24;
    --selora-accent-dark-text: #f59e0b;
    --selora-accent-dark: #f59e0b;
    --selora-accent-light: #fde68a;
    --selora-zinc-900: var(--primary-background-color, #18181b);
    --selora-zinc-800: var(--card-background-color, #27272a);
    --selora-zinc-700: var(--divider-color, #3f3f46);
    --selora-zinc-600: var(--secondary-text-color, #52525b);
    --selora-zinc-200: var(--primary-text-color, #e4e4e7);
    --selora-zinc-400: var(--secondary-text-color, #a1a1aa);
    --selora-glow: 0 0 20px rgba(251, 191, 36, 0.3);
    --selora-glow-lg: 0 0 40px rgba(251, 191, 36, 0.4);
    /* Section card = HA card bg, Inner card = HA page bg */
    --selora-section-bg: var(--card-background-color, #27272a);
    --selora-section-border: var(--divider-color, #3f3f46);
    --selora-inner-card-bg: var(--primary-background-color, #18181b);
    --selora-inner-card-border: var(--divider-color, #3f3f46);
    --selora-btn-outline-border: var(--divider-color, #3f3f46);
    --selora-btn-outline-text: var(--primary-text-color, #e4e4e7);
    font-family:
      Inter,
      system-ui,
      -apple-system,
      BlinkMacSystemFont,
      "Segoe UI",
      Roboto,
      sans-serif;
  }
  /* Frosted glass: a translucent fill, a backdrop blur, and light caught on
     the edges — two thin inset highlights on opposite corners and a faint
     inner glow — over a soft depth shadow. Dark mode's pane is warm light on
     a dark page; light mode's is white frost on a cream one, its edges
     catching white and its shadows warm and short. */
  /* Gold as TEXT on a light page: the accent itself is 1.7:1 on white, and
     less on a gold tint. A deep honey gold and orange stand in, about 3.3:1:
     enough for the icons, labels and bold text gold is used for. A gold
     dark enough for small body text (4.5:1) reads as brown, so body text
     should not be gold. Fills and borders keep the accent. */
  :host(:not([dark])) {
    --selora-accent-text: #c47f00;
    --selora-accent-dark-text: #e06a00;
  }
  :host(:not([dark])) {
    --selora-glass-fill: linear-gradient(
      180deg,
      rgba(255, 255, 255, 0.72) 0%,
      rgba(255, 255, 255, 0.5) 100%
    );
    --selora-glass-border: rgba(90, 64, 20, 0.12);
    --selora-glass-border-lit: rgba(90, 64, 20, 0.22);
    --selora-glass-gold-fill: linear-gradient(
      180deg,
      rgba(251, 191, 36, 0.26) 0%,
      rgba(251, 191, 36, 0.12) 100%
    );
    --selora-glass-popover-fill: rgba(255, 255, 255, 0.88);
    --selora-glass-tint: rgba(255, 255, 255, 0.55);
    --selora-glass-blur: blur(14px) saturate(1.4);
    --selora-glass-depth:
      0 10px 30px rgba(90, 60, 10, 0.1), 0 2px 6px rgba(90, 60, 10, 0.06);
    --selora-glass-depth-sm:
      0 4px 14px rgba(90, 60, 10, 0.07), 0 1px 3px rgba(90, 60, 10, 0.05);
    --selora-glass-edges:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 0.95) inset,
      -2px -2px 0.5px -2px rgba(255, 255, 255, 0.7) inset,
      0 0 8px 1px rgba(255, 255, 255, 0.5) inset;
    --selora-glass-edges-gold:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 0.9) inset,
      -2px -2px 0.5px -2px rgba(245, 158, 11, 0.3) inset,
      0 0 12px 1px rgba(251, 191, 36, 0.12) inset;
    --selora-glass-sheen: linear-gradient(
      105deg,
      transparent 35%,
      rgba(255, 255, 255, 0.75) 47%,
      rgba(255, 255, 255, 0.25) 53%,
      transparent 65%
    );
    --selora-glass-sheen-gold: linear-gradient(
      105deg,
      transparent 35%,
      rgba(255, 255, 255, 0.6) 47%,
      rgba(255, 255, 255, 0.2) 53%,
      transparent 65%
    );
    --selora-glass-sheen-layer: var(--selora-glass-sheen) 100% 0 / 250% 100%
      no-repeat;
    --selora-glass-sheen-gold-layer: var(--selora-glass-sheen-gold) 100% 0 /
      250% 100% no-repeat;
    --selora-glass-sweep: background-position 0.9s
      cubic-bezier(0.22, 1, 0.36, 1);
    --selora-glass-edges-lit:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 1) inset,
      -2px -2px 0.5px -2px rgba(255, 255, 255, 0.85) inset,
      0 0 14px 1px rgba(255, 255, 255, 0.7) inset;
    --selora-glass-edges-gold-lit:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 1) inset,
      -2px -2px 0.5px -2px rgba(245, 158, 11, 0.45) inset,
      0 0 16px 1px rgba(251, 191, 36, 0.2) inset;
  }
  :host([dark]) {
    --selora-glass-fill: linear-gradient(
      180deg,
      rgba(255, 244, 222, 0.07) 0%,
      rgba(255, 244, 222, 0.025) 100%
    );
    --selora-glass-border: rgba(255, 236, 200, 0.14);
    --selora-glass-border-lit: rgba(255, 236, 200, 0.28);
    --selora-glass-gold-fill: linear-gradient(
      180deg,
      rgba(251, 191, 36, 0.15) 0%,
      rgba(251, 191, 36, 0.05) 100%
    );
    --selora-glass-popover-fill: rgba(18, 14, 8, 0.72);
    --selora-glass-tint: rgba(255, 244, 222, 0.05);
    --selora-glass-blur: blur(14px) saturate(1.3);
    --selora-glass-depth:
      0 14px 38px rgba(0, 0, 0, 0.34), 0 2px 10px rgba(0, 0, 0, 0.24);
    /* For surfaces that stack (list rows, grids): the full depth would
       pool into a dark band between neighbours. */
    --selora-glass-depth-sm:
      0 6px 18px rgba(0, 0, 0, 0.26), 0 1px 4px rgba(0, 0, 0, 0.2);
    --selora-glass-edges:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 0.3) inset,
      -2px -2px 0.5px -2px rgba(255, 255, 255, 0.2) inset,
      0 0 8px 1px rgba(255, 255, 255, 0.05) inset;
    --selora-glass-edges-gold:
      3px 3px 0.5px -3.5px rgba(253, 230, 138, 0.55) inset,
      -2px -2px 0.5px -2px rgba(253, 230, 138, 0.3) inset,
      0 0 12px 1px rgba(251, 191, 36, 0.1) inset;

    /* Hover: light passes over the glass. The sheen is a band on a layer
       2.5× the surface's width, parked off its left edge; hovering moves the
       layer (background-position: 0 0) so the band sweeps across and off the
       right edge, while the edges catch more light. The sweep is on the hover
       rule only, so leaving snaps it back unseen instead of sweeping in
       reverse. Use as: background: var(--selora-glass-sheen-layer), <fill>. */
    --selora-glass-sheen: linear-gradient(
      105deg,
      transparent 35%,
      rgba(255, 248, 230, 0.14) 47%,
      rgba(255, 248, 230, 0.05) 53%,
      transparent 65%
    );
    --selora-glass-sheen-gold: linear-gradient(
      105deg,
      transparent 35%,
      rgba(253, 230, 138, 0.3) 47%,
      rgba(253, 230, 138, 0.1) 53%,
      transparent 65%
    );
    --selora-glass-sheen-layer: var(--selora-glass-sheen) 100% 0 / 250% 100%
      no-repeat;
    --selora-glass-sheen-gold-layer: var(--selora-glass-sheen-gold) 100% 0 /
      250% 100% no-repeat;
    --selora-glass-sweep: background-position 0.9s
      cubic-bezier(0.22, 1, 0.36, 1);
    --selora-glass-edges-lit:
      3px 3px 0.5px -3.5px rgba(255, 255, 255, 0.55) inset,
      -2px -2px 0.5px -2px rgba(255, 255, 255, 0.34) inset,
      0 0 14px 1px rgba(255, 255, 255, 0.08) inset;
    --selora-glass-edges-gold-lit:
      3px 3px 0.5px -3.5px rgba(253, 230, 138, 0.8) inset,
      -2px -2px 0.5px -2px rgba(253, 230, 138, 0.5) inset,
      0 0 16px 1px rgba(251, 191, 36, 0.16) inset;
  }
  @media (prefers-reduced-motion: reduce) {
    :host([dark]),
    :host(:not([dark])) {
      --selora-glass-sweep: background-position 0s;
    }
  }
  * {
    font-family: inherit;
  }
`;
