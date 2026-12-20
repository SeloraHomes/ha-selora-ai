# Confirming risky MCP calls with the person

Every risky MCP tool previews first: called without `confirmed=true` it returns
`requires_confirmation` and changes nothing. In an app that can show a form, the
person answers that preview, not the model (`mcp_server/confirmations.py`).

- **Only an app on MCP 2026-07-28 that declares form elicitation gets forms**
  (`mcp_server/modern.py`). Claude does both; an app on the `initialize` era, or
  one declaring only URL elicitation, keeps the two-call `confirmed=true`
  contract. Forms cannot exist on the old era: asking mid-call there needs a
  session and a stream back to the app, and this server has neither.
- **In a form app the model's `confirmed` is dropped.** Otherwise the form is
  only a second chance for the model to say yes for the person. The model never
  sees the preview; it gets the result, or "declined" / "cancelled".
- **Only a ticked accept runs the call.** Claude treats a missing or false
  boolean as no, and may decline or cancel without showing the form, so anything
  short of `accept` with `confirm: true` runs nothing.
- **What runs is what was shown.** The state carries a digest of the preview,
  and an accept previews again first: if anything differs (a device that gained
  entities meanwhile) the person gets a new form instead. Most tools have no
  token of their own, so this is what binds them. The preview's token
  (`fingerprint`, `confirm_token`, `registry_id`, `content_hash`, when the tool
  takes it) is left out of that digest, since some are minted afresh by each
  preview (a Frigate plan id); the one from the preview shown goes into the
  confirmed call, which re-checks it. If the re-preview no longer asks (the
  owner turned approvals off), it has run, as the same call would anyway.
  The re-check and the act are still two steps: a change landing between them
  (from Home Assistant, its UI or another app, which no lane orders) is not
  caught. The two-call `confirmed=true` contract has the same gap, open for the
  whole conversation instead of milliseconds.
- **The state is signed, bound and spent once**: HMAC with a key held only in
  memory (a restart voids outstanding forms), bound to the credential, the tool
  and its exact arguments, valid 10 minutes (Claude accepts an answer for up to
  about four), and spent on first use. A state for another call or credential,
  or a bad signature, is a protocol error; an expired or spent one asks again.
- **A preview must stay side-effect free.** The first call runs again on every
  round, so a tool that does work before returning `requires_confirmation`
  would repeat it.
- **The form text is for the person**: the tool's title, what the preview's
  `hint` / `reason` / `note` say the action does (minus the sentences telling
  the model how to confirm, matched by `_FOR_THE_MODEL`), the arguments and the
  preview's fields. Nothing is cut silently: a long list says how many it leaves
  out, and a message over Claude's 4,000 characters says how many details it
  dropped. A new preview that puts what matters only in its model instructions
  hides it from the person — keep consequences in their own sentence.
- **A preview's `diff` is shown whole or not at all**, line by line after the
  other fields, without the `content` it was made from: it is what the person
  agrees to. A diff the tool cut (`diff_truncated`) or the form can't fit is not
  offered, since the person would be agreeing to lines they cannot see; the
  model is told to make the change in smaller edits. A cut list of details is
  still offered, saying how many it leaves out: the action stays the same.

Owners who don't trust the app itself to relay an accept honestly need approval
outside it (a phone notification, as file access does); that is a separate,
opt-in mechanism, not what a form gives.
