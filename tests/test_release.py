"""Version numbers that have to match. Releases are made by hand."""

from __future__ import annotations

import json
from pathlib import Path
import re

MANIFEST = Path("custom_components/nibe_gm/manifest.json")


def test_changelog_begins_with_the_version_of_the_manifest() -> None:
    """Every version has a section, the newest at the top and none twice."""
    version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")
    versions = re.findall(r"^## (\d+\.\d+\.\d+)", changelog, re.MULTILINE)
    assert versions[0] == version
    numbers = [tuple(map(int, item.split("."))) for item in versions]
    assert numbers == sorted(set(numbers), reverse=True)


def test_oldest_home_assistant_is_the_one_that_is_tested() -> None:
    """The version in hacs.json is the one of the job "tests-oldest"."""
    oldest = json.loads(Path("hacs.json").read_text(encoding="utf-8"))["homeassistant"]
    pinned = Path("requirements_test_oldest.txt").read_text(encoding="utf-8")
    assert re.findall(r"^pytest-homeassistant\S*==(\S+)", pinned, re.MULTILINE) == [
        oldest
    ]
