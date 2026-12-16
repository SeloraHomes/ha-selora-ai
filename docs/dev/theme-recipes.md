# Theme recipes

A recipe can install a Home Assistant theme: the theme rides in the recipe's
package, its pictures are assets. It needs no roles and no dashboard, and
gets the catalog, updates and uninstall of every recipe.

## Rules

- **The theme is a package's `frontend: themes:`.** Home Assistant merges
  packages into the config it reads themes from, and the recipe reload's
  `homeassistant.reload_all` also runs `frontend.reload_themes`, so a theme
  appears on install and goes on uninstall without a restart. Replacing
  `reload_all` with per-domain reloads would break that silently;
  `tests/test_recipes_themes.py` guards it.
- **`frontend:` takes `themes` and nothing else.** The same key takes
  `extra_module_url` and `extra_js_url_es5`, JavaScript every page loads.
  A recipe ships JavaScript as an asset, where it is visible in the
  manifest, never through its package.
- **Each theme passes Home Assistant's theme rules at render.** Home
  Assistant checks the whole config before reloading themes: one malformed
  theme leaves every theme, the user's included, on its previous version,
  or is dropped with only a log line, and the install would still read as
  a success. Names become strings, as Home Assistant reads them.
- **The renderer keeps its own copy of those rules.** Core moves its
  frontend internals between modules from one release to the next;
  importing its schema failed the whole integration on a hub running
  another core. A test compares the copy with core's wherever the
  installed core still exposes it.
- **Two templates add themes side by side; the same name twice is
  refused.** A shallow merge let the second template's `themes:` drop the
  first's.
- **A theme name Home Assistant already has is refused before Install.**
  Core merges a package's theme into a same-named one variable by variable
  and stops at the first both define: the user's theme changes, the
  recipe's never appears, and the install read as done. The check runs on
  preview and install (`theme_taken`), against the themes loaded and those
  of the configuration the install will reload; the themes the recipe's own
  package already holds are its to replace.
- **Pictures are assets, addressed by version.** The template builds the URL
  from `slug` and `version`
  (`/selora_ai_resources/{{ slug }}/{{ version }}/…`), so an update moves the
  theme and its pictures together and no browser keeps a cached old one.
  No outside image host: every viewer's browser would fetch from it.
- **The theme's CSS is wrapped in `{% raw %}`.** Frosted-glass themes carry
  card-mod CSS, whose braces Jinja would otherwise read.
- **A theme is chosen by its picture.** The manifest's top-level `preview`
  names a PNG, JPEG or WebP in the bundle (the checks of
  `dashboard.preview`), shown on the overview above what the recipe
  creates. A dashboard recipe keeps its picture under `dashboard`; giving
  both is refused, so there is one place to look.
- **The overview says themes, not `frontend`.** "This recipe creates" counts
  the themes in the package, one per entry in the profile's theme picker
  (a theme's forced light and dark variants count, since the picker lists
  them).
- **No "What you need" rail when nothing is needed.** A heading over an
  empty card read as something failing to load; the overview takes the
  whole width instead.
- **The last step says how to use the theme.** The generic ending (devices
  linked, automations generated) told a theme's installer nothing. The
  install result carries the theme names (`preview.themes`), and
  `recipe-theme-outcome.js` leads the step with where to pick the theme and
  a way to the profile. With exactly one theme it also offers "Use it on
  this device", which fires Home Assistant's own `settheme` event: the same
  per-browser choice the profile's picker makes, so it changes nothing for
  anyone else. A recipe with no roles shows no devices card.
- **The recipe never picks the theme for anyone.** Each person chooses it in
  their profile. Setting it as the default (`frontend.set_theme`) would
  change it for every user of the home.
- **A theme recipe works on core Home Assistant alone.** Hubs ship without
  UIX or card-mod, and recipes cannot install a card plugin (Marketplace
  installs take integrations only, `recipes/marketplace.py`). Core cards
  read `--ha-card-backdrop-filter`, a translucent `--ha-card-background`
  and `--ha-card-box-shadow`, which is enough for frosted cards on
  dashboards; settings pages stay flat. A theme leaning on UIX looked
  broken on a stock hub.
- **One theme with light and dark modes.** UIX and card-mod read a
  theme's CSS from the top level of the theme `card-mod-theme` names, never
  from `modes:`, so a theme built for them ships a copy per mode, and the
  profile's picker lists every copy (Home Assistant cannot hide one).
  Without them, one entry follows the profile's light or dark mode.
