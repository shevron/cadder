"""The Sphinx extension: cadder's directives and roles, the drawing of their pictures, and the
check that the steps add every part once.

A picture directive leaves a placeholder that holds a request. When every file has been read,
all pictures are drawn (:func:`cadder.docs.pictures.draw_pictures`), and writing the page puts
each one in its place.
"""

import shutil
from collections.abc import Set
from html import escape
from pathlib import Path
from typing import ClassVar

from docutils import nodes
from sphinx.application import Sphinx
from sphinx.domains import Domain
from sphinx.environment import BuildEnvironment
from sphinx.util import logging
from sphinx.writers.html5 import HTML5Translator

from cadder.docs.config import DocsConfig
from cadder.docs.directives import DIRECTIVES, PictureNode
from cadder.docs.model import Models, part_paths, units
from cadder.docs.pictures import IMAGE, Drawn, PictureRequest, draw_pictures
from cadder.docs.roles import count_role, handle_role, parameter_role, part_role, size_role, volume_role
from cadder.project import load_project

logger = logging.getLogger(__name__)

#: How many parts a warning about the steps names
NAMED = 8


class CadderDomain(Domain):
    """The ``{cadder:...}`` directives and roles."""

    name = "cadder"
    label = "cadder"
    directives: ClassVar = DIRECTIVES
    roles: ClassVar = {"count": count_role(), "size": size_role(), "volume": volume_role()}

    def merge_domaindata(self, docnames: Set[str], otherdata: dict[str, object]) -> None:
        """The domain keeps no data: pictures are found in the documents themselves."""


def _start(app: Sphinx) -> None:
    app.config.cadder_models = Models(load_project(app.config.cadder_project))


def _draw(app: Sphinx, env: BuildEnvironment) -> list[str]:
    """Draw every picture the files ask for, and report what is wrong with them."""
    found: list[tuple[str, PictureNode]] = [
        (name, node) for name in sorted(env.found_docs) for node in env.get_doctree(name).findall(PictureNode)
    ]
    models: Models = app.config.cadder_models
    results = draw_pictures(models.project, [node["request"] for _, node in found], Path(app.config.cadder_cache))
    for name, node in found:
        for warning in results[node["request"]][1]:
            logger.warning(warning, location=(name, node.line), type="cadder")
    env.cadder_pictures = {request: drawn for request, (drawn, _) in results.items()}  # type: ignore[attr-defined]
    return []


def _check_steps(app: Sphinx, env: BuildEnvironment) -> list[str]:
    """Every part of an assembly that has steps is added by one of them, and by no more."""
    models: Models = app.config.cadder_models
    steps: dict[str | None, list[tuple[str, ...]]] = {}
    for name in sorted(env.found_docs):
        for assembly, new, _ in env.metadata[name].get("cadder_steps", []):
            steps.setdefault(assembly, []).append(new)
    for assembly, added in steps.items():
        model = models.assembly(assembly)
        paths = part_paths(model)
        times = dict.fromkeys(paths, 0)
        for new in added:
            named = units(paths, new)
            for path in paths:
                times[path] += any(path == unit or path.startswith(unit + "/") for unit in named)
        for wrong, what in (
            ([p for p, count in times.items() if count == 0], "in no step"),
            ([p for p, count in times.items() if count > 1], "in more than one step"),
        ):
            if wrong:
                more = f" and {len(wrong) - NAMED} more" if len(wrong) > NAMED else ""
                message = f"{model.assembly.name}: {', '.join(wrong[:NAMED])}{more} {what}"
                logger.warning(message, type="cadder")
    return []


def _visit_picture(translator: HTML5Translator, node: PictureNode) -> None:
    """Put the picture's HTML in its place: the SVG with its annotations, or else the image."""
    request: PictureRequest = node["request"]
    drawn: Drawn | None = translator.builder.env.cadder_pictures[request]  # type: ignore[attr-defined]
    if drawn is not None:
        images = Path(translator.builder.outdir) / "_images"
        images.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(drawn.png, images / drawn.png.name)
        href = f"_images/{drawn.png.name}"
        place = f"width: {request.width:g}mm; height: {request.height:g}mm"
        if drawn.svg is None:
            html = f'<img class="cadder-picture" src="{href}" alt="{escape(request.target or "")}" style="{place}">'
        else:
            html = drawn.svg.replace(IMAGE, href).replace("<svg ", f'<svg class="cadder-picture" style="{place}" ', 1)
        translator.body.append(html + "\n")
    raise nodes.SkipNode


def setup(app: Sphinx) -> dict[str, object]:
    """Register the directives and roles (called by ``cadder.docs``'s ``setup``)."""
    app.add_config_value("cadder_project", "", "env", types=(str,))
    app.add_config_value("cadder_cache", "", "env", types=(str,))
    app.add_config_value("cadder_docs", DocsConfig(), "env", types=(DocsConfig,))
    app.add_config_value("cadder_models", None, "", types=(Models, type(None)))
    app.add_node(PictureNode, html=(_visit_picture, None))
    app.add_domain(CadderDomain)
    app.add_role("param", parameter_role())
    app.add_role("handle", handle_role())
    app.add_role("part", part_role())
    app.connect("builder-inited", _start)
    app.connect("env-updated", _draw)
    app.connect("env-updated", _check_steps)
    return {"parallel_read_safe": False, "parallel_write_safe": False}
