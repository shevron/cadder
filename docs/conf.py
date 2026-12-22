"""Sphinx configuration of cadder's documentation site (``make docs-site``; CONTRIBUTING.md, "Documentation").

The site shows the Markdown files of this folder, which are written to be read on GitHub too, so what only
the site needs is added here and not in them:

* The navigation comes from the index tables: each document linked from the first column of a table in an
  ``index.md`` or ``README.md`` is a page below it.
* A link to a file outside this folder goes to GitHub.

Not to be confused with ``cadder.docs``, which builds the booklet of a project.
"""

import os
import re
from pathlib import Path

from docutils import nodes
from sphinx import addnodes
from sphinx.application import Sphinx

import cadder

DOCS = Path(__file__).resolve().parent
ROOT = DOCS.parent
GITHUB = "https://github.com/shevron/cadder"

project = "cadder"
project_copyright = "2026 Shahar Evron and the cadder contributors"
version = release = cadder.__version__

extensions = ["myst_parser", "sphinx.ext.autodoc"]
root_doc = "index"
exclude_patterns = ["_build"]
smartquotes = False  # it would turn `--` of an option into a dash

myst_heading_anchors = 6  # GitHub's anchors

autodoc_member_order = "bysource"
autodoc_default_options = {"members": True, "show-inheritance": True}
autodoc_typehints_format = "short"
python_use_unqualified_type_names = True
maximum_signature_line_length = 88

html_theme = "furo"
html_title = "cadder"
html_theme_options = {
    "source_repository": f"{GITHUB}/",
    "source_branch": "master",
    "source_directory": "docs/",
}

#: The link that starts a row of an index table
INDEX_ROW = re.compile(r"^\| \[[^\]]+\]\(([^)#:]+)\)", re.MULTILINE)
#: A relative Markdown link: its target, and its anchor if it has one
LINK = re.compile(r"(?<=\]\()(?![a-z]+:|#)([^()\s#]+)(#[^()\s]*)?(?=\))")


def add_navigation(_app: Sphinx, docname: str, source: list[str]) -> None:
    """Add the hidden ``toctree`` of an index page; keep the archived RFCs out of the navigation."""
    if docname.startswith("rfc/archive/"):
        source[0] = f"---\norphan: true\n---\n{source[0]}"
    elif docname.rpartition("/")[2] in ("index", "README"):
        pages = [page for page in INDEX_ROW.findall(source[0]) if not page.startswith("archive/")]
        entries = "\n".join(str(Path(page).with_suffix("")) for page in pages)
        source[0] += f"\n\n```{{toctree}}\n:hidden:\n\n{entries}\n```\n"


def link_to_github(app: Sphinx, docname: str, source: list[str]) -> None:
    """Point the links that leave this folder to the repository on GitHub."""
    folder = Path(app.env.doc2path(docname)).parent

    def replaced(match: re.Match[str]) -> str:
        target = Path(os.path.normpath(folder / match[1]))
        if target.is_relative_to(DOCS):
            return match[0]
        kind = "tree" if target.is_dir() else "blob"
        return f"{GITHUB}/{kind}/master/{target.relative_to(ROOT).as_posix()}{match[2] or ''}"

    source[0] = LINK.sub(replaced, source[0])


def without_reprs(
    _app: Sphinx, _what: str, _name: str, _obj: object, _options: object, signature: str | None, returns: str | None
) -> tuple[str | None, str | None]:
    """Write a default that has no source form (``<factory>``) as ``...``: Sphinx can't parse the signature
    with it, and then neither breaks its lines nor links its types."""
    return signature and re.sub(r"<[^<>]*>", "...", signature), returns


def without_object_base(_app: Sphinx, _domain: str, _objtype: str, content: addnodes.desc_content) -> None:
    """Leave out "Bases: object", which says nothing."""
    for paragraph in list(content.findall(nodes.paragraph)):
        if paragraph.astext() == "Bases: object":
            paragraph.parent.remove(paragraph)


def setup(app: Sphinx) -> None:
    app.connect("object-description-transform", without_object_base)
    app.connect("autodoc-process-signature", without_reprs)
    app.connect("source-read", add_navigation)
    app.connect("source-read", link_to_github)
