"""Where the bundled fonts live and the URL they are served at.

The panel loads ``fonts.css`` from Home Assistant itself rather than from
Google, so opening it makes no third-party request and keeps its font offline,
with or without a Selora hub. The panel resolves the stylesheet relative to
its own module URL, so the static path is the only thing the integration has
to provide.

A recipe's dashboard names the fonts it needs (``DASHBOARD_FONTS``) and the
dashboard helper adds ``<id>.css`` to the page while it is open: the
integration creates and removes that dashboard, so its fonts belong here. A
dashboard the integration does not own (Residence) gets its fonts from Selora
OS, so it keeps them when this integration is removed.
"""

from __future__ import annotations

from pathlib import Path

from .const import DOMAIN

FONTS_DIR = Path(__file__).parent / "frontend" / "fonts"
FONTS_URL_BASE = f"/api/{DOMAIN}/fonts"

# The ids a recipe may list in ``dashboard.uses.fonts``: each has an
# ``<id>.css`` in FONTS_DIR (``tests/test_recipes_owned_dashboard.py`` checks it).
DASHBOARD_FONTS: frozenset[str] = frozenset({"inter", "barlow-condensed", "bebas-neue"})
