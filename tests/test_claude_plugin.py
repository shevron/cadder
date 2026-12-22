"""The Claude Code plugin (``claude/``): its sub-agents load, only review, and are the ones the docs name."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = sorted((ROOT / "claude" / "agents").glob("*.md"))


def _frontmatter(path: Path) -> dict[str, str]:
    """The ``key: value`` lines between a definition's ``---`` lines."""
    _, head, _ = path.read_text(encoding="utf-8").split("---\n", 2)
    return dict(line.split(": ", 1) for line in head.splitlines())


@pytest.mark.parametrize("path", AGENTS, ids=lambda path: path.stem)
def test_agents_are_valid_and_cannot_edit(path: Path) -> None:
    head = _frontmatter(path)
    assert head["name"] == path.stem
    assert not {"Edit", "Write", "NotebookEdit"} & set(head["tools"].split(", "))  # reviewers (C6, C16)


def test_docs_name_existing_agents() -> None:
    docs = [*ROOT.glob("*.md"), *(ROOT / "docs" / "guide").glob("*.md"), *(ROOT / "claude").rglob("*.md")]
    docs += (ROOT / "src" / "cadder" / "templates").rglob("*.md.tmpl")
    named = {name for doc in docs for name in re.findall(r"`cadder:([a-z-]+)`", doc.read_text(encoding="utf-8"))}
    assert named == {path.stem for path in AGENTS}
