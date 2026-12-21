"""Print the requirements that make the test environment the one a hub runs.

Two parts, both at the exact versions the installed Home Assistant pins:

* The requirements of the core components the tests set up or import, from
  their manifests: unpinned, ``hassil`` / ``home-assistant-intents`` pull a
  build that dropped ``FuzzyConfig``, and ``assist_pipeline`` cannot even be
  imported without what ``tts`` and ``ffmpeg`` need.
* Core's ``package_constraints.txt`` pin for every installed package at
  another version. pip installs core's dependencies' dependencies at their
  newest, while Home Assistant itself installs under those pins: a
  ``habluetooth`` released minutes before a CI run renamed what the test
  plugin's bluetooth fixture patches, and every test errored at setup.

Used by CI, the pre-push hook and CONTRIBUTING.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
from pathlib import Path
import re

COMPONENTS = ("conversation", "assist_pipeline", "tts", "ffmpeg")

# `name==version`, without markers or extras: the only pins replayed exactly.
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;,]+)$")


def _component_requirements() -> list[str]:
    requirements: list[str] = []
    for component in COMPONENTS:
        spec = importlib.util.find_spec(f"homeassistant.components.{component}")
        if spec is None or spec.origin is None:
            continue
        manifest = json.loads((Path(spec.origin).parent / "manifest.json").read_text())
        requirements.extend(manifest.get("requirements", []))
    return requirements


def _drifted_pins() -> list[str]:
    """Core's pins for the installed packages that are at another version."""
    spec = importlib.util.find_spec("homeassistant")
    if spec is None or spec.origin is None:
        return []
    constraints = Path(spec.origin).parent / "package_constraints.txt"
    if not constraints.is_file():
        return []
    pins: list[str] = []
    for line in constraints.read_text().splitlines():
        match = _PIN.match(line.strip())
        if match is None:
            continue
        name, version = match.groups()
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        if installed != version:
            pins.append(f"{name}=={version}")
    return pins


def main() -> None:
    requirements = _component_requirements() + _drifted_pins()
    print(" ".join(dict.fromkeys(requirements)))


if __name__ == "__main__":
    main()
