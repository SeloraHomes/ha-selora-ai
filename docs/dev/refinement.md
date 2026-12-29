# Refinement

A chat turn refines a subject, an automation or a scene, while the user has
it open for editing: opened from its tab, or (for a scene) while a proposal is
on screen. `refinement.py` finds it (`find_active_refinement`) and every rule
below applies to every kind. A new kind of subject is a `RefinementKind` in
`KINDS`, not a new scan, parameter or prompt section.

- **One subject at a time, the most recent.** Each kind ends on its own
  statuses (an automation at any card, a scene at an accept or decline); when
  two are active, the user moved on to the later one.
- **Nothing runs while editing.** The panel says "Nothing changes until you
  accept the new version", so "turn off the heat pump" goes into the subject.
  Three layers, because each failed alone:
  - `execute_command` is withheld (`_get_tools_for_provider(editing=)`). The
    prompt rule did not hold: the model turned devices on and proposed nothing.
  - The post-reply safety net drops command intents
    (`_REFINEMENT_SUPPRESSED_BY_LANG`). It comes after the tool loop, so it
    cannot stop a tool.
  - Deterministic command short-circuits are skipped (`refining=`).
- **One prompt block** (`prompts.refinement_section`): the shared rules, then
  what a device request becomes for that kind. With tools the new version is a
  `propose_<kind>` call naming the subject's id (`proposals.md`), and the
  kind's scales live in the tool's description; without, it is the kind's
  block, with its rules (`_REFINEMENT_FOLD`, `_REFINEMENT_RULES`). A new kind
  needs its propose tool too.
- **The panel reads the same statuses** (`KINDS` in `panel/refine-guide.js`).
  Its "Editing {name}" heading and the composer's "Describe the changes…"
  follow `activeRefinement`; the heading stays above the loaded original while
  a scene's proposals come in. A new kind goes in both lists.
- **The subject as the home holds it now.** `async_current_refinement` re-reads
  an automation: a rename writes in place without ending the refinement.
- **Judged by `tests/evals/test_refinement.py`** — both hub failures are cases
  there; a prompt change to the block runs it over a few runs first.
