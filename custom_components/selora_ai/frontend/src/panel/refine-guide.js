// Guidance while the user refines a loaded automation or scene: which
// refinement is active, suggested edits derived from an automation, and
// prefilling the composer from a suggestion or a clicked flowchart step.
import { html } from "lit";
import { interpolate } from "../shared/i18n.js";
import { asArray, normalizeCondition } from "../shared/flow-description.js";
import { fmtDuration, fmtTime } from "../shared/formatting.js";

// How each kind of subject records a refinement on chat messages. Same
// statuses as `KINDS` in the backend's refinement.py, which decides whether the
// next turn is sent as an edit.
const KINDS = [
  {
    // A chat proposal ends an automation's refinement: that card now carries
    // the target.
    name: "automation",
    status: "automation_status",
    payload: "automation",
    label: "alias",
    yaml: "automation_yaml",
    active: new Set(["refining"]),
    ending: new Set(["pending", "saved", "declined"]),
  },
  {
    // A scene stays refined while a proposal is on screen, until one is
    // accepted or declined.
    name: "scene",
    status: "scene_status",
    payload: "scene",
    label: "name",
    yaml: "scene_yaml",
    active: new Set(["pending", "refining"]),
    ending: new Set(["saved", "declined"]),
  },
];

// The statuses that end an automation's refinement, for the edit target the
// automation tab looks up.
export const REFINEMENT_TERMINATORS = KINDS[0].ending;

const MAX_SUGGESTIONS = 4;

function _latest(kind, list) {
  let index = null;
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i] || {};
    const status = m[kind.status];
    if (kind.ending.has(status)) break;
    if (!kind.active.has(status) || !m[kind.yaml]) continue;
    if (index === null) index = i;
    if (status === "refining") return { index, source: i, kind: kind.name };
  }
  return index === null ? null : { index, source: null, kind: kind.name };
}

// The refinement still in effect, or null: `index` is the newest message of
// it, `source` the loaded original it started from (null when it started
// from a chat proposal), `kind` "automation" or "scene". When both kinds are
// active the newer wins, as in the backend: the user moved on to it.
export function activeRefinement(messages) {
  const list = messages || [];
  let best = null;
  for (const kind of KINDS) {
    const hit = _latest(kind, list);
    if (hit && (!best || hit.index > best.index)) best = hit;
  }
  return best;
}

// Every leaf trigger / condition / action that runs, through and/or/not
// groups and if / choose / parallel / sequence / repeat blocks. A step with
// `enabled: false` is skipped with everything under it: HA never runs it, so
// it must neither be offered as an edit nor hide an addition it would cover.
const _disabled = (node) => node?.enabled === false;

function _leaves(automation) {
  const out = [];
  const visitCondition = (raw) => {
    const c = normalizeCondition(raw);
    if (!c || typeof c !== "object" || _disabled(c)) return;
    if (["and", "or", "not"].includes(c.condition)) {
      asArray(c.conditions).forEach(visitCondition);
      return;
    }
    out.push({ kind: "condition", item: c });
  };
  const visitAction = (a) => {
    if (!a || typeof a !== "object" || _disabled(a)) return;
    if (a.if != null || a.choose != null || a.parallel != null) {
      asArray(a.if).forEach(visitCondition);
      asArray(a.then).forEach(visitAction);
      asArray(a.else).forEach(visitAction);
      for (const option of asArray(a.choose)) {
        asArray(option?.conditions).forEach(visitCondition);
        asArray(option?.sequence).forEach(visitAction);
      }
      asArray(a.default).forEach(visitAction);
      asArray(a.parallel).forEach(visitAction);
      return;
    }
    if (a.sequence != null) return asArray(a.sequence).forEach(visitAction);
    if (a.repeat != null) {
      return asArray(a.repeat?.sequence).forEach(visitAction);
    }
    out.push({ kind: "action", item: a });
  };
  asArray(automation?.triggers ?? automation?.trigger).forEach((t) => {
    if (t && typeof t === "object" && !_disabled(t)) {
      out.push({ kind: "trigger", item: t });
    }
  });
  asArray(automation?.conditions ?? automation?.condition).forEach(
    visitCondition,
  );
  asArray(automation?.actions ?? automation?.action).forEach(visitAction);
  return out;
}

const _triggerType = (t) => t.trigger ?? t.platform;
const _service = (a) => String(a.action ?? a.service ?? "");
const _isNumber = (v) => typeof v === "number" || /^-?\d+(\.\d+)?$/.test(v);

// Suggested edits for this automation, most specific first: the values it
// already uses (a threshold, a delay, a time, a brightness), then common
// additions it lacks. Deterministic, so they appear instantly and never
// propose something the automation does not have.
export function refineSuggestions(host, automation) {
  const leaves = _leaves(automation);
  const t = (key, fallback, values) =>
    interpolate(host._t(key, fallback), values || {});
  const out = [];
  const add = (icon, label, prefill) => out.push({ icon, label, prefill });

  const threshold = leaves.find(
    ({ item }) =>
      (_triggerType(item) === "numeric_state" ||
        item.condition === "numeric_state") &&
      (_isNumber(item.below) || _isNumber(item.above)),
  );
  if (threshold) {
    const value = String(threshold.item.below ?? threshold.item.above);
    add(
      "mdi:tune-vertical",
      t("refine_suggest_threshold", "Change the threshold ({value})", {
        value,
      }),
      t("refine_prefill_threshold", "Change the threshold from {value} to", {
        value,
      }),
    );
  }

  const delayed = leaves.find(
    ({ kind, item }) =>
      (kind !== "action" && item.for != null) ||
      (kind === "action" && item.delay != null),
  );
  const delay = delayed && fmtDuration(delayed.item.for ?? delayed.item.delay);
  // A templated delay has no value worth quoting back.
  if (delay && !delay.includes("{")) {
    add(
      "mdi:timer-outline",
      t("refine_suggest_delay", "Change the delay ({value})", {
        value: delay,
      }),
      t("refine_prefill_delay", "Change the delay from {value} to", {
        value: delay,
      }),
    );
  }

  const timed = leaves.find(
    ({ kind, item }) =>
      kind === "trigger" &&
      _triggerType(item) === "time" &&
      typeof item.at === "string" &&
      // Not an input_datetime / sensor reference or a template.
      !/[.{]/.test(item.at),
  );
  if (timed) {
    const value = fmtTime(host.hass, timed.item.at);
    add(
      "mdi:clock-outline",
      t("refine_suggest_time", "Change the time ({value})", { value }),
      t("refine_prefill_time", "Change the time from {value} to", { value }),
    );
  }

  const dimmed = leaves.find(
    ({ kind, item }) =>
      kind === "action" &&
      _isNumber((item.data ?? item.service_data)?.brightness_pct),
  );
  if (dimmed) {
    const value = String(
      (dimmed.item.data ?? dimmed.item.service_data).brightness_pct,
    );
    add(
      "mdi:brightness-6",
      t("refine_suggest_brightness", "Change the brightness ({value}%)", {
        value,
      }),
      t("refine_prefill_brightness", "Change the brightness from {value}% to", {
        value,
      }),
    );
  }

  const hasTimeWindow = leaves.some(
    ({ kind, item }) =>
      (kind === "condition" && item.condition === "time") ||
      (kind === "trigger" && _triggerType(item) === "time"),
  );
  if (!hasTimeWindow) {
    add(
      "mdi:calendar-clock",
      t("refine_suggest_hours", "Only between certain hours"),
      t("refine_prefill_hours", "Only run it between"),
    );
  }

  const notifies = leaves.some(
    ({ kind, item }) =>
      kind === "action" &&
      (_service(item).startsWith("notify.") ||
        _service(item) === "persistent_notification.create"),
  );
  if (!notifies) {
    add(
      "mdi:bell-outline",
      t("refine_suggest_notify", "Also notify me"),
      t("refine_prefill_notify", "Also send me a notification when it runs"),
    );
  }

  return out.slice(0, MAX_SUGGESTIONS);
}

// What clicking a flowchart step puts in the composer.
export function stepPrefill(host, description) {
  return interpolate(host._t("refine_prefill_step", 'Change "{step}" to'), {
    step: description,
  });
}

// Put *text* in the composer with the caret at the end, ready for the user to
// finish the sentence. Never sends: an edit almost always needs a value.
export async function prefillComposer(host, text) {
  host._input = `${text} `;
  host.requestUpdate?.();
  await host.updateComplete;
  const ta = host.shadowRoot?.querySelector(".composer-textarea");
  if (!ta) return;
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

// A card of its own above the loaded automation's bubble: what is being
// edited, how to go about it, and that nothing is written yet. Only for the
// message the active refinement points at.
export function renderRefineHeading(host, msgIndex) {
  const active = activeRefinement(host._messages);
  if (active?.source == null || active.source !== msgIndex) return "";
  const kind = KINDS.find((k) => k.name === active.kind);
  const name = host._messages[msgIndex]?.[kind.payload]?.[kind.label] || "";
  return html`
    <div class="refine-heading">
      <div class="refine-heading-icon">
        <ha-icon icon="mdi:pencil-outline"></ha-icon>
      </div>
      <div class="refine-heading-text">
        <div class="refine-heading-title">
          ${interpolate(host._t("refine_heading", "Editing {name}"), {
            name,
          })}
        </div>
        <div class="refine-heading-hint">
          ${
            active.kind === "scene"
              ? host._t(
                  "refine_heading_hint_scene",
                  "Describe what to change below. Nothing changes until you accept the new version.",
                )
              : host._t(
                  "refine_heading_hint",
                  "Describe what to change below, or click any step. Nothing changes until you accept the new version.",
                )
          }
        </div>
      </div>
    </div>
  `;
}

// The suggested edits, under the automation they edit: the heading above it
// stays the same on every edit. Ideas that fill the composer, so they read as
// text, not as buttons that act. Shown only while the refinement is waiting on
// its first description: like the composer glow, they give way as soon as the
// user types.
export function renderRefineSuggestions(host, msgIndex) {
  if (host._input || host._loading || host._streaming) return "";
  const active = activeRefinement(host._messages);
  if (active?.kind !== "automation" || active.index !== msgIndex) return "";
  const suggestions = refineSuggestions(
    host,
    host._messages[msgIndex]?.automation,
  );
  if (!suggestions.length) return "";
  return html`
    <div class="refine-suggestions">
      ${suggestions.map(
        (s) => html`
          <button
            type="button"
            class="refine-suggestion"
            @click=${() => prefillComposer(host, s.prefill)}
          >
            <ha-icon icon=${s.icon}></ha-icon>${s.label}
          </button>
        `,
      )}
    </div>
  `;
}
