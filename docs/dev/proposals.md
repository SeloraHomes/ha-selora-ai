# Proposals — scenes and automations as tool calls

A scene or automation made in chat is a proposal: a card the user accepts,
written only then. With tools the model proposes by calling `propose_scene` or
`propose_automation`; a model without tools (Selora AI Local, an Ollama model
whose template takes none) still writes a fenced block in its reply.

- **The model needs a tool for the edit, not a rule.** Chat had tools to read a
  scene, delete it and run devices, but changing one was a block in the reply.
  Told "remove the kitchen light", the model reached for the tools it had: the
  light turned off on a hub, and in evals it deleted the scene. Every prompt
  rule written to stop that was a stand-in for the missing verb.
- **The tool checks, the model fixes.** `ToolExecutor._propose_scene` resolves
  the scene it changes (any id, entity_id or a name one entry carries) and
  validates the states; `_propose_automation` validates the automation and
  answers a rejection with `build_service_feedback`. A mistake goes back to the
  model in the same turn instead of being guessed at after it.
- **A good proposal ends the turn** (`requires_approval`, the short-circuit the
  delete tools use). `llm_client/proposals.proposal_reply` builds the reply a
  block would have made, so the card, Accept, the write target and resumption
  are unchanged. Both parse paths call it first: `parse_streamed_response`
  and the non-streamed tool path in `architect_chat` — before the
  cut-off-reply check, since a block the model left open in its prose loses
  nothing the tool does not hold.
- **Nothing runs beside a proposal.** A round that holds one runs only its
  proposals (`tool_executor.round_runner`); an `execute_command` sent with it
  is answered as not run. The turn ends at the card, so a device changed
  alongside would have changed before the user accepted anything. The model
  never hears that answer, so a held call becomes the proposal's
  `remaining_intent` when it declared none, and runs after the accept.
- **Never trimmed.** Tool results are cut to `MAX_TOOL_RESULT_CHARS` for the
  model's context; a proposal goes to the card instead, and trimmed, a long
  automation would lose actions silently.
- **`remaining_intent` rides the call.** The streamed block never carried it,
  which is why every streamed scene accept fell back to replaying the request
  (`resumption.md`).
- **In the command lane with their reads.** "Remove the kitchen light"
  classifies as a command, so `COMMAND_TOOL_NAMES` carries both tools and
  `get_scene` / `get_automation`: an edit passes the whole subject, which the
  model has to read first when the session does not hold it.
- **Not on MCP.** MCP has `selora_create_scene` / `selora_update_scene`, which
  write on the spot: it has no card.
- **Prompts switch on `tools_available`**: with tools, the block formats and
  their rules are left out (`_TOOL_AUTOMATION_INTENT`, `_TOOL_SCENE_INTENT`,
  `_TOOL_PROPOSAL_FORMAT`). Without tools the session's saved scenes still
  carry `_SESSION_SCENE_EDIT_RULE` (a change to one is an edit, never a device
  action), which `propose_scene` says for the model that has it. The Selora AI
  Local prompts are pinned copies and never change here
  (`selora-local-prompts.md`).
- **Judged by the evals**: `tests/evals/test_refinement.py` holds the hub
  failures, including a follow-up edit after a saved scene and a plain command
  that must still run.
