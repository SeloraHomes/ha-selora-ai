# Version history

Automations and scenes keep every version (the History tab and drawer,
`get_<kind>_versions`, restore). Both are one `version_store.VersionStore`, one
per `VersionKind`: storage key, id field, comparison (`version_changes`),
telemetry counters and the fields the summary model never sees. The history
itself is the same code for both.

- **A new kind is a `VersionKind`, not a copy.** The store, the outside-edit
  watcher (`version_watch._FILES`), the WS commands (`websocket/versions.py`),
  the summaries (`version_summaries`) and the panel drawer (a kind in
  `panel/version-kinds.js`) all take the kind. A rule added for one kind
  applies to both, which is the point.
- **Every edit is recorded, whoever made it.** Selora's writes add their
  version as they land, with message and session (`add_version`; for scenes
  inside `async_create_scene` / `async_edit_scene_yaml`, so no caller can skip
  it). Anything else — HA's automation and scene editors, a hand edit followed
  by a reload — is seen by `version_watch`. It scans the file after each
  `automation_reloaded` / `scene_reloaded` and once at start-up,
  and records what no kept version already says (`edited_outside`).
- **Every entry with a text id has a history.** The first scan gives each one
  a first version (`imported`), Selora's or not. An id-less entry has nothing
  to key a history on and gets none, and neither does a scene whose id is a
  bare number: the scene writers find an entry by its text id, so that
  version could never be restored. (The automations reader turns a numeric id
  into text, as Home Assistant does, so automations are not affected.) The
  panel shows the History tab only when the list payload says so (`versioned`
  for scenes).
- **A reload is scanned at once, never debounced.** The event says nothing of
  what changed; a scan put off to gather a burst reads only the last save and
  loses each edit before it (and a delete followed by a restore). A reload
  during a scan asks for one more after it, so a burst costs two reads.
- **A scan never acts on a subject written after it read the file.** The
  store numbers its changes; the scan takes the number before reading
  (`write_mark`) and skips any subject changed since. Without it, a scene
  created mid-scan was retired (absent from the old read), and one edited
  mid-scan got its old text recorded back as an outside edit. The write's own
  reload scans again.
- **A Selora write records what it replaced first**, when the history does
  not already say it (`async_observe` of the old entry, then `add_version`).
  An entry no scan has seen yet starts from what it was, so Selora's first
  edit of someone's automation is not its "creation"; an edit made elsewhere
  since the last scan is kept before Selora overwrites it.
- **An automation Selora did not write is validated by Home Assistant** in the
  YAML editor's command, which restores go through too (`validate_with`). Its
  history can hold YAML that only Home Assistant's rules ever applied to; the
  proposal validator would reshape or refuse it.
- **One edit, one version, whatever the order.** The scan runs after the reload
  that Selora's own write triggers. A scan that finds the newest version
  already says the same adds nothing. A Selora write that finds the newest
  version was only observed and changes nothing against it *takes that version
  over* (its message, session and action), instead of the edit appearing twice.
  Only an ordinary write does: a restore passes an action, and is always a
  version of its own.
- **"Changed nothing" is the kind's comparison, not equality.** An automation's
  `initial_state` (the toggle writes it) or a scene's editor `metadata` moving
  is not an edit, so the scan records no version for it.
- **Deleted elsewhere is deleted.** A record whose id has left the file is
  retired, like a Selora delete (`trash.md`), so a restore under the same id
  gets the history back. A missing file retires nothing: the domain may just
  not be set up from YAML.
- **A scene restore is an edit in place** (`restore_scene_version` runs
  `async_edit_scene_yaml` with the version's name, states and icon), so the
  rest of the entry stays and the restore is a version of its own. An
  automation restore goes through `update_automation_yaml` with
  `preserve_enabled_state`, so the on/off switch is not rolled back.
- **Outside versions have no message.** The panel shows a localized action
  label instead (`version_history_action_*`). Don't store English text for
  them.
