# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""scripts/check_versions.py: the gate in front of a release tag."""

import json
from pathlib import Path

import pytest

from scripts.check_versions import main

CHANGELOG = """# Changelog

## [1.2.0] - 2026-02-01

### Added

- The new thing

## [1.1.0] - 2026-01-01

- The old thing
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "frontend").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.2.0"\n')
    (tmp_path / "frontend/package.json").write_text(json.dumps({"version": "1.2.0"}))
    (tmp_path / "frontend/package-lock.json").write_text(
        json.dumps({"version": "1.2.0", "packages": {"": {"version": "1.2.0"}}})
    )
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG)
    return tmp_path


def replace_in(path: Path, old: str, new: str) -> None:
    path.write_text(path.read_text().replace(old, new))


def test_accepts_agreeing_versions_with_and_without_a_tag(repo: Path):
    assert main([], repo) == 0
    assert main(["--tag", "v1.2.0"], repo) == 0


@pytest.mark.parametrize(
    "name",
    ["pyproject.toml", "frontend/package.json", "frontend/package-lock.json", "CHANGELOG.md"],
)
def test_rejects_one_file_that_differs(repo: Path, capsys: pytest.CaptureFixture[str], name: str):
    replace_in(repo / name, "1.2.0", "1.3.0")

    assert main([], repo) == 1
    assert f"{name}: 1.3.0" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("lock", "label"),
    [
        ({"version": "1.3.0", "packages": {"": {"version": "1.2.0"}}}, "package-lock.json"),
        (
            {"version": "1.2.0", "packages": {"": {"version": "1.3.0"}}},
            "package-lock.json (root package)",
        ),
    ],
)
def test_checks_both_version_fields_of_the_lockfile(
    repo: Path, capsys: pytest.CaptureFixture[str], lock: dict, label: str
):
    (repo / "frontend/package-lock.json").write_text(json.dumps(lock))

    assert main([], repo) == 1
    output = capsys.readouterr().out
    assert f"{label}: 1.3.0" in output
    assert output.count("1.3.0") == 1


@pytest.mark.parametrize("tag", ["v1.3.0", "1.2.0", "v1.2", "v1.2.0-rc1", "v1.2.0\n"])
def test_rejects_a_tag_that_is_not_this_version(repo: Path, tag: str):
    assert main(["--tag", tag], repo) == 1


def test_rejects_a_changelog_without_a_numbered_section(repo: Path):
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n- Soon\n")

    assert main([], repo) == 1


def test_rejects_an_empty_section(repo: Path):
    (repo / "CHANGELOG.md").write_text("## [1.2.0] - 2026-02-01\n\n## [1.1.0]\n\n- Old\n")

    assert main([], repo) == 1


def test_unreleased_entries_are_fine_on_a_pull_request_but_not_on_a_tag(repo: Path):
    replace_in(repo / "CHANGELOG.md", "# Changelog\n", "# Changelog\n\n## [Unreleased]\n\n- Soon\n")

    assert main([], repo) == 0
    assert main(["--tag", "v1.2.0"], repo) == 1


def test_notes_hold_only_the_section_of_this_version(repo: Path):
    notes = repo / "notes.md"

    assert main(["--tag", "v1.2.0", "--notes", str(notes)], repo) == 0
    assert notes.read_text() == "### Added\n\n- The new thing\n"


SKIPPED = "Never tagged or published on its own; ships as part of 1.2.0."


def test_rejects_a_tag_for_a_version_that_is_never_published(repo: Path):
    replace_in(repo / "CHANGELOG.md", "### Added", f"{SKIPPED}\n\n### Added")

    assert main([], repo) == 0
    assert main(["--tag", "v1.2.0"], repo) == 1


def test_notes_include_the_skipped_versions_right_below(repo: Path):
    skipped = f"## [1.1.5] - 2026-01-15\n\n{SKIPPED}\n\n- The skipped thing\n\n## [1.1.0]"
    replace_in(repo / "CHANGELOG.md", "## [1.1.0]", skipped)
    notes = repo / "notes.md"

    assert main(["--tag", "v1.2.0", "--notes", str(notes)], repo) == 0
    assert notes.read_text() == (
        "### Added\n\n- The new thing\n\n"
        f"## Also new, from 1.1.5\n\n{SKIPPED}\n\n- The skipped thing\n"
    )
