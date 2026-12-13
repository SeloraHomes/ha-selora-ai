/**
 * The header's tabs are one track with a single highlight (the thumb) that
 * slides to the active tab. CSS cannot transition between two anchors, so the
 * thumb is placed from the active tab's measured box, kept in --thumb-x and
 * --thumb-w on the track.
 *
 * A tab's width follows its label (locale, font load), and the track is hidden
 * outright when the header is too narrow for it, so a ResizeObserver re-places
 * the thumb whenever the track's size changes, not only when the tab does.
 */

/**
 * Place the thumb under the active tab, and watch the track for resizes.
 * Measuring forces a layout, and the panel updates on every streamed token,
 * so it only runs when the active tab or the track itself changed.
 */
export function syncTabsThumb(host, changedProps) {
  const track = host.shadowRoot?.querySelector(".tabs-center");
  if (!track) return;
  const newTrack = host._tabsThumbTrack !== track;
  if (!newTrack && !changedProps?.has("_activeTab")) return;
  if (newTrack) {
    releaseTabsThumb(host);
    host._tabsThumbTrack = track;
    if (typeof ResizeObserver !== "undefined") {
      host._tabsThumbObserver = new ResizeObserver(() => placeThumb(track));
      host._tabsThumbObserver.observe(track);
    }
  }
  placeThumb(track);
}

/** Stop watching the track (on disconnect). */
export function releaseTabsThumb(host) {
  host._tabsThumbObserver?.disconnect();
  host._tabsThumbObserver = null;
  host._tabsThumbTrack = null;
}

function placeThumb(track) {
  const active = track.querySelector(".tab.active");
  // Hidden track (narrow header) or a page with no tab (Settings): no thumb.
  if (!active || !active.offsetWidth) {
    track.classList.remove("has-thumb");
    return;
  }
  track.style.setProperty("--thumb-x", `${active.offsetLeft}px`);
  track.style.setProperty("--thumb-w", `${active.offsetWidth}px`);
  if (track.classList.contains("has-thumb")) return;
  // First placement after the thumb was hidden: appear in place, then let
  // later moves slide.
  track.classList.add("has-thumb", "thumb-settling");
  requestAnimationFrame(() =>
    requestAnimationFrame(() => track.classList.remove("thumb-settling")),
  );
}
