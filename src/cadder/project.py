"""A cadder project: where its parts, assemblies, checks and files are.

A project module defines one :class:`Project` (``PROJECT``) and names it in its
``pyproject.toml``::

    [tool.cadder]
    project = "mypackage.project:PROJECT"

The registries are functions, or ``"module:ATTRIBUTE"`` strings imported on first use, so that
listing commands and help don't build any geometry, and so that subprocesses (renders, the
design diff, FEM exports) can import the project by its ``spec`` alone.
"""

import importlib
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, overload

from cadder.checks import run_design_checks

if TYPE_CHECKING:
    import typer

    from cadder.assembly import Assembly, AssemblyCheck, AssemblyNode, BondedCheck
    from cadder.cutplan import CuttingRules, StockSpec
    from cadder.drilling import DrilledBoard
    from cadder.freecad.model import FreeCadAssembly
    from cadder.ledger import IpnLedger
    from cadder.part import MaterialPart, Part


class _Registry[T]:
    """A :class:`Project` field that holds a registry: a function that returns it, or the
    ``"module:ATTRIBUTE"`` that holds it, imported on first use. Either way the field reads as
    the function."""

    def __init__(self, default: Callable[[], Mapping[str, T]] | None = None) -> None:
        self.default = default

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name
        self.attribute = f"_{name}"

    @overload
    def __get__(self, instance: None, owner: type) -> Self: ...
    @overload
    def __get__(self, instance: object, owner: type) -> Callable[[], Mapping[str, T]]: ...
    def __get__(self, instance: object | None, owner: type) -> Callable[[], Mapping[str, T]] | Self:
        if instance is None:
            return self
        registry: Callable[[], Mapping[str, T]] = getattr(instance, self.attribute)
        return registry

    def __set__(self, instance: object, value: Callable[[], Mapping[str, T]] | str) -> None:
        # left out, the field's value is its default: the descriptor itself
        if value is self:  # type: ignore[comparison-overlap]
            if self.default is None:
                raise TypeError(f"{type(instance).__name__} needs {self.name}")
            value = self.default
        object.__setattr__(instance, self.attribute, partial(_import, value) if isinstance(value, str) else value)


def _import(spec: str) -> Any:
    """The object named by ``"package.module:ATTRIBUTE"``."""
    module_name, _, attribute = spec.partition(":")
    if not attribute:
        raise ValueError(f"{spec!r}: expected 'module:ATTRIBUTE'")
    return getattr(importlib.import_module(module_name), attribute)


#: Where each kind of output goes by default, relative to the project's root
DEFAULT_OUTPUTS: Mapping[str, str] = {
    "stl": "stl",
    "plates": "plates",
    "cutlist": "cutlist",
    "cutplan": "cutplan",
    "bom": "bom",
    "renders": "renders",
    "fem": "fem/results",
    "freecad": "freecad",
    "step": "step",
    "export": "export",
    "drilling": "drawings",
    "build": "build",
    "docs": "build/docs",
}


@dataclass(frozen=True, kw_only=True)
class Project:
    """Everything cadder's commands need to know about a project.

    A configuration, so a dataclass: a project declares itself in these fields, and the methods
    only look things up in them and run the checks they name."""

    name: str
    #: ``"package.module:ATTRIBUTE"`` of this object, for subprocesses
    spec: str
    #: repository root: outputs and the files below are relative to it
    root: Path
    #: source folders that hold the project's packages (put on ``sys.path`` by subprocesses that
    #: build another revision), relative to ``root``
    source_dirs: tuple[str, ...] = ("src",)
    #: the registries: name -> object (a function, or a ``"module:ATTRIBUTE"`` string)
    parts: _Registry[Part] = _Registry()
    assemblies: _Registry[Assembly] = _Registry(dict)
    #: the registered assembly that is the whole project: it holds the others as sub-assemblies,
    #: so its tree is the project's (``bom`` lists it; the studio shows it as a tree)
    root_assembly: str | None = None
    assembly_checks: _Registry[AssemblyCheck] = _Registry(dict)
    #: FEM checks of several parts glued together, in one model (name -> BondedCheck)
    bonded_checks: _Registry[BondedCheck] = _Registry(dict)
    #: FreeCAD assemblies with rigid bodies and joints (the ``freecad`` command)
    freecad_assemblies: _Registry[FreeCadAssembly] = _Registry(dict)
    #: boards with drilling templates (the ``drilling`` command; ``all`` writes them too)
    drilled_boards: _Registry[DrilledBoard] = _Registry(dict)
    #: what stock is sold in, by the name the cut list gives it (``"Plywood 18 mm"``, or with
    #: its material ``"Square tube 20×20×2 (S235)"``): ``SheetSpec`` and ``BarSpec`` (``cutplan``)
    stock: _Registry[StockSpec] = _Registry(dict)
    #: the inventory file of leftover stock (:mod:`cadder.cutplan.inventory`), relative to ``root``: cut
    #: plans use it before they buy, and ``cutplan --update-inventory`` records the offcuts they keep
    inventory: str | None = None
    #: how the workshop cuts sheets (the longest cut its saw can make, the layout it prefers): what
    #: ``cutplan`` goes by, unless it is asked otherwise
    cutting: CuttingRules | None = None
    #: design rules as ``(ok, message)`` pairs (``check`` and every export run them first)
    design_checks: Callable[[], Iterable[tuple[bool, str]]] | None = None
    #: key numbers printed by ``check``
    report: Callable[[], str] | None = None
    #: adds project-specific commands to the CLI
    commands: Callable[[typer.Typer], None] | None = None
    #: extra outputs written by ``all`` after the STLs (e.g. drawings); each returns its paths
    all_steps: tuple[Callable[[], object], ...] = ()
    #: the module whose diff the design diff shows next to changed parts, relative to ``root``
    params_file: str | None = None
    #: FEM verdicts file, relative to ``root``
    verdicts_file: str = "fem/verdicts.toml"
    #: the project's own notes by topic (``{"fem": "docs/fem.md", "design": "docs/design-brief.md"}``),
    #: relative to ``root``: shown with a part's data (``part --json``) so the FEM and design review
    #: sub-agents find them
    notes: Mapping[str, str] = field(default_factory=dict)
    #: the printer's bed (x, y in mm): the default for laying out print plates
    print_bed_mm: tuple[float, float] = (220, 220)
    #: the printer's largest print height (mm; None: not checked): taller parts fit no plate
    print_height_mm: float | None = None
    #: ``("module:PARTS", "module:ASSEMBLIES")`` registries tried, in order, when the design
    #: diff builds a revision from before this project used cadder (dicts of build functions)
    legacy_specs: tuple[tuple[str, str], ...] = ()
    #: the IPN ledger file (:mod:`cadder.ledger`), relative to ``root``: sequential part numbers
    #: (``CUST-PRN-0007``) for the project's own parts; ``None``: their IPNs come from their names
    ipn_ledger: str | None = None
    #: output folders by kind, relative to ``root``; a project changes some with
    #: ``outputs={**DEFAULT_OUTPUTS, "drilling": "docs"}``
    outputs: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_OUTPUTS))

    def path(self, output: str) -> Path:
        """Folder of an output kind (a key of :data:`DEFAULT_OUTPUTS`)."""
        return self.root / self.outputs.get(output, DEFAULT_OUTPUTS[output])

    def inventory_path(self) -> Path | None:
        """The inventory file of leftovers, if the project keeps one."""
        return None if self.inventory is None else self.root / self.inventory

    def ledger_path(self) -> Path | None:
        """The IPN ledger file, if the project keeps one."""
        return None if self.ipn_ledger is None else self.root / self.ipn_ledger

    def ledger(self) -> IpnLedger | None:
        """The IPN ledger as it is in its file (``None``: the project keeps none)."""
        from cadder.ledger import IpnLedger  # noqa: PLC0415 - loads OpenCASCADE (0.5 s)

        path = self.ledger_path()
        return None if path is None else IpnLedger.load(path)

    def top_assembly(self) -> Assembly:
        """The project's top-level assembly (:attr:`root_assembly`)."""
        if self.root_assembly is None:
            raise LookupError(f"project {self.name} has no root_assembly: name the assembly that is the whole project")
        found = self.assemblies().get(self.root_assembly)
        if found is None:
            raise LookupError(f"root_assembly {self.root_assembly!r} is not a registered assembly")
        return found

    def assembly_tree(self) -> AssemblyNode:
        """The root assembly and its sub-assemblies as a tree (at default parameters)."""
        return self.top_assembly().tree()

    def assembly_trees(self) -> list[AssemblyNode]:
        """The trees (at default parameters) of the registered assemblies that no other one holds
        as a sub-assembly: :attr:`root_assembly`'s first, then in registration order. Each
        assembly is built at most once."""
        assemblies = self.assemblies()
        order = sorted(assemblies, key=lambda name: name != self.root_assembly)
        trees: dict[str, AssemblyNode] = {}
        held: set[str] = set()
        for name in order:
            if name in held:
                continue
            trees[name] = assemblies[name].tree()
            held.update(node.assembly.name for node in trees[name].walk() if node.path)
        return [tree for name, tree in trees.items() if name not in held]

    @property
    def verdicts(self) -> Path:
        """The FEM verdicts file."""
        return self.root / self.verdicts_file

    def check_design(self) -> None:
        """Run the design rules and the assemblies' checks; raise
        :class:`cadder.checks.DesignError` on a failure."""
        rules = list(self.design_checks()) if self.design_checks is not None else []
        problems = [*self.assembly_problems(), *self.ledger_problems()]
        run_design_checks([*rules, *((False, problem) for problem in problems)])

    def ledger_problems(self) -> list[str]:
        """What is wrong with the IPN ledger: a registered part of the project without a number."""
        ledger = self.ledger()
        return [] if ledger is None else ledger.problems(self.parts().values())

    def assembly_problems(self) -> list[str]:
        """What the assemblies' checks find at their default parameters: handles of check
        connections that don't line up, joints and parameters out of their limits, printed
        instances that are not registered parts, parts placed as their mirror image."""
        from cadder.assembly import handedness_problems, registration_problems  # noqa: PLC0415 - loads OpenCASCADE (0.5 s)

        parts = self.parts()
        problems = []
        for name, assembly in self.assemblies().items():
            model = assembly.model()
            found = (*model.problems(), *registration_problems(model, parts), *handedness_problems(model))
            problems += [f"assembly {name}: {p}" for p in found]
        return problems

    def material_parts(self) -> dict[str, MaterialPart]:
        """The parts with a material (the ones an FEM check can run on)."""
        from cadder.part import MaterialPart  # noqa: PLC0415 - loads OpenCASCADE (0.5 s)

        return {n: p for n, p in self.parts().items() if isinstance(p, MaterialPart)}


def load_project(spec: str) -> Project:
    """The project object named by ``"package.module:ATTRIBUTE"``."""
    project = _import(spec if ":" in spec else f"{spec}:PROJECT")
    if not isinstance(project, Project):
        raise TypeError(f"{spec} is not a cadder Project")
    return project


def find_spec(start: Path | None = None) -> str | None:
    """``[tool.cadder] project`` of the nearest ``pyproject.toml`` at or above ``start``."""
    folder = (start or Path.cwd()).resolve()
    for candidate in (folder, *folder.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            with pyproject.open("rb") as f:
                spec = tomllib.load(f).get("tool", {}).get("cadder", {}).get("project")
            if spec:
                return str(spec)
    return None
