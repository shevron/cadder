"""The documentation: links resolve, indexes and reference are complete, and RFCs follow the
lifecycle in ``docs/rfc/README.md``."""

import re
import subprocess
from datetime import date
from pathlib import Path

import cli_reference
import pytest

from cadder.fem.reasons import KINDS
from cadder.guide import Topic, guide_text, topics

ROOT = Path(__file__).resolve().parents[1]
RFCS = ROOT / "docs" / "rfc"
ARCHIVE = RFCS / "archive"
OPEN_STATES = {"DRAFT", "ACCEPTED", "DEFERRED"}
#: Closed states, with the header row each requires
CLOSED_STATES = {"IMPLEMENTED": "Design", "REJECTED": "Reason", "SUPERSEDED": "Superseded by"}

FENCE = re.compile(r"^(`{3,}|~{3,}).*?^\1[`~]*\s*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(([^()\s]+)\)")


def _documents() -> list[Path]:
    """The repository's Markdown files, new ones included; not the booklet, whose links are Sphinx's."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    paths = [ROOT / name for name in listed.stdout.splitlines() if "/booklet/" not in name]
    return sorted(path for path in paths if path.exists())


def _prose(path: Path) -> str:
    """The text without its code blocks."""
    return FENCE.sub("", path.read_text(encoding="utf-8"))


def _anchors(path: Path) -> set[str]:
    """The anchors GitHub gives the headings."""
    anchors: set[str] = set()
    for heading in re.findall(r"^#{1,6} (.+)$", _prose(path), re.MULTILINE):
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().lower())
        slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-")
        repeats = sum(
            anchor == slug or re.fullmatch(rf"{re.escape(slug)}-\d+", anchor) is not None for anchor in anchors
        )
        anchors.add(f"{slug}-{repeats}" if repeats else slug)
    return anchors


def _header(path: Path) -> dict[str, str]:
    """The rows of the table under an RFC's title."""
    return dict(
        re.findall(r"^\| \*\*(.+?)\*\* \| (.+) \|$", path.read_text(encoding="utf-8").split("\n## ")[0], re.MULTILINE)
    )


def _rfcs() -> list[Path]:
    return sorted(path for path in RFCS.rglob("*.md") if path != RFCS / "README.md")


@pytest.mark.parametrize("path", _documents(), ids=lambda path: str(path.relative_to(ROOT)))
def test_relative_links_resolve(path: Path) -> None:
    broken = []
    for link in LINK.findall(_prose(path)):
        if re.match(r"[a-z]+:", link):
            continue
        name, _, anchor = link.partition("#")
        target = (path.parent / name).resolve() if name else path
        if not target.exists() or (anchor and target.suffix == ".md" and anchor not in _anchors(target)):
            broken.append(link)
    assert not broken


@pytest.mark.parametrize("path", _rfcs(), ids=lambda path: path.stem)
def test_rfc_header_is_complete_and_fits_its_folder(path: Path) -> None:
    header = _header(path)
    state = header["State"].strip("*")
    assert state in (CLOSED_STATES if path.parent == ARCHIVE else OPEN_STATES)
    assert re.fullmatch(r"\d+\.\d+", header["Version"])
    assert header["Version"].startswith("0.") or state != "DRAFT"
    assert date.fromisoformat(header["Created"]) <= date.fromisoformat(header["Updated"])
    required = {**CLOSED_STATES, "DEFERRED": "Reason"}.get(state)
    assert required is None or header.get(required)


def test_rfc_index_lists_every_rfc_with_its_state() -> None:
    index = (RFCS / "README.md").read_text(encoding="utf-8")
    listed = dict(re.findall(r"^\| \[`.+?`\]\((.+?)\) \| ([A-Z]+) \|", index, re.MULTILINE))
    assert listed == {str(path.relative_to(RFCS)): _header(path)["State"].strip("*") for path in _rfcs()}


@pytest.mark.parametrize("name", ["cpsk", "design", "guide", "reference", "reference/api"])
def test_index_lists_every_document(name: str) -> None:
    folder = ROOT / "docs" / name
    listed = set(
        re.findall(r"^\| \[`.+?`\]\((.+?)\)", (folder / "README.md").read_text(encoding="utf-8"), re.MULTILINE)
    )
    documents = {path.name for path in folder.iterdir() if path.suffix in (".md", ".rst")} - {"README.md"}
    folders = {f"{path.parent.name}/README.md" for path in folder.glob("*/README.md")}
    assert listed == documents | folders


@pytest.mark.parametrize(
    "page", sorted((ROOT / "docs" / "reference" / "api").glob("*.rst")), ids=lambda page: page.stem
)
def test_api_page_documents_the_module_it_is_named_after(page: Path) -> None:
    module = f"cadder.{page.stem}"
    assert page.read_text(encoding="utf-8") == f"{module}\n{'=' * len(module)}\n\n.. automodule:: {module}\n"


@pytest.mark.parametrize("topic", topics(), ids=lambda topic: topic.name)
def test_every_section_of_a_guide_can_be_printed(topic: Topic) -> None:
    for section in topic.sections[1:]:
        assert guide_text(topic.name, section.title).startswith(f"{'#' * section.level} {section.title}\n")


def test_what_names_a_section_of_the_guide_finds_one() -> None:
    """The reasons of FEM results, the Claude Code plugin and the template of a project."""
    texts = [*(ROOT / "claude").rglob("*.md"), *(ROOT / "src" / "cadder" / "templates").rglob("*.md.tmpl")]
    named = {kind.guide for kind in KINDS.values()}
    named |= {
        name
        for path in texts
        for name in re.findall(r"`(?:uv run )?cadder help ([a-z][^`A-Z]*)`", path.read_text("utf-8"))
    }
    for name in named:
        topic, _, section = name.partition(" ")
        assert guide_text(topic, section)


def test_the_guide_explains_every_reason() -> None:
    explained = guide_text("fem", "verdict")
    assert [code for code in KINDS if f"`{code}`" not in explained] == []


def test_command_line_reference_is_current() -> None:
    written = (ROOT / "docs" / "reference" / "cli.md").read_text(encoding="utf-8")
    assert written == cli_reference.reference(), "run `make cli-reference`"


def test_reference_lists_every_environment_variable() -> None:
    sources = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "src").rglob("*.py"))
    used = set(re.findall(r"(?<!_)CADDER_[A-Z_]+", sources))
    reference = (ROOT / "docs" / "reference" / "environment.md").read_text(encoding="utf-8")
    assert used - set(re.findall(r"`(CADDER_[A-Z_]+)`", reference)) == set()
