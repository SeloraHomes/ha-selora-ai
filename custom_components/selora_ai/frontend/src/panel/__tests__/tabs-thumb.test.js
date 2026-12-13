import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { releaseTabsThumb, syncTabsThumb } from "../tabs-thumb.js";

function makeTrack(activeIndex) {
  const classes = new Set();
  const props = {};
  const tabs = [0, 1, 2].map((i) => ({
    offsetLeft: 4 + i * 100,
    offsetWidth: 90 + i,
  }));
  return {
    active: activeIndex,
    tabs,
    props,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      contains: (c) => classes.has(c),
    },
    style: { setProperty: (k, v) => (props[k] = v) },
    querySelector(sel) {
      return sel === ".tab.active" ? (this.tabs[this.active] ?? null) : null;
    },
  };
}

const makeHost = (track) => ({
  shadowRoot: { querySelector: () => track },
});

describe("syncTabsThumb", () => {
  beforeEach(() => {
    vi.stubGlobal("requestAnimationFrame", (cb) => cb());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("places the thumb on the active tab", () => {
    const track = makeTrack(1);
    const host = makeHost(track);
    syncTabsThumb(host, new Map());
    expect(track.props["--thumb-x"]).toBe("104px");
    expect(track.props["--thumb-w"]).toBe("91px");
    expect(track.classList.contains("has-thumb")).toBe(true);
    expect(track.classList.contains("thumb-settling")).toBe(false);
    releaseTabsThumb(host);
  });

  it("follows a tab change", () => {
    const track = makeTrack(0);
    const host = makeHost(track);
    syncTabsThumb(host, new Map());
    track.active = 2;
    syncTabsThumb(host, new Map([["_activeTab", "automations"]]));
    expect(track.props["--thumb-x"]).toBe("204px");
  });

  it("does not measure on an update that leaves the tab alone", () => {
    const track = makeTrack(0);
    const host = makeHost(track);
    syncTabsThumb(host, new Map());
    track.active = 2;
    syncTabsThumb(host, new Map([["_messages", []]]));
    expect(track.props["--thumb-x"]).toBe("4px");
  });

  it("hides the thumb on a page with no tab", () => {
    const track = makeTrack(0);
    const host = makeHost(track);
    syncTabsThumb(host, new Map());
    track.active = null;
    syncTabsThumb(host, new Map([["_activeTab", "settings"]]));
    expect(track.classList.contains("has-thumb")).toBe(false);
  });

  it("hides the thumb while the track is hidden", () => {
    const track = makeTrack(0);
    track.tabs[0].offsetWidth = 0;
    syncTabsThumb(makeHost(track), new Map());
    expect(track.classList.contains("has-thumb")).toBe(false);
  });
});
