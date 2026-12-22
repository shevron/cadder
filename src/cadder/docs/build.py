"""Building a booklet: Sphinx for the HTML (one page), WeasyPrint for the PDF."""

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from cadder.docs.config import DocsConfig, load_config
from cadder.project import Project, load_project

if TYPE_CHECKING:
    from sphinx.application import Sphinx

FORMATS = ("html", "pdf")
THEME = Path(__file__).parent / "theme"
#: Where Homebrew puts Pango, which dyld doesn't search
_HOMEBREW_LIB = "/opt/homebrew/lib"


def build_docs(
    project: Project,
    source: Path | None = None,
    out: Path | None = None,
    formats: Sequence[str] = FORMATS,
    strict: bool = False,
) -> list[Path]:
    """Build the booklet in ``source`` (default: ``[tool.cadder.docs] source``, ``booklet/``)
    into ``out`` (default: ``build/docs/``): ``index.html`` with its images, and
    ``<project>.pdf``. Returns what was built.

    Warnings (a name that isn't there, a placed part that no longer fits) are printed; with
    ``strict`` they are an error.
    """
    settings = load_config(project.root)
    source = source or project.root / settings.source
    out = out or project.path("docs")
    if not (source / "index.md").is_file():
        raise FileNotFoundError(f"no booklet: {source / 'index.md'} is missing")
    if unknown := set(formats) - set(FORMATS):
        raise ValueError(f"no format {', '.join(sorted(unknown))} (they are {', '.join(FORMATS)})")
    warnings = _build_html(project, settings, source, out)
    if warnings:
        print(warnings, end="", file=sys.stderr)
        if strict:
            raise RuntimeError(f"the booklet has {len(warnings.splitlines())} warning(s): an error with --strict")
    html = out / "index.html"
    built = [html] if "html" in formats else []
    if "pdf" in formats:
        pdf = out / f"{project.name}.pdf"
        _write_pdf(html, pdf)
        built.append(pdf)
    return built


def _build_html(project: Project, settings: DocsConfig, source: Path, out: Path) -> str:
    """Run Sphinx, with no ``conf.py``: returns its warnings."""
    if importlib.util.find_spec("sphinx") is None:
        raise RuntimeError("cadder docs needs the docs extra: add cadder[docs] to the project's dependencies")
    with tempfile.TemporaryDirectory() as scratch:
        return _run_sphinx(project, settings, source, out, Path(scratch))


def _run_sphinx(project: Project, settings: DocsConfig, source: Path, out: Path, scratch: Path) -> str:
    """Sphinx on ``source``, with its doctrees and static files in ``scratch``."""
    from sphinx.application import Sphinx  # noqa: PLC0415 - needs the docs extra
    from sphinx.util.docutils import docutils_namespace, patch_docutils  # noqa: PLC0415 - needs the docs extra

    static = scratch / "static"
    static.mkdir()
    stylesheets = ["booklet-settings.css"]
    (static / stylesheets[0]).write_text(_settings_css(project, settings))
    for index, name in enumerate(settings.css):
        stylesheets.append(f"project-{index}-{Path(name).name}")
        shutil.copyfile(project.root / name, static / stylesheets[-1])
    warnings = io.StringIO()
    overrides = {
        "extensions": ["myst_parser", "cadder.docs"],
        "myst_enable_extensions": ["colon_fence"],
        "html_theme": "theme",
        "html_theme_path": [str(THEME.parent)],
        "html_static_path": [str(static)],
        "html_css_files": stylesheets,
        "html_permalinks": False,
        "cadder_project": project.spec,
        "cadder_cache": str(out / ".cache"),
        "cadder_docs": settings,
    }
    with patch_docutils(), docutils_namespace():
        app = Sphinx(
            source,
            None,
            out,
            scratch / "doctrees",
            "singlehtml",
            confoverrides=overrides,
            status=None,
            warning=warnings,
            freshenv=True,
        )
        app.connect("html-page-context", _cover)
        app.build()
    return warnings.getvalue()


def _cover(app: Sphinx, page: str, template: str, context: dict[str, object], doctree: object) -> None:
    """The title and subtitle of the cover: the front matter's, else the settings', else the
    project's name."""
    settings: DocsConfig = app.config.cadder_docs
    front = app.env.metadata.get(app.config.root_doc, {})
    name = load_project(app.config.cadder_project).name
    context["cover_title"] = front.get("title") or settings.title or name
    context["cover_subtitle"] = front.get("subtitle") or settings.subtitle


def _settings_css(project: Project, settings: DocsConfig) -> str:
    """The paper and the colors, as the stylesheet the theme's one builds on."""
    width, height = settings.page_size
    return (
        f"@page {{ size: {width:g}mm {height:g}mm; margin: {settings.margin:g}mm; }}\n"
        f":root {{ --text: {settings.color('text')}; --accent: {settings.color('accent')}; "
        f"--background: {settings.color('background')}; }}\n"
    )


def printing_environment() -> dict[str, str]:
    """The environment a process that runs WeasyPrint needs: macOS reads where to find Pango when
    a process starts, and dyld doesn't search Homebrew's folder."""
    env = dict(os.environ)
    if sys.platform == "darwin" and Path(_HOMEBREW_LIB).is_dir():
        found = env.get("DYLD_FALLBACK_LIBRARY_PATH")
        env["DYLD_FALLBACK_LIBRARY_PATH"] = f"{found}:{_HOMEBREW_LIB}" if found else _HOMEBREW_LIB
    return env


def _write_pdf(html: Path, pdf: Path) -> None:
    """Print the page with WeasyPrint, in a process of its own."""
    result = subprocess.run(
        [sys.executable, "-m", "weasyprint", str(html), str(pdf)],
        env=printing_environment(),
        capture_output=True,
        text=True,
    )
    if result.returncode:
        hint = " (WeasyPrint needs Pango: brew install pango, or your system's libpango)"
        lines = result.stderr.strip().splitlines()
        raise RuntimeError(f"the PDF failed{hint}: {lines[-1] if lines else result.returncode}")
