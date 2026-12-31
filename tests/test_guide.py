"""``cadder help``: the guide by topic and section, in a checkout and from a built wheel."""

import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from cadder.guide import GuideError, Topic, find_section, find_topic, guide_text, topics, topics_text

ROOT = Path(__file__).resolve().parents[1]

SAMPLE = Topic(
    "sample",
    "",
    """# Sample

Intro.

## Supports

Text with a [link](#push-and-pull).

### Push and pull

```bash
# no heading
[no link](#supports)
```

## Support reactions

## A foot, held by screws
""",
)


def test_the_topics_are_the_guides():
    names = [topic.name for topic in topics()]
    assert set(names) == {path.stem for path in (ROOT / "docs" / "guide").glob("*.md")} - {"README"}
    assert all(name in topics_text() for name in names)


def test_sections_come_from_the_headings_outside_code():
    assert [(s.level, s.title) for s in SAMPLE.sections] == [
        (1, "Sample"),
        (2, "Supports"),
        (3, "Push and pull"),
        (2, "Support reactions"),
        (2, "A foot, held by screws"),
    ]
    assert [s.title for s in SAMPLE.under(SAMPLE.sections[1])] == ["Push and pull"]


@pytest.mark.parametrize(
    ("wanted", "title"),
    [
        ("SUPPORTS", "Supports"),  # the whole name wins over a part of another's
        ("reactions", "Support reactions"),
        ("push_and", "Push and pull"),
        ("foot held by screws", "A foot, held by screws"),
        ("foot screws", "A foot, held by screws"),
    ],
)
def test_a_section_is_found_by_a_clear_part_of_its_name(wanted, title):
    assert find_section(SAMPLE, wanted).title == title


def test_an_ambiguous_name_lists_what_it_fits_and_an_unknown_one_everything():
    with pytest.raises(GuideError) as ambiguous:
        find_section(SAMPLE, "support")
    assert "Supports" in str(ambiguous.value) and "Support reactions" in str(ambiguous.value)
    assert "Push" not in str(ambiguous.value)
    for unknown in ("hinges", "?"):
        with pytest.raises(GuideError) as error:
            find_section(SAMPLE, unknown)
        assert all(s.title in str(error.value) for s in SAMPLE.sections[1:])
    with pytest.raises(GuideError, match="fem"):
        find_topic(topics(), "nonsense")


def test_how_a_foot_is_held_by_screws_does_not_need_the_whole_file():
    text = guide_text("fem", "foot screws")
    assert "`preload`" in text and "push-only" in text
    assert len(text.splitlines()) < 40
    assert "foot clamped to its base by screws" in guide_text("fem", "supports").lower()  # named where one looks


def test_links_say_where_to_look():
    whole = "\n".join(guide_text(topic.name, everything=True) for topic in topics())
    prose = re.sub(r"^```.*?^```$", "", whole, flags=re.MULTILINE | re.DOTALL)
    assert not re.search(r"\]\((?!https?:)", prose)
    commands = re.findall(r"\(`cadder help (\S+) ?([^`]*)`\)", prose)
    assert commands
    for topic, section in commands:
        assert guide_text(topic, section)
    assert "github.com/shevron/cadder/blob/master/docs/design/fem.md#" in whole


def _help(*args: str, cwd: Path, pythonpath: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": pythonpath}
    command = [sys.executable, "-m", "cadder", "help", *args]
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)


def test_the_command_needs_no_project(tmp_path):
    shown = _help("FEM", "pull", "at", "the", "supports", cwd=tmp_path)
    assert shown.returncode == 0 and shown.stdout.startswith("### Pull at the supports")
    assert "fem" in _help(cwd=tmp_path).stdout
    unknown = _help("fem", "nonsense", cwd=tmp_path)
    assert unknown.returncode == 1 and not unknown.stdout and "Supports" in unknown.stderr


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build the wheel")
def test_a_built_wheel_has_the_guide(tmp_path):
    """The wheel's own code, away from the checkout, prints the same text."""
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(tmp_path), str(ROOT)], check=True, capture_output=True)
    (wheel,) = tmp_path.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        archive.extractall(tmp_path / "installed")
    assert {"cadder/_guide/fem.md", "cadder/templates/project/AGENTS.md.tmpl", "cpsk_core/__init__.py"} <= set(names)
    installed = str(tmp_path / "installed")
    code = "import cadder.guide as g; print(g.PACKAGED.is_dir(), g.CHECKOUT.exists(), g.__file__)"
    where = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": installed},
        capture_output=True,
        text=True,
    )
    assert where.stdout.startswith(f"True False {installed}"), where.stderr
    shown = _help("fem", "supports", cwd=tmp_path, pythonpath=installed)
    assert shown.stdout == guide_text("fem", "supports") + "\n"
