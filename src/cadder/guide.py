"""cadder's guide by topic and section, for the terminal (``cadder help``).

The text is that of ``docs/guide``, its only source: read from there in a checkout, and in an installed cadder from the
copy that the build puts into the wheel (``cadder/_guide``).
"""

import os.path
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from cadder.scaffold import GITHUB

PACKAGED = Path(__file__).resolve().parent / "_guide"
CHECKOUT = Path(__file__).resolve().parents[2] / "docs" / "guide"

#: Where the guide is in the repository, which its links are relative to.
IN_REPOSITORY = "docs/guide"

_FENCE = re.compile(r"^(`{3,}|~{3,}).*?^\1[`~]*[ \t]*$", re.MULTILINE | re.DOTALL)
_HEADING = re.compile(r"^(#{1,6}) (.+)$", re.MULTILINE)
_LINK = re.compile(r"\[([^\]]*)\]\((?![a-z]+:)([^()\s#]*)(?:#([^()\s]*))?\)")
_INDEX_ROW = re.compile(r"^\| \[`.+?`\]\((.+?)\.md\) \| (.+?) \|$", re.MULTILINE)


class GuideError(ValueError):
    """No topic or section has that name, or several do."""


@dataclass(frozen=True)
class Section:
    """A heading of a guide and the text under it, up to the next heading."""

    level: int  #: 1 for the guide's title
    title: str
    text: str

    @property
    def lines(self) -> int:
        """How long its text is."""
        return len(self.text.splitlines())


@dataclass(frozen=True)
class Topic:
    """One guide."""

    name: str  #: its file's name, without ``.md``
    about: str  #: a line on it, from the guide's index
    source: str  #: its Markdown

    @cached_property
    def sections(self) -> list[Section]:
        """Its headings in order, the title first."""
        fenced = [range(*fence.span()) for fence in _FENCE.finditer(self.source)]
        found = [h for h in _HEADING.finditer(self.source) if not any(h.start() in fence for fence in fenced)]
        ends = [h.start() for h in found[1:]] + [len(self.source)]
        return [
            Section(len(h[1]), h[2].strip(), self.source[h.end() : end].strip())
            for h, end in zip(found, ends, strict=True)
        ]

    def under(self, section: Section) -> list[Section]:
        """The sections inside ``section``, at any depth."""
        start = self.sections.index(section) + 1
        inside = []
        for other in self.sections[start:]:
            if other.level <= section.level:
                break
            inside.append(other)
        return inside


def topics() -> list[Topic]:
    """The guides, in the order of their index."""
    folder = PACKAGED if PACKAGED.is_dir() else CHECKOUT
    index = (folder / "README.md").read_text(encoding="utf-8")
    return [
        Topic(name, about, (folder / f"{name}.md").read_text(encoding="utf-8"))
        for name, about in _INDEX_ROW.findall(index)
    ]


def _plain(name: str) -> str:
    """A name as it is matched and typed: lower case, words only."""
    return " ".join(re.findall(r"\w+", re.sub(r"['’`]", "", name.replace("_", " ").lower())))


def _matching(names: Sequence[str], wanted: str) -> list[int]:
    """Which of ``names`` are ``wanted``: the one that is just that, else those that have it from the start of a word,
    else those that have each of its words."""
    plain, query = [_plain(name) for name in names], _plain(wanted)
    if query in plain:
        return [i for i, name in enumerate(plain) if name == query]
    for parts in ([query], query.split()):
        if found := [i for i, name in enumerate(plain) if query and all(f" {part}" in f" {name}" for part in parts)]:
            return found
    return []


def find_topic(all_topics: Sequence[Topic], wanted: str) -> Topic:
    """The topic that ``wanted`` names, or a part of its name does."""
    found = _matching([topic.name for topic in all_topics], wanted)
    if len(found) == 1:
        return all_topics[found[0]]
    candidates = [all_topics[i] for i in found] or all_topics
    problem = f"{wanted!r} fits several topics" if found else f"no topic {wanted!r}"
    raise GuideError(f"{problem}:\n{_topic_rows(candidates)}")


def find_section(topic: Topic, wanted: str) -> Section:
    """The section of ``topic`` that ``wanted`` names, or a part of its name does."""
    sections = topic.sections[1:]
    found = _matching([section.title for section in sections], wanted)
    if len(found) == 1:
        return sections[found[0]]
    candidates = [sections[i] for i in found] or sections
    problem = f"{wanted!r} fits several sections" if found else f"no section {wanted!r}"
    raise GuideError(f"{problem} of {topic.name}:\n{_section_rows(candidates)}")


def _topic_rows(rows: Iterable[Topic]) -> str:
    return "\n".join(f"  {topic.name:<18} {topic.about}" for topic in rows)


def _section_rows(rows: Iterable[Section]) -> str:
    return "\n".join(f"{'  ' * (row.level - 1)}{row.title}{_length(row.lines)}" for row in rows)


def _length(lines: int) -> str:
    """How long a text is, in brackets; nothing for none."""
    return f" ({lines} line{'' if lines == 1 else 's'})" if lines else ""


def _anchors(topic: Topic) -> dict[str, Section]:
    """The sections by the anchor that GitHub gives their headings."""
    return {re.sub(r"[^\w\- ]", "", s.title.lower()).replace(" ", "-"): s for s in topic.sections}


def _command(topic: Topic, section: Section | None = None) -> str:
    return f"cadder help {topic.name}" + (f" {_plain(section.title)}" if section and section.level > 1 else "")


def _link(match: re.Match[str], topic: Topic, others: Sequence[Topic]) -> str:
    """A link in words: the command that prints what it leads to, or the page on GitHub if that is not in the guide."""
    text, file, anchor = match[1], match[2], match[3]
    target = next((t for t in others if f"{t.name}.md" == file), None) if file else topic
    if target is not None:
        return f"{text} (`{_command(target, _anchors(target).get(anchor or ''))}`)"
    if file == "README.md":
        return f"{text} (`cadder help`)"
    path = os.path.normpath(f"{IN_REPOSITORY}/{file}").replace(os.sep, "/")
    return f"{text} ({GITHUB}/blob/master/{path}{f'#{anchor}' if anchor else ''})"


def _readable(text: str, topic: Topic, others: Sequence[Topic]) -> str:
    """``text`` of ``topic`` with its links in words, except in code blocks."""
    out, start = [], 0
    for fence in _FENCE.finditer(text):
        out += [_LINK.sub(lambda m: _link(m, topic, others), text[start : fence.start()]), fence[0]]
        start = fence.end()
    return "".join([*out, _LINK.sub(lambda m: _link(m, topic, others), text[start:])])


def topics_text() -> str:
    """The list of topics, and how to read on."""
    return (
        f"cadder's guide:\n\n{_topic_rows(topics())}\n\n"
        "`cadder help TOPIC` lists a topic's sections, `cadder help TOPIC SECTION` prints one. Part of a name is "
        "enough.\n"
        "`cadder COMMAND --help` shows a command's options."
    )


def guide_text(topic: str, section: str = "", everything: bool = False) -> str:
    """The text of a ``section`` of ``topic``, with the names of the sections inside it; without a section, how the
    guide starts and its sections. With ``everything``, their text too."""
    all_topics = topics()
    chosen = find_topic(all_topics, topic)
    part = find_section(chosen, section) if section else chosen.sections[0]
    inside = chosen.under(part)
    shown = [part, *inside] if everything else [part]
    text = "\n\n".join(
        f"{'#' * s.level} {s.title}" + (f"\n\n{_readable(s.text, chosen, all_topics)}" if s.text else "")
        for s in shown
    )
    if everything or not inside:
        return text
    heading = "Sections in it" if section else "Sections"
    whole = part.lines + sum(s.lines for s in inside)
    return (
        f"{text}\n\n{heading} (`cadder help {chosen.name} SECTION`; `--all` prints everything, {whole} lines):\n"
        f"{_section_rows(inside)}"
    )
