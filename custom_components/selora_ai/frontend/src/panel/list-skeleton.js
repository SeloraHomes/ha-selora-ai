// Grey rows the shape of an automation or scene row, shown until a
// list's first load answers, so a slow connection never reads as
// "nothing here yet".

import { html } from "lit";

export function renderListSkeleton(host, count = 5) {
  return html`<div
    class="automations-list list-skeleton"
    role="status"
    aria-label=${host._t("scenes_loading_label", "Loading…")}
  >
    ${Array.from(
      { length: count },
      () =>
        html`<div class="auto-row is-skeleton">
          <div class="auto-row-main">
            <div class="auto-row-lead">
              <span class="skel skel-icon"></span>
              <div class="auto-row-name">
                <span class="skel skel-title"></span>
                <span class="skel skel-short"></span>
              </div>
            </div>
            <span class="skel skel-toggle"></span>
          </div>
        </div>`,
    )}
  </div>`;
}
