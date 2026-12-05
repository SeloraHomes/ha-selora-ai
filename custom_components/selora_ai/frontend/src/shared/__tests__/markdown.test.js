import { readFileSync } from "node:fs";

import { describe, it, expect } from "vitest";
import { stripAutomationBlock, renderMarkdown } from "../markdown.js";

// ---------------------------------------------------------------------------
// stripAutomationBlock
// ---------------------------------------------------------------------------
describe("stripAutomationBlock", () => {
  it("returns empty result for null/empty input", () => {
    expect(stripAutomationBlock(null)).toEqual({
      text: "",
      hasAutomationBlock: false,
      isPartialBlock: false,
      partialBlockType: null,
    });
    expect(stripAutomationBlock("")).toEqual({
      text: "",
      hasAutomationBlock: false,
      isPartialBlock: false,
      partialBlockType: null,
    });
  });

  it("detects complete automation block", () => {
    const input =
      "Here is an automation:\n```automation\nalias: Test\n```\nDone.";
    const result = stripAutomationBlock(input);
    expect(result.hasAutomationBlock).toBe(true);
    expect(result.isPartialBlock).toBe(false);
    expect(result.partialBlockType).toBe(null);
    expect(result.text).not.toContain("```automation");
    expect(result.text).toContain("Done.");
  });

  it("detects partial automation block (still streaming)", () => {
    const input = "Creating automation:\n```automation\nalias: Test\ntrigger:";
    const result = stripAutomationBlock(input);
    expect(result.hasAutomationBlock).toBe(false);
    expect(result.isPartialBlock).toBe(true);
    expect(result.partialBlockType).toBe("automation");
    expect(result.text).not.toContain("```automation");
  });

  it("returns text as-is when no automation block", () => {
    const input = "Hello, this is a normal message.";
    const result = stripAutomationBlock(input);
    expect(result.text).toBe("Hello, this is a normal message.");
    expect(result.hasAutomationBlock).toBe(false);
    expect(result.isPartialBlock).toBe(false);
    expect(result.partialBlockType).toBe(null);
  });

  it("detects complete scene block", () => {
    const input =
      'Here is a scene:\n```scene\n{"name":"Cozy","entities":{}}\n```\nDone.';
    const result = stripAutomationBlock(input);
    expect(result.hasAutomationBlock).toBe(true);
    expect(result.isPartialBlock).toBe(false);
    expect(result.partialBlockType).toBe(null);
    expect(result.text).not.toContain("```scene");
    expect(result.text).toContain("Done.");
  });

  it("detects partial scene block (still streaming)", () => {
    const input = 'Creating scene:\n```scene\n{"name":"Cozy","entities":{';
    const result = stripAutomationBlock(input);
    expect(result.hasAutomationBlock).toBe(false);
    expect(result.isPartialBlock).toBe(true);
    expect(result.partialBlockType).toBe("scene");
    expect(result.text).not.toContain("```scene");
    expect(result.text).toBe("Creating scene:");
  });

  it("strips a bare fence before the type word streams in", () => {
    // The opening ``` lands a few tokens before "command"; the lone
    // fence must not flash in the bubble.
    const input = "Locking your Front Door now.\n\n```";
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(true);
    expect(result.text).toBe("Locking your Front Door now.");
    expect(result.text).not.toContain("```");
  });

  it("strips a bare fence with a partial type token", () => {
    const input = "Locking your Front Door now.\n\n```comm";
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(true);
    expect(result.text).toBe("Locking your Front Door now.");
  });

  it("leaves a complete generic code block intact while a later fence streams", () => {
    const input = "Example:\n```\nyaml: here\n```\nNow running ```";
    const result = stripAutomationBlock(input);
    expect(result.text).toContain("yaml: here");
    expect(result.text).not.toMatch(/Now running ```/);
  });

  it("strips both automation and scene complete blocks", () => {
    const input =
      'Auto:\n```automation\nalias: Test\n```\nScene:\n```scene\n{"name":"Test"}\n```\nEnd.';
    const result = stripAutomationBlock(input);
    expect(result.hasAutomationBlock).toBe(true);
    expect(result.text).toContain("End.");
    expect(result.text).not.toContain("```automation");
    expect(result.text).not.toContain("```scene");
  });

  it("hides a fence-less automation block streaming in (JSON body)", () => {
    // Model dropped the opening ``` and streams `automation\n{ …`. No
    // fence exists yet to hide it, so without the bare-partial path the
    // raw JSON fills the bubble. We hide it and show the building spinner.
    const input =
      'I found your sensors.\n\nautomation\n{\n  "alias": "Water Leak Alert",\n  "triggers": [';
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(true);
    expect(result.partialBlockType).toBe("automation");
    expect(result.text).toBe("I found your sensors.");
    expect(result.text).not.toContain('"alias"');
  });

  it("does NOT hide a fence-less YAML automation block", () => {
    // The backend only salvages a `{` (JSON) body, not YAML. Hiding a
    // YAML body here would drop the block from the final render with no
    // proposal card and no visible fallback. It must render as raw text.
    const input =
      "Setting up.\n\nautomation\nalias: Leak\ntriggers:\n  - platform: state";
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(false);
    expect(result.text).toContain("alias: Leak");
  });

  it("does NOT hide a fence-less command block (no parser fallback)", () => {
    // Only automation/scene are salvaged bare. A bare `command\n{…}` has
    // no backend extraction, so hiding it would silently lose the call.
    const input = 'Running it.\n\ncommand\n{\n  "calls": []';
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(false);
    expect(result.text).toContain('"calls"');
  });

  it("hides a fence-less scene block streaming in", () => {
    const input = 'Building scene.\n\nscene\n{\n  "name": "Cozy",';
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(true);
    expect(result.partialBlockType).toBe("scene");
    expect(result.text).toBe("Building scene.");
  });

  it("does not treat a prose mention of 'automation' as a bare block", () => {
    const input = "I built an automation for you. Want me to refine it?";
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(false);
    expect(result.text).toContain("automation for you");
  });

  it("does NOT strip a bare block inside a generic code fence", () => {
    // A fenced example (```\nautomation\n{...}\n```) is shown as code,
    // not a proposal. Stripping it would truncate the answer to a
    // dangling fence. The bare matcher must ignore in-fence matches.
    const input =
      'Here\'s the shape:\n\n```\nautomation\n{\n  "alias": "Example"\n}\n```\n\nWant one for real?';
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(false);
    expect(result.text).toContain('"alias": "Example"');
    expect(result.text).toContain("Want one for real?");
  });

  it("strips a real bare block that follows a fenced example", () => {
    // Example inside a fence is skipped; the real proposal after it
    // (outside any fence) is still hidden.
    const input =
      'For example:\n\n```\nautomation\n{"alias":"Ex"}\n```\n\nDone.\n\nautomation\n{\n  "alias": "Real"';
    const result = stripAutomationBlock(input);
    expect(result.isPartialBlock).toBe(true);
    expect(result.partialBlockType).toBe("automation");
    expect(result.text).toContain('"alias":"Ex"'); // example kept
    expect(result.text).not.toContain('"alias": "Real"'); // proposal hidden
  });
});

// ---------------------------------------------------------------------------
// renderMarkdown
// ---------------------------------------------------------------------------
describe("renderMarkdown", () => {
  it("hides a tile marker that names no entity", () => {
    for (const marker of ["[[entities:]]", "[[entities: ]]", "[[entity:]]"]) {
      const result = renderMarkdown(`None are on.\n${marker}`);
      expect(result).toContain("None are on.");
      expect(result).not.toContain("[[");
    }
  });

  it("returns empty string for falsy input", () => {
    expect(renderMarkdown(null)).toBe("");
    expect(renderMarkdown("")).toBe("");
  });

  it("escapes HTML entities", () => {
    const result = renderMarkdown("a < b & c > d");
    expect(result).toContain("&lt;");
    expect(result).toContain("&amp;");
    expect(result).toContain("&gt;");
  });

  it("renders bold text", () => {
    const result = renderMarkdown("This is **bold** text.");
    expect(result).toContain(">bold</strong>");
  });

  it("renders a GFM pipe table", () => {
    const md = [
      "| Automation | Copies | Keep |",
      "|---|---|---|",
      "| **Doorbell** | 5 | 1 |",
      "| Game Area | 2 | 1 |",
    ].join("\n");
    const result = renderMarkdown(md);
    expect(result).toContain("<table");
    expect(result).toContain("<th");
    expect(result).toContain(">Automation</th>");
    // Header pipes must not survive as literal text.
    expect(result).not.toContain("|---|");
    // Cell keeps inline bold, and body cells render as <td>.
    expect(result).toContain("<strong>Doorbell</strong>");
    expect(result).toContain(">5</td>");
  });

  it("respects column alignment markers", () => {
    const md = ["| A | B |", "|:---|---:|", "| x | y |"].join("\n");
    const result = renderMarkdown(md);
    expect(result).toContain("text-align:left");
    expect(result).toContain("text-align:right");
  });

  it("does not treat a bare thematic break as a table", () => {
    const result = renderMarkdown("Use the pipe | operator\n---\nNext line.");
    expect(result).not.toContain("<table");
  });

  it("renders italic text", () => {
    const result = renderMarkdown("This is *italic* text.");
    expect(result).toContain("<em>italic</em>");
  });

  it("renders code blocks", () => {
    const result = renderMarkdown("```\nsome code\n```");
    expect(result).toContain("<pre");
    expect(result).toContain("some code");
  });

  it("preserves single-line fenced blocks without a language tag", () => {
    // Regression: an earlier stash regex made the language newline
    // optional, so `` ```hello``` `` got parsed as lang="hello" / body=""
    // and the rendered <pre> came out empty. Single-line content must
    // round-trip verbatim.
    const a = renderMarkdown("```hello```");
    expect(a).toContain("<pre");
    expect(a).toContain("hello");

    const b = renderMarkdown("```some code```");
    expect(b).toContain("<pre");
    // Both tokens kept — `some` was being treated as a lang tag and dropped.
    expect(b).toContain("some code");
  });

  it("strips the language tag from the rendered code block body", () => {
    // ```yaml on the opening fence is renderer metadata, not content.
    // The body inside <pre> must start with the first real line of code.
    const result = renderMarkdown("```yaml\ngroup:\n  foo: bar\n```");
    expect(result).toContain("<pre");
    expect(result).toContain("group:");
    expect(result).toContain("foo: bar");
    // Find the body inside <pre>…</pre> and assert "yaml" isn't its first token.
    const preBody = result.match(/<pre[^>]*>([\s\S]*?)<\/pre>/)?.[1] || "";
    expect(preBody.trimStart().startsWith("yaml")).toBe(false);
  });

  it("renders inline code", () => {
    const result = renderMarkdown("Use `entity_id` here.");
    expect(result).toContain("<code");
    expect(result).toContain("entity_id");
  });

  it("leaves entity markers inside fenced code blocks literal", () => {
    // YAML / config snippets must stay verbatim — a tile card replacing
    // an `[[entity:…]]` mention inside a code block would corrupt the
    // snippet the user is supposed to copy.
    const input =
      "Add this to configuration.yaml:\n" +
      "```\n" +
      "group:\n" +
      "  all_water_leak_sensors:\n" +
      "    entities:\n" +
      "      - [[entity:binary_sensor.basement|Basement]]\n" +
      "      - binary_sensor.kitchen\n" +
      "```";
    const result = renderMarkdown(input);
    expect(result).toContain("<pre");
    // Marker stays as literal text inside the block, no tile div.
    expect(result).toContain("[[entity:binary_sensor.basement|Basement]]");
    expect(result).toContain("binary_sensor.kitchen");
    // No tile grid was injected anywhere in the output (the bare-id
    // line inside the block must not coalesce into a tile either).
    expect(result).not.toContain("selora-entity-grid");
  });

  it("leaves entity_id-only bullet lines inside fenced code blocks alone", () => {
    // Bare `light.kitchen` bullets in prose would coalesce into a tile
    // grid; inside a fenced block they must stay literal.
    const input = ["```yaml", "- light.kitchen", "- light.office", "```"].join(
      "\n",
    );
    const result = renderMarkdown(input);
    expect(result).toContain("<pre");
    expect(result).toContain("light.kitchen");
    expect(result).toContain("light.office");
    expect(result).not.toContain("selora-entity-grid");
  });

  it("leaves entity markers inside inline code spans literal", () => {
    const result = renderMarkdown(
      "Reference it as `[[entity:light.kitchen|Kitchen]]` in your snippet.",
    );
    expect(result).toContain("<code");
    expect(result).toContain("[[entity:light.kitchen|Kitchen]]");
    expect(result).not.toContain("selora-entity-grid");
  });

  it("renders headings", () => {
    expect(renderMarkdown("# Title")).toContain("Title");
    expect(renderMarkdown("# Title")).toContain("font-weight:700");
    expect(renderMarkdown("## Subtitle")).toContain("Subtitle");
    expect(renderMarkdown("### Section")).toContain("Section");
    expect(renderMarkdown("#### Subsection")).toContain("Subsection");
  });

  it("renders bullet lists", () => {
    const result = renderMarkdown("- Item one\n- Item two");
    expect(result).toContain("Item one");
    expect(result).toContain("Item two");
    expect(result).toContain("border-left");
  });

  it("renders numbered lists", () => {
    const result = renderMarkdown("1. First\n2. Second");
    expect(result).toContain("First");
    expect(result).toContain("Second");
  });

  it("converts newlines to <br>", () => {
    const result = renderMarkdown("Line 1\nLine 2");
    expect(result).toContain("<br>");
  });

  it("strips <br> on BOTH sides of an entity grid div", () => {
    // The grid div carries its own 12px top/bottom margin. Surrounding
    // <br>s on top of that produce visibly uneven gaps above and below
    // the tile in the chat bubble. Regression: the after-strip regex
    // used to require the class attribute to be the LAST attribute on
    // the div, but the rendered HTML now puts `data-entity-ids` after
    // `class`, so the strip silently failed on the trailing side.
    const result = renderMarkdown(
      "Yes, you have a garage door.\n\n[[entities:cover.garage_door]]\n\nAnything else?",
    );
    expect(result).not.toMatch(/<br>+<div class="selora-entity-grid"/);
    expect(result).not.toMatch(
      /<div class="selora-entity-grid"[^>]*><\/div><br>/,
    );
  });

  it("renders single-entity references as a one-card grid", () => {
    // Both [[entity:…|label]] and [[entities:…]] route to the same
    // grid placeholder — the chat layer hydrates them with HA tile
    // cards. The label from the legacy form is intentionally dropped
    // (the tile shows the registry friendly_name).
    const result = renderMarkdown(
      "The [[entity:light.kitchen|kitchen light]] is on.",
    );
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain('data-entity-ids="light.kitchen"');
    expect(result).not.toContain("[[entity:");
  });

  it("ignores malformed entity placeholders", () => {
    // Missing entity_id pattern — must look like <domain>.<object_id>.
    const result = renderMarkdown("[[entity:not-an-id|nope]]");
    expect(result).not.toContain("selora-entity-grid");
    expect(result).toContain("[[entity:not-an-id|nope]]");
  });

  it("renders entity-grid placeholders", () => {
    const result = renderMarkdown(
      "Lights on:\n[[entities:light.kitchen,light.office_rgbw]]",
    );
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain(
      'data-entity-ids="light.kitchen,light.office_rgbw"',
    );
    expect(result).not.toContain("[[entities:");
  });

  it("ignores malformed entity-grid placeholders", () => {
    // Bad ids fall through unchanged; an empty list renders nothing.
    expect(renderMarkdown("[[entities:]]")).not.toContain("selora-entity-grid");
    expect(renderMarkdown("[[entities:not-an-id]]")).toContain(
      "[[entities:not-an-id]]",
    );
  });

  it("salvages bullet lists of entity_ids into a tile grid", () => {
    // Mirror the shape the LLM tends to emit when it ignores the prompt:
    // bulleted entity_ids interspersed with "— on (brightness …)" lines.
    const input = [
      "Here are the lights that are currently on:",
      "",
      "- light.ceiling_lights",
      "- — on (brightness: 180)",
      "",
      "- light.kitchen_lights",
      "- — on (brightness: 180)",
      "",
      "- light.office_rgbw_lights",
      "- — on (brightness: 180)",
      "",
      "Let me know if you need anything else.",
    ].join("\n");
    const result = renderMarkdown(input);
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain(
      'data-entity-ids="light.ceiling_lights,light.kitchen_lights,light.office_rgbw_lights"',
    );
    // The raw entity_ids must NOT appear — they're inside the data attr only.
    expect(result).not.toContain(">light.ceiling_lights<");
    // Surrounding prose stays intact.
    expect(result).toContain("Here are the lights");
    expect(result).toContain("Let me know if you need anything else");
  });

  it("coalesces consecutive bare markers into one grid", () => {
    // The LLM sometimes emits one `[[entities:…]]` line per entity
    // instead of one combined block. Without coalescing, each becomes
    // its own one-tile grid, the area-grouping pass sees groups.size
    // === 1 per grid, and no headers appear. Combine the run.
    const input = [
      "Lights currently on:",
      "",
      "[[entities:light.kitchen]]",
      "[[entities:light.bedroom_main]]",
      "[[entities:light.exterior_back_porch]]",
      "",
      "All set.",
    ].join("\n");
    const result = renderMarkdown(input);
    const gridMatches = result.match(/class="selora-entity-grid"/g) || [];
    expect(gridMatches.length).toBe(1);
    expect(result).toContain(
      'data-entity-ids="light.kitchen,light.bedroom_main,light.exterior_back_porch"',
    );
  });

  it("coalesces consecutive bulleted markers into one grid", () => {
    // Without coalescing, each `- [[entity:…]]` bullet becomes its
    // own one-tile grid block with a <br> between, producing huge
    // vertical gaps. The combined `[[entities:…]]` block lets the
    // grid auto-flow tiles inline with normal spacing.
    const input = [
      "You have the following lights:",
      "",
      "- [[entity:light.ceiling_lights|Ceiling Lights]]",
      "- [[entity:light.kitchen_lights|Kitchen Lights]]",
      "- [[entity:light.office_rgbw_lights|Office RGBW Lights]]",
      "",
      "Let me know if you need anything.",
    ].join("\n");
    const result = renderMarkdown(input);
    // Exactly one grid (not three).
    const gridMatches = result.match(/class="selora-entity-grid"/g) || [];
    expect(gridMatches.length).toBe(1);
    expect(result).toContain(
      'data-entity-ids="light.ceiling_lights,light.kitchen_lights,light.office_rgbw_lights"',
    );
  });

  it("strips trailing state hints from same-line bulleted markers", () => {
    // Common LLM shape: bulleted marker with the state glued onto
    // the same line ("- [[entity:…]] — brightness: 255"). The
    // coalescing pass groups the consecutive bulleted markers into
    // a single combined grid (no per-tile vertical stacking) and
    // drops the trailing dash hint (the tile shows live state).
    const input = [
      "Lights currently on:",
      "",
      "- [[entity:light.living_room_floor_lamp|Living Room Floor Lamp]] — brightness: 255",
      "- [[entity:light.living_room_side_lamp|Living Room Side Lamp]] — brightness: 17",
      "",
      "All set.",
    ].join("\n");
    const result = renderMarkdown(input);
    // One combined grid, not two separate ones.
    const gridMatches = result.match(/class="selora-entity-grid"/g) || [];
    expect(gridMatches.length).toBe(1);
    expect(result).toContain(
      'data-entity-ids="light.living_room_floor_lamp,light.living_room_side_lamp"',
    );
    // Trailing hint dropped.
    expect(result).not.toContain("brightness: 255");
    expect(result).not.toContain("brightness: 17");
    expect(result).toContain("All set");
  });

  it("strips trailing state hints from bare same-line markers", () => {
    // Same shape but without the leading bullet — the marker stays
    // (gets inline-substituted into a tile grid), the dash hint goes.
    const input = "[[entity:light.kitchen|Kitchen]] — on (brightness: 200)";
    const result = renderMarkdown(input);
    expect(result).toContain('data-entity-ids="light.kitchen"');
    expect(result).not.toContain("brightness");
    expect(result).not.toContain("— on");
  });

  it("unwraps bulleted entity markers and drops their state line", () => {
    // The LLM follows the prompt and emits `[[entity:…]]`, but as a
    // bullet item — without the unwrap we'd render the tile inside a
    // bullet div (visible orange bar to its left) AND keep the
    // redundant "— on (…)" bullet underneath the tile.
    const input = [
      "However, the following light is on in the **Living Room**:",
      "",
      "- [[entity:light.living_room_rgbww_lights|Living Room Lights]]",
      "- — on (brightness: 180)",
      "",
      "If you need anything else, let me know!",
    ].join("\n");
    const result = renderMarkdown(input);
    // Tile placeholder rendered.
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain(
      'data-entity-ids="light.living_room_rgbww_lights"',
    );
    // No bullet wrapper around the tile (would produce border-left).
    expect(result).not.toMatch(
      /border-left:[^"]*"[^>]*>[\s\S]*selora-entity-grid/,
    );
    // State annotation gone — the tile shows it live.
    expect(result).not.toContain("brightness: 180");
    expect(result).not.toContain("— on");
  });

  it("absorbs state annotations after blank lines", () => {
    // Common LLM shape: each bullet is separated by a blank line, so
    // the "— on …" annotation lands two lines after the entity_id.
    // The tile card already shows the live state, so we drop the
    // annotation rather than render it next to the card.
    const input = [
      "The light is on:",
      "",
      "- light.living_room_rgbww_lights",
      "",
      "- — on (brightness: 180)",
      "",
      "Let me know if you need anything else.",
    ].join("\n");
    const result = renderMarkdown(input);
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain(
      'data-entity-ids="light.living_room_rgbww_lights"',
    );
    // The annotation must not survive — it's redundant with the tile.
    expect(result).not.toContain("brightness: 180");
    expect(result).not.toContain("— on");
    expect(result).toContain("Let me know if you need anything else");
  });

  it("salvages a single bulleted entity_id into a tile", () => {
    // Mirror the "list of one" shape from a state query for a single
    // room — the LLM emits the entity_id alone on a bullet line plus
    // a state hint. Even a run of one is unambiguously a list since
    // ID_LINE refuses to match a line that has any text past the id.
    const input = [
      "The following light is currently on in the Living Room:",
      "",
      "- light.living_room_rgbww_lights",
      "- — on (brightness: 180)",
      "",
      "If you need anything else, let me know!",
    ].join("\n");
    const result = renderMarkdown(input);
    expect(result).toContain('class="selora-entity-grid"');
    expect(result).toContain(
      'data-entity-ids="light.living_room_rgbww_lights"',
    );
    expect(result).toContain("Living Room");
    expect(result).toContain("If you need anything else");
  });

  it("leaves prose mentions of an entity_id alone", () => {
    // ID_LINE refuses to match a line with content past the id, so a
    // mid-paragraph mention can't get collapsed even when bulleted.
    const result = renderMarkdown("- set light.kitchen to 50% brightness");
    expect(result).not.toContain("selora-entity-grid");
    expect(result).toContain("light.kitchen");
  });

  it("hides unclosed entity markers mid-stream", () => {
    // Streaming chunk lands with the marker half-typed — must not
    // appear as raw `[[entity:light.kitch` text in the bubble.
    expect(renderMarkdown("Turning on:\n[[entity:light.kitch")).not.toContain(
      "[[entity:",
    );
    expect(
      renderMarkdown("Five lights are on:\n[[entities:light.kit"),
    ).not.toContain("[[entities:");
    // A complete marker after the partial one still renders as a grid.
    const complete = renderMarkdown(
      "Turning on:\n[[entity:light.kitchen|Kitchen Lights]]",
    );
    expect(complete).toContain('class="selora-entity-grid"');
    expect(complete).toContain('data-entity-ids="light.kitchen"');
  });

  it("strips [Domain] (N total): grouping headers emitted by the LLM", () => {
    const input = "[Light] (5 total):\n[[entities:light.kitchen,light.office]]";
    const result = renderMarkdown(input);
    expect(result).not.toContain("[Light]");
    expect(result).toContain('class="selora-entity-grid"');
  });

  it("strips [Domain] (N): header without the word total", () => {
    const input = "[Switch] (3):\n[[entities:switch.a,switch.b,switch.c]]";
    const result = renderMarkdown(input);
    expect(result).not.toContain("[Switch]");
    expect(result).toContain('class="selora-entity-grid"');
  });

  // -------------------------------------------------------------------------
  // XSS regression coverage
  //
  // The output of renderMarkdown is assigned via `.innerHTML=` in
  // panel/render-chat.js. The renderer is the only sanitization layer; if
  // any of these tests start producing live HTML, an LLM response (or any
  // attacker-controlled string that reaches the chat bubble) becomes XSS.
  // -------------------------------------------------------------------------
  describe("XSS hardening", () => {
    it("escapes raw <script> tags", () => {
      const out = renderMarkdown("<script>alert(1)</script>");
      expect(out).not.toContain("<script");
      expect(out).toContain("&lt;script&gt;");
    });

    it("escapes <img onerror> payloads", () => {
      const out = renderMarkdown('<img src=x onerror="alert(1)">');
      // No live <img …> tag — the < and > must be entity-escaped.
      expect(out).not.toMatch(/<img\b/i);
      expect(out).toContain("&lt;img");
    });

    it("escapes <svg onload> payloads", () => {
      const out = renderMarkdown('<svg onload="alert(1)"></svg>');
      expect(out).not.toMatch(/<svg\b/i);
      expect(out).toContain("&lt;svg");
    });

    it("escapes javascript: URLs in markdown autolink-shaped text", () => {
      const out = renderMarkdown("[click](javascript:alert(1))");
      // We don't render markdown links to <a> at all — but if that ever
      // changes, the href must not be a javascript: URL.
      expect(out).not.toMatch(/<a[^>]+href=["']?javascript:/i);
    });

    it("does not allow attribute-break in entity-grid id list", () => {
      // The entity regex is strict ([a-z_]+\.[a-z0-9_\-]+) so quotes
      // never reach the data-entity-ids attribute. Verify defence-in-depth:
      // a malformed payload must not produce a selora-entity-grid div with
      // attacker-controlled attributes.
      const malicious = '[[entities:light.k"onmouseover="alert(1)]]';
      const out = renderMarkdown(malicious);
      expect(out).not.toMatch(/<div[^>]*\sonmouseover=/i);
      // The malformed payload must not have produced a tile grid div at all.
      expect(out).not.toContain("selora-entity-grid");
    });

    it("does not allow event handlers via raw HTML attributes", () => {
      const out = renderMarkdown('<div onclick="alert(1)">x</div>');
      // The literal <div …> must be escaped; no live element with onclick.
      expect(out).not.toMatch(/<div\b[^>]*\sonclick=/i);
      expect(out).toContain("&lt;div");
    });

    it("escapes HTML inside fenced code blocks", () => {
      const out = renderMarkdown("```\n<script>alert(1)</script>\n```");
      // The literal tag must be escaped — but the code-block wrapper is
      // emitted by the renderer, so a <pre> element is expected.
      expect(out).toContain("&lt;script&gt;");
      expect(out).not.toMatch(/<script\b/i);
    });

    it("escapes HTML inside inline code spans", () => {
      const out = renderMarkdown("Use `<img src=x onerror=1>` carefully");
      expect(out).not.toMatch(/<img\b/i);
      expect(out).toContain("&lt;img");
    });

    it("escapes raw HTML mixed with markdown bold", () => {
      const out = renderMarkdown("**bold** then <script>x</script>");
      expect(out).toContain(">bold</strong>");
      expect(out).not.toMatch(/<script\b/i);
    });

    it("escapes HTML smuggled via [Domain] header strip path", () => {
      // The pre-escape strip path operates on raw text. Make sure it
      // can't produce live HTML if the regex misfires.
      const out = renderMarkdown(
        "[Light] (1 total):\n<script>alert(1)</script>",
      );
      expect(out).not.toMatch(/<script\b/i);
    });

    it("escapes HTML inside _coalesceEntityListings input", () => {
      const out = renderMarkdown(
        "**Lights:**\n- <img src=x onerror=alert(1)>\n- light.kitchen",
      );
      expect(out).not.toMatch(/<img\b/i);
    });
  });
});

describe("the dashboard card", () => {
  // A page is not a device, so it gets its own element rather than an entity
  // tile — the card that takes you to a dashboard should not look like the
  // card that toggles a light.
  it("renders a marker as a link card carrying its label and path", () => {
    const html = renderMarkdown("Done.\n\n[[dashboard:/office/0|Office]]");
    expect(html).toContain('class="selora-dashboard-link"');
    expect(html).toContain('href="/office/0"');
    expect(html).toContain("Office");
    expect(html).toContain("mdi:view-dashboard-outline");
  });

  // A turn that created four views emits four markers, one per page. The card
  // is block-level, so the stacking is the stylesheet's job and every adjacent
  // <br> is a blank line nobody asked for.
  it("stacks one card per page with no breaks carrying the layout", () => {
    const html = renderMarkdown(
      "Created two views.\n\n[[dashboard:/lovelace/rooms|Rooms]]\n[[dashboard:/lovelace/security|Security]]",
    );
    const cards = html.match(/class="selora-dashboard-link"/g);
    expect(cards).toHaveLength(2);
    expect(html).not.toMatch(/<br><a class="selora-dashboard-link"/);
    expect(html).not.toMatch(/<\/span><\/span><\/a><br>/);
  });

  // The card used to be inline-flex with the break above it deliberately
  // dropped, on the reasoning that its top margin provided the gap. A margin
  // does not move an inline box onto its own line, so the card rendered on the
  // last line of the prose — beside the final two words of a wrapped
  // paragraph. The layout has to come from the stylesheet, and the markup
  // pass alone cannot prove that, so this asserts the rule itself.
  it("declares the card block-level in the stylesheet", () => {
    const chatStyles = readFileSync(
      new URL("../../panel/styles/chat.css.js", import.meta.url),
      "utf8",
    );
    const rule = chatStyles.match(/\.selora-dashboard-link \{[^}]*\}/)?.[0];
    expect(rule).toBeTruthy();
    // The declaration, not the prose: the comment above it names the shape
    // this replaced.
    expect(rule).not.toMatch(/display:\s*inline-flex/);
    expect(rule).toMatch(/display:\s*flex/);
    expect(rule).toMatch(/width:\s*fit-content/);
  });

  // The strip is anchored on the card's own closing shape (label span, text
  // span, anchor), so prose that follows a card keeps flowing after it — the
  // block-level card ends the line by itself.
  it("carries on with the prose after a card", () => {
    const html = renderMarkdown("[[dashboard:/office/0|Office]]\nHave a look.");
    expect(html).toContain('class="selora-dashboard-link"');
    expect(html).toContain("Have a look.");
    expect(html).not.toMatch(/<\/span><\/span><\/a><br>/);
  });

  it("falls back to a label when the marker carries none", () => {
    const html = renderMarkdown("[[dashboard:/lovelace/2]]");
    expect(html).toContain('href="/lovelace/2"');
    expect(html).toContain("Open the dashboard");
  });

  it("renders nothing for a path that is not same-origin", () => {
    // The backend composes the url from a tool result, but the marker travels
    // through the model's text — so a protocol-relative host or a scheme must
    // not become an anchor.
    for (const bad of [
      "[[dashboard://evil.example/x|Hi]]",
      "[[dashboard:javascript:alert(1)|Hi]]",
      "[[dashboard:https://evil.example|Hi]]",
      "[[dashboard:office/0|Hi]]",
    ]) {
      const html = renderMarkdown(bad);
      expect(html).not.toContain("selora-dashboard-link");
      expect(html).not.toContain("<a ");
    }
  });

  // The escape pass this runs after covers `&`, `<` and `>` and nothing else,
  // so a quote in the marker used to close `href="` and hand the rest of the
  // path to the parser as attributes — and no whitespace is needed to do it,
  // because `/` separates attributes in the HTML tokenizer just as a space
  // does. The output goes through `.innerHTML`, so that was script execution
  // in the panel from a string the model wrote.
  it("cannot break out of the href attribute", () => {
    for (const marker of [
      '[[dashboard:/a"/onmouseover="alert(1)"|Hi]]',
      "[[dashboard:/a'/onmouseover='alert(1)'|Hi]]",
      '[[dashboard:/a"><img/src=x/onerror=alert(1)>|Hi]]',
    ]) {
      const html = renderMarkdown(marker);
      // Asserted on TAGS, not on the words: a marker the pattern now refuses
      // stays in the bubble as literal text, where "onmouseover=" is a string
      // the user can read and not an attribute the browser acts on. What must
      // never appear is an event handler inside a tag, or a second quote
      // inside the href — the break-out itself.
      expect(html).not.toMatch(/<[^>]*\son\w+\s*=/i);
      expect(html).not.toMatch(/href="[^"]*["']/);
    }
  });

  it("keeps an escaped ampersand in a path escaped exactly once", () => {
    // A general attribute escaper would run over text `&` had already become
    // `&amp;` in, rendering the path as `&amp;amp;`.
    const html = renderMarkdown("[[dashboard:/office?a=1&b=2|Office]]");
    expect(html).toContain('href="/office?a=1&amp;b=2"');
    expect(html).not.toContain("&amp;amp;");
  });
});
