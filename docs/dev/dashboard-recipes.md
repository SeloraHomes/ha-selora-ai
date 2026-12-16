# Dashboard recipes

> Design note: slices marked "built" are; the rest is planned. Sections move
> from "to build" to rules as each slice lands.

A dashboard recipe installs a whole Lovelace dashboard: it binds the home's
devices to roles, installs what the dashboard needs (a package, integrations,
its card), and writes one dashboard that a card shipped in the recipe draws.
It is still a recipe — catalog, wizard, install record, update entity,
Reconfigure, uninstall — so it reuses that pipeline rather than growing a
second one beside it.

Two recipes shape this note:

- **Packers Fan** (first): one `custom:packers-fan-card` in a panel view, a
  package (Touchdown Mode boolean, celebration script, touchdown automation)
  and the Team Tracker integration from the Home Assistant Marketplace.
- **Selora Signature** (second): one `custom:selora-home` card whose config
  lists the home's lights, climate, shades, media, cameras, locks and scenes.

## Rules

- **No model at install.** The layout belongs to the card; the recipe only maps
  bindings onto the card's config. Two installs on the same bindings write the
  same document, which is what lets an update and Reconfigure rewrite it
  safely. A dashboard that needs judgment per home (a one-off client design) is
  the Selora Dashboard Designer skill's job over MCP, not a recipe's.
- **The recipe owns the dashboard.** It creates it at its own `url_path`,
  rewrites the whole document on update and Reconfigure, and deletes it on
  uninstall. It never writes into a dashboard the user made, even one made
  at the same URL after the recipe's was deleted: Home Assistant's id for a
  dashboard is its URL, so the recipe writes `selora_recipe: <slug>` into
  its document (Home Assistant's editor keeps it) and owns only a dashboard
  that still carries it. An update keeps the previous version's files
  until it is recorded. A recipe's dashboard keeps its `url_path` for
  life: an update that changes it is refused, since moving would delete
  the old dashboard and any edits in it without asking. The manifest's
  `url_path` is read as Home Assistant's slug of it (`packers_fan` is
  `packers-fan`), the address HA creates and the record keeps: compared
  raw, every update would read as a move. This reverses
  `recipe-updates.md`'s "the dashboard step is skipped" for owned dashboards
  only; a placed card keeps that rule.
- **An update overwrites edits, and says so first.** The record keeps a hash of
  the document it wrote. When the stored document no longer matches, the update
  and Reconfigure warn that the user's changes will be replaced. Without it, a
  user who moved one card loses it with no idea why.
- **Devices are picked in the wizard, not guessed.** Roles use
  `selection: required` with every candidate ticked, so the user unticks what
  should stay off the wall (or out of the celebration). The record keeps the
  unticked entities as **declined**, next to `bindings`: otherwise "new devices
  for your dashboard" suggests every light the user left off on purpose,
  forever.
- **Our card and its assets travel in the recipe archive.** The `.tar.gz`
  carries the card's JS, anything it vendors, fonts and images. The card's
  version is the recipe's version, so an update replaces the card and the
  dashboard together. Third-party cards and integrations come from the Home
  Assistant Marketplace, pinned to a version, never bundled: a module defined
  twice throws on its second `customElements.define`.
- **The manifest's `dashboard` reads like Home Assistant's.** Its settings
  (`url_path`, `title`, `icon`, …) sit beside its `views`, and `views` is what
  says the recipe creates the whole dashboard (`card` places one card
  instead; the two are exclusive). What the dashboard takes from the
  integration's shared helpers goes under `uses`, apart from its own
  settings: the name tells whoever writes or reads a recipe that the code
  behind it is not in the archive (as GitHub Actions' `uses:`). Not
  `helpers`, which in Home Assistant means input_boolean and its kin, which
  recipes also create. Unknown keys are refused at both levels, so a helper
  setting put beside the views fails loudly rather than being ignored.
- **What every dashboard needs comes from the integration, once.** Full
  screen, keeping the screen on, coming back after idle minutes and the
  common fonts are `dashboard.uses` settings, applied in the browser by
  the dashboard helper (`dashboard_display.py`, `frontend/src/dashboards/`).
  A card carries none of it, so a fix reaches every dashboard. A recipe using
  them needs `min_integration_version` at the release that ships them.
  - **Full screen** hides Home Assistant's sidebar and toolbar, with a
    top-right button to bring them back (below the toolbar while it shows,
    not over its buttons). Escape leaves too, except when pressed in a
    dialog or a text field, which it closes or clears: someone stuck in full
    screen reaches for Escape first. Leaving is remembered per browser and
    dashboard, so a desktop that left stays out while a wall tablet stays in.
  - **`return_after`** brings back only a browser whose full screen
    dashboard this is and that has not left it: never someone using Home
    Assistant on a desktop.
  - **The helper is on every page** (`frontend.add_extra_js_url`), so it is
    small (no lit, no locale data: its few words come from the integration's
    translations in the asker's language) and does nothing off a recipe
    dashboard. Any signed-in person may read the settings: a wall tablet is
    rarely an administrator.
  - **Back to the recipe, for administrators.** The helper adds a link at
    the bottom of every recipe dashboard to its recipe in Selora AI
    (`/selora-ai/dashboards/<slug>`), where its devices change. Not "edit the
    dashboard": the next Reconfigure rewrites the document. Hidden while
    the dashboard is being edited.
- **Dashboards have their own page; each recipe shows once.** A recipe that
  owns a dashboard is listed under Dashboards, never Recipes, so it is chosen
  by its picture and Recipes by the devices it works with. Same catalog,
  wizard, updates and readiness; only the page differs, and a recipe opened
  from Dashboards lives at `/selora-ai/dashboards/<slug>` and goes back there.
  An installed dashboard leaves the gallery for "Your dashboards" (Open,
  Manage), so it never shows twice; tabs that repeated a recipe up to three
  times, drawn differently each time, were confusing. The gallery shows the
  picture at full card width; the catalog marks a dashboard with
  `kind: dashboard` and may give its picture as `preview_url`, kept only when
  hosted beside the catalog (every browser opening the page loads it). A
  downloaded archive's own picture wins over the catalog's, since it is what
  Install puts on the wall (an upload may be newer than the catalog), and is
  read again whenever an upload, fetch or update replaces the archive.
  A downloaded recipe never installed can be removed from its page
  (`recipes/discard`): one the catalog does not list leaves the panel, an
  upload of one it does at another version gives way to the catalog's;
  otherwise an upload stays in the gallery for good. An installed one goes
  only with Uninstall, since its updates and Reconfigure run from it.
  Recipes is one grid of same-shaped cards that chips (Installed, Updates,
  each category) only narrow.
- **A card's "Ready to install" is the wizard's own answer.** The catalog and
  list responses carry `readiness`, computed by `recipes/readiness.py` from
  the resolver's role matcher and the install's integration test, never
  taken from the catalog. Only required roles count. A role that does not
  parse leaves the card without a status rather than guessing.
- **No font or asset hosts.** A recipe lists the bundled fonts it uses in
  `dashboard.uses.fonts` (`inter`, `barlow-condensed`, `bebas-neue`; served
  from `frontend/fonts/`). Any other font ships in the archive (the font
  files, their licence, and a `fonts.css` of `@font-face` rules), registered
  as a Lovelace **`css`** resource. Either way the rules reach the document:
  a browser ignores `@font-face` declared inside a card's shadow root. Not
  Google Fonts (a request from every viewer's browser, and missing without
  internet), and not Selora OS's `/local/selora/fonts/fonts.css` (the recipe
  would work only on Selora hubs).
- **The Marketplace comes first.** Marketplace installs and integration setup
  run before devices are picked: the roles cannot resolve until the integration
  has made its entities (Team Tracker's sensor), and an integration needs a
  restart. Putting them first means nothing the user chose has to survive the
  restart; the staged bundle already does. The wizard's button is the person's
  confirmation that `hacs_bridge` requires, and it names the risk (third-party
  Python running inside Home Assistant). It is not the Marketplace's own
  first-run warning, which each person accepts in the Marketplace: the
  download runs as the person who pressed it, and a refusal shows a button to
  the Marketplace rather than accepting it for them.
- **A Marketplace repository already installed is the user's.** The recipe
  neither upgrades nor downgrades it and records no claim. One the recipe
  downloaded is claimed (`recipes/marketplace.py`'s own store until the
  install record exists, then `marketplace_installed`) and its files go with
  the config entry the recipe set up: one tick in the uninstall modal. An
  entry the user set up themselves keeps its files, and another installed
  recipe that downloaded the same repository keeps it.
- **The download is checked against the manifest.** The repository must be
  an integration providing the manifest's domain, or the pin would put
  unrelated Python inside Home Assistant on the recipe's word.
- **A picture of the dashboard, from the archive.** `dashboard.preview`
  names a PNG, JPEG or WebP in the bundle (at most 1 MB, checked at load).
  `recipes/get` sends it inline as a `data:` URL, because the wizard shows it
  on the overview, before anything is installed and served. The last step
  shows it again as the way into the dashboard. No SVG, since one can carry
  script.
- **Outside data is optional, and declared.** A card may call a public API from
  the browser (Packers: ESPN schedule and standings, Open-Meteo weather) only
  when the recipe's description names it, since every viewer's browser talks to
  it. It must keep working from Home Assistant's own entities when that API
  fails or changes: ESPN's is unofficial.
- **Recipe automations ship enabled**, as every recipe's do. The Packers kit's
  `initial_state: false` was a pending approval in a chat, not a choice.

## Packers Fan as a recipe

```yaml
slug: packers-fan
version: 1.0.0
min_integration_version: …        # the release that ships this pipeline
roles:
  - {id: team, kind: sensor, integration: teamtracker, match: green_bay, max_count: 1}
  - {id: celebration_lights, kind: light, selection: required, min_count: 0}
  - {id: speaker, kind: media_player, selection: required, min_count: 0, max_count: 1}
inputs:
  - {id: tts_engine, type: string, resolver: tts_engine}
integrations:
  - domain: teamtracker
    title: Team Tracker
    marketplace: {repository: vasqued2/ha-teamtracker, version: …}   # pinned release
    auto_setup: {values: {league_id: NFL, team_id: GB}}   # field names: check its flow
package_files: [package/packers.yaml.j2]
assets:                            # bundle-relative files or directories, all served
  - {path: card/packers-fan-card.js, resource: module}
dashboard:                           # views: the recipe creates the whole dashboard
  url_path: packers-fan
  title: Packers Fan
  icon: mdi:football
  preview: card/preview.webp         # shown by the wizard
  uses:                              # from the integration, not this archive: see Rules
    fullscreen: true
    keep_awake: true
    return_after: 5                  # idle minutes
    fonts: [barlow-condensed, bebas-neue]
  views:
    - path: lambeau
      type: panel
      background: "#04100b"
      cards:
        - type: custom:packers-fan-card
          entity: ${role:team}
          touchdown_mode: input_boolean.packers_touchdown_mode
          touchdown_script: script.packers_touchdown
```

The package template is the kit's `packages_packers.yaml` with its literal
entities replaced: the four Caseta lights by `roles.celebration_lights`,
`media_player.dining_room` by `roles.speaker`, `tts.google_translate_en_com`
by `inputs.tts_engine`. With no speaker bound, the announcement step is left
out rather than pointed at nothing. The card's `touchdown_mode` and
`touchdown_script` are the package's own entities, so they stay literal.

**Team Tracker is a Marketplace integration** (`vasqued2/ha-teamtracker`),
Python that loads only after a restart. Its prereq has three states, each with
its own button in the wizard:

| State | Detected by | Button |
|---|---|---|
| Not downloaded | no integration named `teamtracker` (`async_get_integration` fails) | Install from the Marketplace |
| Downloaded, not loaded | the integration exists, `teamtracker` not in `hass.config.components` | Restart Home Assistant |
| Loaded, no entry | no `teamtracker` config entry | Set up (`auto_setup`: league NFL, team GB) |

After the restart the user reopens the recipe and the pipeline runs again from
the top on the staged bundle; each state it already passed is a no-op.

**Open: one team or any team.** The card already reads `team` and `team_id`,
and Team Tracker takes the team in its flow, so a team input could make this
"NFL fan" for every team. The colours and wordmark are Packers', and a public
catalog carrying team branding needs a trademark answer first.

## Selora Signature as a recipe

```yaml
roles:
  - {id: scenes,  kind: scene,               selection: required, min_count: 0, max_count: 4}
  - {id: lights,  kind: light,               selection: required, min_count: 0}
  - {id: climate, kind: climate,             selection: required, min_count: 0}
  - {id: shades,  kind: cover, device_class: shade, selection: required, min_count: 0}
  - {id: media,   kind: media_player,        selection: required, min_count: 0}
  - {id: cameras, kind: camera,              selection: required, min_count: 0}
  - {id: locks,   kind: lock,                selection: required, min_count: 0}
  - {id: alarm,   kind: alarm_control_panel, min_count: 0, max_count: 1}
  - {id: weather, kind: weather,             min_count: 0, max_count: 1}
inputs:
  - {id: home_name, type: string}
assets:
  - {path: card/selora-home.js, resource: module}
  - card/vendor/
dashboard:
  url_path: selora-home
  title: Home
  icon: mdi:home
  uses:                              # replaces its own selora-fullscreen.js and fonts
    fullscreen: true
    keep_awake: true
    return_after: 5
    fonts: [inter, barlow-condensed]
  views:
    - path: home
      type: panel
      cards:
        - type: custom:selora-home
          home: ${input:home_name}
          weather: ${role:weather}
          alarm: {entity: ${role:alarm}}
          lights: ${roles:lights}
          climate: ${roles:climate}
          …
```

`${roles:<id>}` expands to one item per bound entity, in the order picked:
`{entity, name, room}`. `name` is the registry name, else the friendly name;
`room` is the entity's area, else its device's area, and is left out when
there is neither. Both are read when the dashboard is written, so a rename
reaches it at the next update or Reconfigure. An unbound optional role
expands to `[]`, and a whole `${role:<id>}` or `${device:<id>}` that is
unbound drops the key or list item that holds it, so the card can tell "not
in this home" from an empty value. A placed card keeps the empty string its
recipes were written against.

`${roles:<id>}` stands for a list, so it is a whole value only, and only in
`dashboard.views`: the loader refuses it embedded in a string or in a placed
card, and refuses any placeholder naming a role or input the manifest does
not declare. A dashboard recipe cannot use `binding_mode: group`: rebind
rewrites only the package's groups, and the dashboard would keep showing the
devices it was written for.

It has no package.

## Slices (integration)

**1. Packers Fan**

1. **Marketplace integrations** (built): `marketplace:` on an integration
   prereq; the three states on the wizard's integration row
   (`recipes/marketplace.py`, `panel/recipe-marketplace.js`);
   `recipes/marketplace_download` and `recipes/restart` (through
   `restart_manager`, config checked first); `marketplace_installed` on the
   record.
2. **`assets:`** (built, `recipes/assets.py`): files or directories copied
   from the bundle into `selora_ai_resources/<slug>/<version>/`, before the
   package is written; `resource: module | css` entries registered with
   Lovelace. An update registers the new version's URLs and drops the old
   directory; uninstall removes `<slug>/`. Not through
   `resources.async_remove_resource`, which deletes by basename at the root.
3. **A whole dashboard, `dashboard` with `views`** (built, `recipes/owned_dashboard.py`): created through
   `async_create_dashboard`, the whole document written on install, update
   and Reconfigure, the hash of what was written on the record
   (`async_dashboard_edited` tells an edited one; the wizard does not warn
   yet). A `url_path` taken by a dashboard the recipe does not own halts at
   validate. A write failure still records the install, so uninstall can
   clean it up.
4. **Fixture** (built): `tests/recipe_fixtures/packers-fan` with a stub card;
   `tests/test_recipes_owned_dashboard.py` against a real Lovelace.

`auto_setup` sends each step of a multi-step flow only the fields that step
asks for (`ws.step_input`): Home Assistant refuses a step's input carrying
the other steps' answers, which Team Tracker's sport → league → team flow hit
on its first step.

**2. Selora Signature**

1. **Role kinds** (built) `scene`, `weather`, `alarm_control_panel`
   (`_VALID_KINDS`), with their icons in the wizard.
2. **A recipe may have no package** (built). A recipe that creates a whole
   dashboard may omit `package_files`. When its package renders empty, the
   pipeline writes none and removes the one an earlier version wrote. A
   core reload restarts every automation and script in the home, so it runs
   only when a package changed, or when the last install's record still has
   one (a retry after a failed reload). The record's `package_path` is
   empty, and the wizard leaves out its "Where" row. Slugs differing by `-`
   and `_` share a package file, so a package goes only when the record
   says the recipe wrote it or its header names the recipe.
3. **`${roles:<id>}` placeholders** (built): `PLACEHOLDER_RE` in
   `recipes/manifest.py`, substituted by `recipes/dashboard.py`, items built
   by `owned_dashboard.entity_items_for_bindings`.
4. **Fixture** (built): `tests/recipe_fixtures/home-panel`, shaped like
   Signature; `tests/test_recipes_dashboard_lists.py`.

**3. Later**

- **Optional Marketplace cards** as a wizard toggle. A card needs no restart,
  only its resource registered. (Full screen no longer needs kiosk-mode:
  `dashboard.uses.fullscreen`.)
- **More from the dashboard helper**: night dimming (Signature's
  `night_start` / `night_end`), and for card code a small `window.selora` API:
  confirmation before lock, alarm and garage commands, Selora's design tokens.
- **Scenes**: `match` from the scene's own config, `description` written from
  its entities (a model only phrases it).
- **"New devices for your dashboard"** suggestions in `recipe_suggestions.py`:
  entities that satisfy a role of an installed dashboard recipe and are neither
  bound nor declined; tapping one opens Reconfigure with them ticked.
- **The wizard at Signature's scale**: about ten roles and dozens of entities,
  so the pickers group by area.

Recipe content (both recipes and their cards) lives in selorahomes.com, never
here.

## Card work (selorahomes.com, with each recipe)

- **Packers**: drop its Google Fonts link (`dashboard.uses.fonts` loads them);
  render from
  `sensor.nfl_green_bay_packers` alone when ESPN or Open-Meteo fails; drop the
  `?v=` from its resource URL (the served directory is versioned).
- **Signature**: start from the copy adapted for Dev X86 (scene highlight only
  when states match, confirmation before lock, alarm and garage commands, no
  demo alarm code), reviewed, since one agent session wrote it. Its `TABS` is a
  fixed list, so a home without cameras still gets a Cameras tab: tabs and house
  tiles must follow which lists are non-empty. Drop its `selora-fullscreen.js`
  and its fonts folder (the dashboard helper does both), and the hand-written
  `?v=` stamps on its imports.
