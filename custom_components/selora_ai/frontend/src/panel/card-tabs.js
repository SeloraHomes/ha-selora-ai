import { html } from "lit";

// The tab bar under an expanded automation or scene card (Flow / YAML /
// History, Devices / YAML / History): one bar, so the two cards read the same.
//
// `tabs` are `{ id, label, icon?, count?, show? }`; a tab with `show: false`
// is left out, and the separators follow what is shown. `active` is the open
// tab's id. `onSelect(id)` receives the tab pressed, or null when it is the
// open one — the card closes, as pressing its header would.
//
// The count comes off the list payload, so it is there before the tab is
// opened (a drawer loads lazily, and a counter that only appears once you
// look is no counter at all); one version is not worth a badge.
export function renderCardTabs({ tabs, active, onSelect }) {
  const shown = tabs.filter((tab) => tab.show !== false);
  return html`
    <div class="card-tabs" style="margin-top:0;">
      ${shown.map(
        (tab, i) => html`
          ${i ? html`<span class="card-tab-sep">|</span>` : ""}
          <button
            class="card-tab ${active === tab.id ? "active" : ""}"
            @click=${() => onSelect(active === tab.id ? null : tab.id)}
          >
            ${
              tab.icon
                ? html`<ha-icon
                    icon=${tab.icon}
                    style="--mdc-icon-size:16px;"
                  ></ha-icon>`
                : ""
            }
            ${tab.label}
            ${
              tab.count > 1
                ? html`<span class="card-tab-count">${tab.count}</span>`
                : ""
            }
          </button>
        `,
      )}
    </div>
  `;
}

/** The first tab a card opens on: the first one shown, or null. */
export function firstCardTab(tabs) {
  return tabs.find((tab) => tab.show !== false)?.id ?? null;
}
