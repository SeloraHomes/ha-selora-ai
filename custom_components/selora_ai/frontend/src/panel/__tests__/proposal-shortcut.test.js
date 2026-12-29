import { describe, it, expect, vi } from "vitest";
import {
  acceptPendingProposal,
  isAcceptShortcut,
  isEditableTarget,
  pendingProposalIndex,
} from "../proposal-shortcut.js";

const SCENE = { role: "assistant", scene: { name: "Living room ON" } };
const AUTOMATION = {
  role: "assistant",
  automation: { alias: "Heat pump" },
  automation_status: "pending",
};

function makeHost(messages) {
  return {
    _messages: messages,
    _acceptScene: vi.fn().mockResolvedValue(undefined),
    _acceptAutomationWithEdits: vi.fn().mockResolvedValue(undefined),
  };
}

describe("isAcceptShortcut", () => {
  it("is Enter with Cmd or Ctrl, nothing else", () => {
    expect(isAcceptShortcut({ key: "Enter", metaKey: true })).toBe(true);
    expect(isAcceptShortcut({ key: "Enter", ctrlKey: true })).toBe(true);
    expect(isAcceptShortcut({ key: "Enter" })).toBe(false);
    expect(
      isAcceptShortcut({ key: "Enter", metaKey: true, shiftKey: true }),
    ).toBe(false);
  });
});

describe("isEditableTarget", () => {
  it("sees a field inside a shadow root through the composed path", () => {
    const e = {
      composedPath: () => [{ tagName: "HA-CODE-EDITOR" }, { tagName: "DIV" }],
    };
    expect(isEditableTarget(e)).toBe(true);
    expect(isEditableTarget({ composedPath: () => [{ tagName: "DIV" }] })).toBe(
      false,
    );
  });
});

describe("pendingProposalIndex", () => {
  it("finds a pending card on the newest reply", () => {
    expect(
      pendingProposalIndex(makeHost([{ role: "user" }, SCENE, AUTOMATION])),
    ).toBe(2);
  });

  it("ignores a card the conversation moved past", () => {
    expect(
      pendingProposalIndex(
        makeHost([SCENE, { role: "user" }, { role: "assistant" }]),
      ),
    ).toBe(-1);
    expect(pendingProposalIndex(makeHost([SCENE, { role: "user" }]))).toBe(-1);
  });

  it("ignores a card already saved", () => {
    expect(
      pendingProposalIndex(makeHost([{ ...SCENE, scene_status: "saved" }])),
    ).toBe(-1);
    expect(
      pendingProposalIndex(makeHost([{ ...SCENE, scene_id: "selora_ai_x" }])),
    ).toBe(-1);
    expect(
      pendingProposalIndex(
        makeHost([{ ...AUTOMATION, automation_status: "refining" }]),
      ),
    ).toBe(-1);
  });
});

describe("acceptPendingProposal", () => {
  it("accepts a scene through its own action", () => {
    const host = makeHost([{ role: "user" }, SCENE]);
    expect(acceptPendingProposal(host)).toBe(true);
    expect(host._acceptScene).toHaveBeenCalledWith(1);
  });

  it("accepts an automation with any YAML edits the card holds", () => {
    const host = makeHost([AUTOMATION]);
    expect(acceptPendingProposal(host)).toBe(true);
    expect(host._acceptAutomationWithEdits).toHaveBeenCalledWith(
      0,
      AUTOMATION.automation,
      "proposal_0",
    );
  });

  it("does nothing while a reply streams or a save is in flight", () => {
    const streaming = makeHost([SCENE]);
    streaming._streaming = true;
    expect(acceptPendingProposal(streaming)).toBe(false);

    const host = makeHost([SCENE]);
    host._acceptScene = vi.fn(() => new Promise(() => {}));
    expect(acceptPendingProposal(host)).toBe(true);
    expect(acceptPendingProposal(host)).toBe(false);
    expect(host._acceptScene).toHaveBeenCalledTimes(1);
  });
});
