import { describe, it, expect } from "vitest";
import { renderAutomationFlowchart } from "../render-automations.js";
import { describeFlowItem } from "../../shared/flow-description.js";

function flatten(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(flatten).join("");
  if (typeof node === "object" && node.strings && "values" in node) {
    let out = "";
    node.strings.forEach((s, i) => {
      out += s;
      if (i < node.values.length) out += flatten(node.values[i]);
    });
    return out;
  }
  return String(node);
}

const hass = {
  states: {
    "camera.front_door": { attributes: { friendly_name: "Front Door" } },
  },
};
const host = { hass, _t: (_key, fallback) => fallback };
const condition = (value_template) => ({
  condition: "template",
  value_template,
});
const describe_ = (item) => describeFlowItem(hass, item);

// A package notification the model wrote on a hub: Selora Vision's GenAI
// description of an object at the front door, matched against a word list.
const packageAlert = {
  triggers: [{ trigger: "mqtt", topic: "frigate/tracked_object_update" }],
  conditions: [
    condition(
      "{{ trigger.payload_json is defined\n   and trigger.payload_json.type == 'description'\n   and trigger.payload_json.camera == 'front_door'\n   and (trigger.payload_json.description | default('') | lower)\n       is search('\\\\b(package|packages|parcel|parcels|delivery|delivered|delivering|courier|envelope|mailer|carton|cardboard)\\\\b|\\\\bbox(es)?\\\\b(?! truck)') }}",
    ),
  ],
  actions: [{ delay: "00:02:00" }],
};

describe("Selora Vision descriptions in the flow chart", () => {
  const out = flatten(renderAutomationFlowchart(host, packageAlert));

  it("names the trigger after Selora Vision, not its MQTT topic", () => {
    expect(out).toContain(
      "When Selora Vision learns more about something it saw",
    );
    expect(out).not.toContain("device message");
  });

  it("draws each check as its own step", () => {
    expect(out).not.toContain("Template evaluates to true");
    // A text match alone would not prove the update is a description.
    expect(out).toContain("The update is a description");
    expect(out).toContain("Seen by Front Door");
    // The guard against a non-JSON payload says nothing.
    expect(out).not.toContain("defined");
  });

  it("lists the first words of a long pattern", () => {
    expect(out).toContain(
      "Its description mentions package, parcel, delivery, delivered, delivering or 6 more",
    );
  });
});

describe("Selora Vision condition shapes", () => {
  it("lists every word of a short pattern", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description | lower | regex_search('parcels?|box(es)?') }}",
        ),
      ),
    ).toBe("Its description mentions parcel or box");
  });

  it("reads `in` checks joined by `or`", () => {
    expect(
      describe_(
        condition(
          "{{ ('package' in trigger.payload_json.description | lower) or ('parcel' in trigger.payload_json.description | lower) }}",
        ),
      ),
    ).toBe("Its description mentions package or parcel");
  });

  it("says a pattern it cannot list is a pattern", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('deliver(y|ed)|[0-9]+ boxes') }}",
        ),
      ),
    ).toBe("Its description matches a pattern");
  });

  it("names cameras Home Assistant does not have from their Frigate name", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.camera in ['front_door', 'back_yard'] }}",
        ),
      ),
    ).toBe("Seen by Front Door or Back Yard");
  });

  it("keeps a check that an alternative is not a description check", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('[0-9]+') or is_state('alarm_control_panel.home', 'armed_away') }}",
        ),
      ),
    ).toBe("Custom check on Home");
  });

  it("keeps a field's existence check, which filters messages", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.alert is defined and trigger.payload_json.camera == 'front_door' }}",
        ),
      ),
    ).toBe("Template evaluates to true");
  });

  it("says a pattern with a lookbehind is a pattern", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('(?<!no )package') }}",
        ),
      ),
    ).toBe("Its description matches a pattern");
  });

  it("keeps a lookahead with the word it limits", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('\\\\bbox(es)?\\\\b(?! truck)|package') }}",
        ),
      ),
    ).toBe("Its description mentions box (not box truck) or package");
  });

  it("keeps an optional letter that is not a plural ending opaque", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('deliver?') }}",
        ),
      ),
    ).toBe("Its description matches a pattern");
  });

  it("keeps words that only share a prefix", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('\\\\b(car|card|cars)\\\\b') }}",
        ),
      ),
    ).toBe("Its description mentions car or card");
  });

  it("keeps the payload check next to checks that do not read it", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json is defined and is_state('light.kitchen', 'on') }}",
        ),
      ),
    ).toBe("Custom check on Kitchen");
  });

  it("says a group with a suffix is a pattern", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('(package|parcel)s') }}",
        ),
      ),
    ).toBe("Its description matches a pattern");
  });

  it("drops a lookahead the same word also matches without", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('box(?! truck)|box') }}",
        ),
      ),
    ).toBe("Its description mentions box");
  });

  it("says adjacent groups are a pattern", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('(package|parcel)(box|bag)') }}",
        ),
      ),
    ).toBe("Its description matches a pattern");
  });

  it("excludes only what every listing of a word excludes", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.description is search('box(?! truck)|box(?! car)|bag(?! tag)|bag(?! tag)') }}",
        ),
      ),
    ).toBe("Its description mentions box or bag (not bag tag)");
  });

  it("keeps a description-type check next to a camera check", () => {
    expect(
      describe_(
        condition(
          "{{ trigger.payload_json.type == 'description' and trigger.payload_json.camera == 'front_door' }}",
        ),
      ),
    ).toBe("The update is a description and Seen by Front Door");
  });

  it("leaves a negated check opaque rather than invert it", () => {
    expect(
      describe_(
        condition(
          "{{ not (trigger.payload_json.description is search('package')) }}",
        ),
      ),
    ).toBe("Template evaluates to true");
  });

  it("keeps other MQTT topics generic", () => {
    expect(describe_({ trigger: "mqtt", topic: "zigbee2mqtt/button" })).toBe(
      "When a device message arrives (zigbee2mqtt/button)",
    );
  });
});
