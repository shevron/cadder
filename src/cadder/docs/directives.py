"""cadder's directives. Tables and lists are read from the model as the file is parsed; a
picture is only asked for, with a :class:`PictureNode` that the build fills in."""

from collections.abc import Callable
from typing import Any, ClassVar

import yaml
from docutils import nodes
from docutils.parsers.rst import Directive, directives
from sphinx.util.docutils import SphinxDirective

from cadder.bom import bom
from cadder.docs.config import DocsConfig
from cadder.docs.model import Models, is_hardware, letters, matching, module_kinds, part_paths, signature, under, units
from cadder.docs.pictures import PictureRequest, expand_braces
from cadder.docs.tables import bom_table, cut_table, module_table
from cadder.docs.values import number
from cadder.illustrate import bounds, pieces, select

#: The default heights of pictures' places on the page, mm
HEIGHT = 100.0
STEP_HEIGHT = 130.0
DETAIL_HEIGHT = 70.0
MODULE_HEIGHT = 120.0
#: Pictures side by side in a grid of parts, and of hardware
PART_COLUMNS = 2
HARDWARE_COLUMNS = 3


class PictureNode(nodes.General, nodes.Element):
    """Where a picture goes."""


def session(directive_env: Any) -> Models:
    """The build's models (set by the extension when the build starts)."""
    models: Models = directive_env.config.cadder_models
    return models


def patterns(argument: str | None) -> tuple[str, ...]:
    """Comma-separated patterns, braces expanded."""
    if not argument:
        return ()
    listed, depth, start = [], 0, 0
    for i, char in enumerate(argument + ","):
        depth += (char == "{") - (char == "}")
        if char == "," and depth == 0:
            listed.append(argument[start:i].strip())
            start = i + 1
    return tuple(found for pattern in listed if pattern for found in expand_braces(pattern))


def view(argument: str) -> tuple[float, float, float]:
    """``rx ry rz``."""
    rx, ry, rz = (float(value) for value in argument.split())
    return rx, ry, rz


def explode_option(argument: str) -> tuple[tuple[str, tuple[float, float, float]], ...]:
    """``{pattern: [x, y, z], ...}``"""
    table = yaml.safe_load(argument)
    if not isinstance(table, dict):
        raise ValueError("expected {pattern: [x, y, z], ...}")
    moves = []
    for pattern, vector in table.items():
        x, y, z = (float(value) for value in vector)
        moves += [(found, (x, y, z)) for found in expand_braces(str(pattern))]
    return tuple(moves)


#: The options every picture takes
PICTURE_OPTIONS: dict[str, Callable[[str], Any]] = {
    "view": view,
    "explode": explode_option,
    "focus": patterns,
    "place": directives.unchanged_required,
    "lift": float,
    "width": float,
    "height": float,
    "pad": float,
}


class CadderDirective(SphinxDirective):
    """A directive that reads the model: what it can't find there is a warning, not a crash."""

    def run(self) -> list[nodes.Node]:
        try:
            return self.build()
        except (KeyError, ValueError) as error:
            return [self.state.document.reporter.warning(str(error.args[0]), line=self.lineno)]

    def build(self) -> list[nodes.Node]:
        raise NotImplementedError

    def picture(self, target: str | None, height: float, **asked: Any) -> PictureNode:
        """A placeholder for the picture that the options and ``asked`` describe."""
        settings: DocsConfig = self.config.cadder_docs
        options = {name: value for name, value in self.options.items() if name in PICTURE_OPTIONS} | asked
        width = options.pop("width", settings.text_width)
        height = options.pop("height", height)
        request = PictureRequest(
            target,
            width,
            height,
            arrow=settings.color("arrow"),
            arrow_outline=settings.color("arrow-outline"),
            **options,
        )
        node = PictureNode(request=request)
        self.set_source_info(node)
        return node

    def body(self, classes: str) -> nodes.container:
        """The directive's text, parsed, in a container of ``classes``."""
        node = nodes.container(classes=[classes])
        self.state.nested_parse(self.content, self.content_offset, node)
        return node


class RenderDirective(CadderDirective):
    """``{cadder:render} name``: an assembly or a part from a view."""

    optional_arguments = 1
    option_spec: ClassVar = PICTURE_OPTIONS | {"show": patterns, "ghost": patterns, "print": directives.flag}

    def build(self) -> list[nodes.Node]:
        asked: dict[str, Any] = {name: self.options[name] for name in ("show", "ghost") if name in self.options}
        if "print" in self.options:
            asked["printed"] = True
        return [self.picture(self.arguments[0] if self.arguments else None, HEIGHT, **asked)]


class StepDirective(CadderDirective):
    """``{cadder:step} patterns``: a page that adds those instances to what the file's earlier
    steps have added, pulled out the way they go in, with the hardware they take."""

    required_arguments = 1
    final_argument_whitespace = True
    has_content = True
    option_spec: ClassVar = PICTURE_OPTIONS | {
        "assembly": directives.unchanged_required,
        "title": directives.unchanged_required,
        "only": patterns,
    }

    def build(self) -> list[nodes.Node]:
        models = session(self.env)
        name = self.options.get("assembly")
        model = models.assembly(name)
        new = patterns(self.arguments[0])
        added = matching(model, new)
        before: tuple[str, ...] = tuple(self.env.temp_data.get("cadder_added") or ())
        self.env.temp_data["cadder_added"] = (*before, *new)
        self.env.metadata[self.env.docname].setdefault("cadder_steps", [])
        steps: list[tuple[str | None, tuple[str, ...], int]] = self.env.metadata[self.env.docname]["cadder_steps"]
        steps.append((name, new, self.lineno))

        page = nodes.container(classes=["cadder-step"])
        page += nodes.paragraph(classes=["cadder-step-number"])
        title = nodes.paragraph(classes=["cadder-step-title"])
        if "title" in self.options:
            parsed, _ = self.state.inline_text(self.options["title"], self.lineno)
            title.extend(parsed)
        parts = {placed.path: placed.part for placed in added}
        counted: dict[str, int] = {}
        for unit in units(parts, new):
            of_unit = [part for path, part in parts.items() if under(path, unit)]
            if is_hardware(of_unit):
                for part in of_unit:
                    counted[part.bom_entry().name] = counted.get(part.bom_entry().name, 0) + 1
        if counted:
            box = nodes.bullet_list(classes=["cadder-hardware-box"])
            box.extend(
                nodes.list_item("", nodes.paragraph(text=f"{count}× {what}")) for what, count in counted.items()
            )
            page += box
        if title.children:
            page += title
        step = {"new": new, "before": before, "view": self.options.get("view", (58, 0, 28))}
        only = {"only": self.options["only"]} if "only" in self.options else {}
        page += self.picture(name, STEP_HEIGHT, **step | only)
        outer = self.env.temp_data.get("cadder_step")
        self.env.temp_data["cadder_step"] = name, step
        page += self.body("cadder-step-text")
        self.env.temp_data["cadder_step"] = outer
        return [page]


class DetailDirective(CadderDirective):
    """``{cadder:detail}``, inside a step: a close-up of it."""

    option_spec: ClassVar = PICTURE_OPTIONS | {"only": patterns}

    def build(self) -> list[nodes.Node]:
        step = self.env.temp_data.get("cadder_step")
        if step is None:
            raise ValueError("{cadder:detail} belongs inside a {cadder:step}")
        name, asked = step
        only = {"only": self.options["only"]} if "only" in self.options else {}
        return [
            self.picture(
                name, DETAIL_HEIGHT, **asked | only | {k: self.options[k] for k in ("view",) if k in self.options}
            )
        ]


class ModuleDirective(CadderDirective):
    """``{cadder:module} instance``: a page on making a module: an exploded drawing with letters,
    the parts by letter, and the text (where ``{part}`` names a letter)."""

    required_arguments = 1
    has_content = True
    option_spec: ClassVar = PICTURE_OPTIONS | {
        "assembly": directives.unchanged_required,
        "title": directives.unchanged_required,
        "also": patterns,
    }

    def build(self) -> list[nodes.Node]:
        name = self.options.get("assembly")
        model = session(self.env).assembly(name)
        base = self.arguments[0]
        instance = model.instance(base)
        lettered = letters(model, base)
        page = nodes.container(classes=["cadder-module"])
        kinds = module_kinds(model)
        covered = [base, *units(part_paths(model), self.options.get("also", ()))]
        matching(model, self.options.get("also", ()))
        signatures = {signature(model, path) for path in covered}
        same = [kind for kind in kinds if signature(model, kind.path) in signatures]
        own = instance.name.replace("_", " ").capitalize()
        title = self.options.get("title") or (same[0].name if same else own)
        how_many = f"{sum(kind.count for kind in same)}× " if same else ""
        page += nodes.rubric(text=f"{how_many}{title}", classes=["cadder-module-title"])
        page += self.picture(
            name,
            MODULE_HEIGHT,
            base=base,
            letters=tuple(lettered.items()),
            view=self.options.get("view", (55, 0, 30)),
        )
        page += module_table(model, base)
        outer = self.env.temp_data.get("cadder_letters")
        self.env.temp_data["cadder_letters"] = base, lettered
        page += self.body("cadder-module-text")
        self.env.temp_data["cadder_letters"] = outer
        return [page]


class _GridDirective(CadderDirective):
    """A grid of pictures with what and how many."""

    optional_arguments = 1
    option_spec: ClassVar = {"height": float}
    columns: ClassVar[int]

    def grid(self, name: str | None, cells: list[tuple[str, str, int]]) -> list[nodes.Node]:
        """A cell for each (instance path, label, count)."""
        settings: DocsConfig = self.config.cadder_docs
        width = settings.text_width / self.columns - 8  # room for the cells' borders
        grid = nodes.container(classes=["cadder-grid"])
        for path, label, count in cells:
            cell = nodes.container(classes=["cadder-cell"])
            cell += self.picture(
                name,
                self.options.get("height", 45.0),
                width=width,
                show=(path,),
                view=(55, 0, 30),
            )
            cell += nodes.paragraph("", "", nodes.strong(text=f"{count}× "), nodes.Text(label))
            grid += cell
        return [grid]


class PartsDirective(_GridDirective):
    """``{cadder:parts} [assembly]``: its modules, each pictured, with how many."""

    columns = PART_COLUMNS

    def build(self) -> list[nodes.Node]:
        name = self.arguments[0] if self.arguments else None
        model = session(self.env).assembly(name)
        cells = []
        for kind in module_kinds(model):
            cells.append((kind.path, kind.name, kind.count))
        grid = self.grid(name, cells)
        placed = pieces(model)
        for cell, (path, _, _) in zip(grid[0].children, cells, strict=True):
            assert isinstance(cell, nodes.Element)
            low, high = bounds(select(placed, path))
            width, depth, tall = (float(side) for side in high - low)
            size = " × ".join(number(side, 0) for side in (max(width, depth), min(width, depth), tall))
            cell += nodes.paragraph(text=size, classes=["cadder-size"])
        return grid


class HardwareDirective(_GridDirective):
    """``{cadder:hardware} [assembly]``: its bought parts, each pictured, with how many.
    ``:loose:`` lists only what goes in as the assembly is put together, not what its
    modules already hold."""

    columns = HARDWARE_COLUMNS
    option_spec: ClassVar = {"height": float, "loose": directives.flag}

    def build(self) -> list[nodes.Node]:
        models = session(self.env)
        name = self.arguments[0] if self.arguments else None
        model = models.assembly(name)
        loose = {instance.name for instance in model.instances if instance.model is None}
        cells = []
        for line in bom(model, ledger=models.project.ledger()).lines:
            if not is_hardware([line.part]):
                continue
            paths = [placed.path for placed in model.walk() if placed.part == line.part]
            count = line.count
            if "loose" in self.options:
                paths = [path for path in paths if path in loose]
                count = len(paths)
            if paths:
                cells.append((paths[0], line.info.name, count))
        return self.grid(name, cells)


class CutListDirective(CadderDirective):
    """``{cadder:cutlist} [assembly]``."""

    optional_arguments = 1

    def build(self) -> list[nodes.Node]:
        return [cut_table(session(self.env).assembly(self.arguments[0] if self.arguments else None))]


class BomDirective(CadderDirective):
    """``{cadder:bom} [assembly]``; ``:path:`` of a sub-assembly."""

    optional_arguments = 1
    option_spec: ClassVar = {"path": directives.unchanged_required}

    def build(self) -> list[nodes.Node]:
        models = session(self.env)
        model = models.assembly(self.arguments[0] if self.arguments else None)
        return [bom_table(model, self.options.get("path", ""), models.project.ledger())]


DIRECTIVES: dict[str, type[Directive]] = {
    "render": RenderDirective,
    "step": StepDirective,
    "detail": DetailDirective,
    "module": ModuleDirective,
    "parts": PartsDirective,
    "hardware": HardwareDirective,
    "cutlist": CutListDirective,
    "bom": BomDirective,
}
