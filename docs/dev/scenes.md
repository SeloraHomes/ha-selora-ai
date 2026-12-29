# Scenes

`scene_utils.validate_scene_payload` decides what a scene holds;
`scene_state_mapper.validate_entity_states` normalizes each entity's state.

- **Which domains: Home Assistant's answer, not a list of ours.** A scene is
  applied through each domain's `reproduce_state` platform, so
  `entity_capabilities.scene_exclusion` asks the loaded integration
  (`platforms_exists(("reproduce_state",))`), falling back to the core list
  (`_CORE_REPRODUCIBLE_DOMAINS`) without hass or for an unloaded one. A fixed
  six-domain list dropped dropdowns, number helpers and selects from scenes.
- **Locks and alarms stay out** (`_SCENE_SECURITY_DOMAINS`): HA could set them,
  but activating a scene would then unlock or disarm with none of the approval
  those need.
- **Device setting switches stay out** (`is_actionable_entity`'s patterns): a
  camera's privacy mode swept into a room's scene would quietly stop it
  recording. The patterns are names, so a real light called "floodlight" is
  caught too — which is why exclusions are reported, not silent.
- **Nothing is left out silently.** `scene_left_out` names each excluded
  entity with its reason; MCP validate/create return it as `left_out`.
- **Schemas for the six original domains are complete** — they list every
  attribute those `reproduce_state`s use, so other keys (brightness on a
  switch) are dropped as noise. A domain without a schema of ours passes its
  `state` and attributes through, bounded (`_passthrough`).

## Changing a scene

`scene_utils.async_edit_scene_yaml` changes one scenes.yaml entry IN PLACE —
name, states, icon — and is what the panel's rename and MCP
`selora_update_scene` both run.

- **Never rebuilt through `async_create_scene`.** Home Assistant's editor stores
  `icon` and `metadata` beside the entities, and entities carry extras of their
  own; a rebuilt entry keeps only id/name/entities. A rename also must not
  re-validate members nobody mentioned (an unpaired bulb would block it).
- **New states are checked as a new scene's are** — `validate_scene_payload`,
  the security check, entities that exist — before the file is touched.
  `metadata` for an entity no longer in the scene is dropped.
- **The entity_id survives** (the YAML `id` is the registry unique_id), so an
  edit does not break what activates the scene — the reason it is not a delete
  and a create. A scene from an integration (registry platform not
  `homeassistant`) is not in scenes.yaml and is refused.
- **Applied, or rolled back.** `scene.reload` swallows a config that does not
  parse, so what was written is compared with what the platform loaded: the
  name (`_rename_applied`, from the registry) and the icon, members and each
  state (`_loaded_matches`, from the scene entity's `scene_config`). Checking
  the name and member set alone passed an icon-only change HA never read.
- **A chat refinement of a Home Assistant scene is this edit too.** Accepting a
  proposal whose `refine_scene_id` is not a `selora_ai_…` id changes that
  scenes.yaml entry in place (`websocket/scenes.py`'s
  `_accept_ha_scene_refinement`). A Selora rewrite would refuse it, and a new
  scene would leave two of the same name. The model often never saw the
  scene's id and hands back its entity_id (what `get_scene` shows it) or its
  name: the accept resolves an entity_id through the registry and takes a
  name that exactly one entry carries, and `refinement.scene_refine_target` swaps the refined scene's name
  for its id. Only that name: any other target is left as given, or a
  proposal for scene B would overwrite the scene A being refined. The target
  is still the model's word, so the scene must be one the session is about
  (`_session_owns_ha_scene`): saved by it, loaded into it from the Scenes tab,
  or named by the user as whole words (quoted, for a name as short as "On").
- **A scene the session saved stays editable** (`_SESSION_SCENE_EDIT_RULE`,
  heading `KNOWN SCENES IN THIS SESSION`). Once an edit is accepted the scene
  is reference, not a refinement, so the device and delete tools are back:
  "remove kitchen light" turned the light off on a hub and deleted the scene
  in evals. The rule makes it an edit; a plain command still runs
  (`tests/evals/test_refinement.py` checks both). Chat has no tool that
  changes a scene, which is why the rule is needed at all.
- **The copies follow** (`async_propagate_scene_edit`): the SceneStore record,
  chat sessions naming the scene, and Assist's in-memory copy.

## Marking a scene as Selora's

The YAML `id` (`selora_ai_…`) is what makes a scene Selora's, and the
"Selora AI" label (`automation_utils.async_label_as_selora`, the automations'
label) is what shows it in Home Assistant. Names are written as given.

- **Never a name prefix.** Scenes used to be written as `[Selora AI] <name>`,
  which Home Assistant's Scenes page shows as is. It is only stripped now: on
  read, from a name handed back, and once from the file at startup
  (`scene_utils.async_migrate_scene_name_prefix`, which renames in place —
  the entity_id survives — and rolls back unless HA serves the new names).
  The same pass labels EVERY Selora scene, renamed or not: one renamed before
  it ran, or whose label failed to attach, would otherwise never get one.
- **A scene found by its name's slug must carry its id.** Names are no
  longer prefixed, so `resolve_scene_entity_id` accepts a slug match only
  when the state's `id` attribute is the YAML id; otherwise a scene that
  failed to load is "found" as another scene with the same name.
- **Labels go in the entity registry**, after the reload: the scene schema
  rejects a `labels:` key in scenes.yaml.
