"""Booklets (``cadder.docs``): the demo project's, built to HTML and PDF."""

import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("build123d")
pytest.importorskip("sphinx")
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.docs.build import build_docs, printing_environment
from cadder.docs.config import DocsConfig, load_config
from cadder.docs.pictures import expand_braces

BOOKLET = PROJECT.root / "booklet"


@pytest.fixture(scope="module")
def booklet(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The demo project's booklet, built once, warnings being errors."""
    out = tmp_path_factory.mktemp("booklet")
    built = build_docs(PROJECT, out=out, strict=True)
    assert built == [out / "index.html", out / "demo.pdf"]
    return out


def source(folder: Path, text: str) -> Path:
    """A booklet of one page."""
    folder.mkdir(exist_ok=True)
    (folder / "index.md").write_text(text)
    return folder


def test_the_html_has_the_cover_the_pages_and_a_picture_for_each_request(booklet: Path) -> None:
    html = (booklet / "index.html").read_text()
    assert '<h1 class="cover-title">The slide</h1>' in html and "A sled on a rail" in html
    assert "<h1>What you have</h1>" in html and "<h1>Assemble the slide</h1>" in html  # each file a page
    images = list((booklet / "_images").glob("*.png"))
    assert images and all(image.name in html for image in images)
    assert 'class="arrow"' in html and 'class="letter"' in html  # annotations, as vectors


def test_the_text_takes_its_counts_and_sizes_from_the_model(booklet: Path) -> None:
    text = re.sub(r"<[^>]+>", "", (booklet / "index.html").read_text())
    text = " ".join(text.split())
    assert "The slide is 1 module on a rail" in text
    assert "two ISO 4762 SHCS M3x8 screws are 10 mm apart, the first 5 mm from its rear end" in text
    assert "Set the cover B on the sled A." in text and "Drive the screws C," in text


def test_the_lists_and_tables_are_generated(booklet: Path) -> None:
    html = (booklet / "index.html").read_text()
    for classes in ("cadder-cutlist", "cadder-bom", "cadder-parts-table", "cadder-grid"):
        assert classes in html
    assert html.count('class="cadder-cell') == 3  # one module, the screw and the rail
    assert html.count('class="cadder-step ') == 2
    assert "cadder-hardware-box" in html


def test_the_pdf_is_printed_from_it(booklet: Path) -> None:
    pdf = (booklet / "demo.pdf").read_bytes()
    assert pdf.startswith(b"%PDF") and len(pdf) > 20_000


def test_the_pdf_has_a_page_per_file_and_break_and_none_empty(booklet: Path, tmp_path: Path) -> None:
    command = [sys.executable, "-m", "weasyprint", "--uncompressed-pdf", str(booklet / "index.html")]
    subprocess.run([*command, str(tmp_path / "plain.pdf")], env=printing_environment(), check=True)
    pages = re.findall(rb"/Type /Page\b", (tmp_path / "plain.pdf").read_bytes())
    # the cover, what you have, the tables, the module, two steps and the check
    assert len(pages) == 7


def test_a_picture_that_has_not_changed_is_not_drawn_again(booklet: Path) -> None:
    drawn = {path: path.stat().st_mtime_ns for path in (booklet / ".cache").glob("*.png")}
    build_docs(PROJECT, out=booklet, formats=["html"])
    assert {path: path.stat().st_mtime_ns for path in (booklet / ".cache").glob("*.png")} == drawn


@pytest.mark.parametrize(
    ("directive", "warning"),
    [
        ("```{cadder:render} nothing\n```", "no assembly or part is named 'nothing'"),
        ("```{cadder:render}\n:show: lid\n```", "nothing is named 'lid'"),
        ("```{cadder:render} sled\n:place: gauge on sled.side_left\n```", "is not 'part.handle on instance.handle'"),
        ("```{cadder:render} sled\n:place: gauge.face on sled.side_left\n```", "runs into tab"),
        ("````{cadder:step} lid\n````", "nothing is named 'lid'"),
        ("````{cadder:step} rail\n````", "slide: sled/sled, sled/cover"),  # in no step
        ("````{cadder:step} rail, sled\n````\n\n````{cadder:step} rail\n````", "rail in more than one step"),
        ("```{cadder:module} lid\n```", "has no instance 'lid'"),
        ("```{cadder:detail}\n```", "belongs inside a {cadder:step}"),
        ("{param}`SLIDE.nothing` mm", "there is no parameter 'SLIDE.nothing'"),
        ("{cadder:count}`lid` of them", "nothing is named 'lid'"),
        ("{part}`A`", "belongs inside a {cadder:module}"),
    ],
)
def test_what_a_picture_asks_for_that_cannot_be_is_a_warning_and_with_strict_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], directive: str, warning: str
) -> None:
    pages = source(tmp_path / "pages", f"# Page\n\n{directive}\n")
    build_docs(PROJECT, pages, tmp_path / "out", ["html"])
    assert warning in capsys.readouterr().err
    with pytest.raises(RuntimeError, match="with --strict"):
        build_docs(PROJECT, pages, tmp_path / "out", ["html"], strict=True)


def test_a_project_sets_the_paper_the_colors_and_adds_stylesheets(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.cadder.docs]\ntitle = "Mine"\npaper = "Letter"\ncolors = {arrow = "#ff0000"}\ncss = ["extra.css"]\n'
    )
    (tmp_path / "extra.css").write_text("h1 { font-style: italic }\n")
    pages = source(tmp_path / "booklet", "# Page\n\n```{cadder:render} sled\n:explode: {cover: [0, 0, 20]}\n```\n")
    build_docs(replace(PROJECT, root=tmp_path), pages, tmp_path / "out", ["html"], strict=True)
    html = (tmp_path / "out" / "index.html").read_text()
    assert '<h1 class="cover-title">Mine</h1>' in html and 'fill="#ff0000"' in html
    assert "project-0-extra.css" in html and "width: 187.9mm" in html  # Letter, inside its margins
    assert "size: 215.9mm 279.4mm" in (tmp_path / "out" / "_static" / "booklet-settings.css").read_text()


@pytest.mark.parametrize(
    ("table", "message"),
    [('paper = "A9"', "paper 'A9'"), ('colour = "red"', "has no colour"), ('colors = {link = "#000000"}', "no link")],
)
def test_a_setting_that_does_not_exist_is_an_error(tmp_path: Path, table: str, message: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[tool.cadder.docs]\n{table}\n")
    with pytest.raises(ValueError, match=message):
        load_config(tmp_path)


def test_without_settings_the_defaults_hold(tmp_path: Path) -> None:
    assert load_config(tmp_path) == DocsConfig()


def test_a_folder_without_an_index_is_no_booklet(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"index\.md"):
        build_docs(PROJECT, tmp_path, tmp_path / "out")


def test_braces_name_several() -> None:
    assert expand_braces("panel/slat_{3,4}_{a, b}") == [
        "panel/slat_3_a",
        "panel/slat_3_b",
        "panel/slat_4_a",
        "panel/slat_4_b",
    ]


def test_the_command_builds_the_projects_booklet(booklet: Path, tmp_path: Path) -> None:
    result = CliRunner().invoke(make_app(PROJECT), ["docs", str(BOOKLET), "--format", "html", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "index.html" in result.output and not (tmp_path / "demo.pdf").exists()


def test_pages_say_what_they_cover_and_only_loose_hardware_can_be_listed(tmp_path: Path) -> None:
    pages = source(
        tmp_path / "pages",
        "# Page\n\n````{cadder:step} rail\n:title: Lay the {cadder:size}`rail` rail\n````\n\n"
        "````{cadder:step} sled\n:only: rail, sled\n````\n\n```{cadder:module} sled\n:also: sled\n```\n\n"
        "```{cadder:parts}\n```\n\n```{cadder:hardware}\n:loose:\n```\n",
    )
    build_docs(PROJECT, pages, tmp_path / "out", ["html"], strict=True)
    text = " ".join(re.sub(r"<[^>]+>", "", (tmp_path / "out" / "index.html").read_text()).split())
    assert "Lay the 100 × 10 × 5 rail" in text and "1× Sled" in text
    assert "1× Rail" in text and "2× ISO 4762" not in text.split("1× Sled")[-1]  # the screws are in the sled
