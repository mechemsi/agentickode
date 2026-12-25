# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com
"""Check that every file that states the version states the same one.

Usage: python scripts/check_versions.py [--tag v1.2.3] [--notes FILE]

Without --tag: pyproject.toml, frontend/package.json, frontend/package-lock.json
and the newest numbered CHANGELOG.md section must agree (run on every PR).
With --tag: they must also equal the tag, nothing may be left under
"Unreleased", and the section may not say the version was never published.
--notes writes that changelog section to FILE as release notes, followed by the
never published versions right below it, because they ship with this one.

Standard library only, so CI needs no install step.
"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

SECTION_HEADING = re.compile(r"^## \[(?P<name>[^\]]+)\].*$", re.MULTILINE)
RELEASE_TAG = re.compile(r"v(\d+\.\d+\.\d+)")
CHANGELOG = "CHANGELOG.md"
NEVER_PUBLISHED = "Never tagged or published on its own"


class VersionError(Exception):
    """The files do not describe one releasable version."""


def changelog_sections(text: str) -> list[tuple[str, str]]:
    """Return (name, body) for each "## [name]" section, in file order."""
    headings = list(SECTION_HEADING.finditer(text))
    ends = [heading.start() for heading in headings[1:]] + [len(text)]
    return [
        (heading["name"], text[heading.end() : end].strip())
        for heading, end in zip(headings, ends, strict=True)
    ]


def notes_with_skipped(released: list[tuple[str, str]]) -> str:
    """Return the newest section, plus the never published ones right below it."""
    (_, notes), *older = released
    for name, body in older:
        if not body.startswith(NEVER_PUBLISHED):
            break
        notes += f"\n\n## Also new, from {name}\n\n{body}"
    return notes


def stated_versions(root: Path, newest_section: str) -> dict[str, str]:
    """Return the version each file states, by file name."""
    package = json.loads((root / "frontend/package.json").read_text(encoding="utf-8"))
    lock = json.loads((root / "frontend/package-lock.json").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return {
        "pyproject.toml": pyproject["project"]["version"],
        "frontend/package.json": package["version"],
        "frontend/package-lock.json": lock["version"],
        "frontend/package-lock.json (root package)": lock["packages"][""]["version"],
        CHANGELOG: newest_section,
    }


def check(root: Path, tag: str | None = None) -> tuple[str, str]:
    """Return (version, release notes), or raise VersionError."""
    sections = changelog_sections((root / CHANGELOG).read_text(encoding="utf-8"))
    released = [section for section in sections if section[0].lower() != "unreleased"]
    if not released:
        raise VersionError(f"{CHANGELOG} has no '## [x.y.z]' section")
    newest, notes = released[0]

    versions = stated_versions(root, newest)
    expected = versions["pyproject.toml"]
    if tag is not None:
        match = RELEASE_TAG.fullmatch(tag)
        if match is None:
            raise VersionError(f"tag '{tag}' is not of the form v1.2.3")
        expected = match[1]
        if any(body for name, body in sections if name.lower() == "unreleased"):
            raise VersionError(f"{CHANGELOG} still has entries under 'Unreleased'")
        if notes.startswith(NEVER_PUBLISHED):
            raise VersionError(f"{CHANGELOG} says {newest} is never published on its own")

    if any(version != expected for version in versions.values()):
        found = "\n".join(f"  {name}: {version}" for name, version in versions.items())
        raise VersionError(f"expected {expected} everywhere, found:\n{found}")
    if not notes:
        raise VersionError(f"the {CHANGELOG} section for {newest} is empty")
    return newest, notes_with_skipped(released)


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that all stated versions agree.")
    parser.add_argument("--tag", help="release tag the versions must equal, e.g. v1.2.3")
    parser.add_argument("--notes", type=Path, help="write the changelog section to this file")
    args = parser.parse_args(argv)

    try:
        version, notes = check(root or Path(__file__).resolve().parent.parent, args.tag)
    except VersionError as error:
        print(f"ERROR: {error}")
        return 1
    if args.notes:
        args.notes.write_text(notes + "\n", encoding="utf-8")
    print(f"OK: version {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
