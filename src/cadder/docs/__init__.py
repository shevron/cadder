"""Booklets: a project's instructions written in Markdown, built to HTML and PDF (``cadder docs``).

The source is a folder of MyST Markdown (Sphinx) with an ``index.md``; other files are pulled in
by a ``toctree``. Pictures are drawn from the model by ``cadder.illustrate``: the author names
what to show and from where, never a coordinate or a file. Needs the ``docs`` extra, and Pango
for the PDF (WeasyPrint).
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sphinx.application import Sphinx


def setup(app: Sphinx) -> dict[str, object]:
    """The Sphinx extension (``extensions = ["cadder.docs"]``)."""
    from cadder.docs import extension  # noqa: PLC0415 - needs the docs extra

    return extension.setup(app)
