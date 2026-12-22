"""The demo project: a block printed on a plate cut from sheet, which stands on a tube cut to
length on the floor (reference geometry), an assembly, a FreeCAD assembly, the plate's drilling
template, and the block glued on the plate checked as one (a bonded check)."""

from collections.abc import Iterator
from functools import cache

from cadder.assembly import Assembly, AssemblyBuilder, Bond, BondedCheck, Member
from cadder.cad import cube
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec
from cadder.drilling import DrilledBoard, Hole
from cadder.freecad import Body, Component, FreeCadAssembly, Joint
from cadder.handles import Handle, face_handle, handle
from cadder.hardware import RectTube
from cadder.part import FemSpec, Force, LoadCase, MaterialPart, Part, PartKind, PrintedPart, Support
from cadder.project import Project
from cadder.regions import Box
from demo import slide
from demo.materials import HERE, LIBRARY, PROFILE

#: The block: 20 × 10 × 10, fixed at x = 0, pushed down at x = 20
BLOCK = PrintedPart(
    name="block",
    description="A printed block, loaded as a cantilever",
    builder=lambda: cube([20, 10, 10]),
    handles={
        "bottom": Handle(face_handle([10, 5, 0], (0, 0, -1)), "face"),
        "wall": Handle(face_handle([0, 5, 5], (-1, 0, 0), (0, 1, 0)), "face"),
    },
    build_direction=(0, 0, 1),
    profile=PROFILE,
    material=LIBRARY.material(PROFILE.material),
    fem=FemSpec(
        load_cases=(
            LoadCase(
                "push",
                "pushed down at the free end",
                (Force(Box((19.5, -1, -1), (20.5, 11, 11), facing=(1, 0, 0)), (0, 0, -10)),),
                "test",
            ),
        ),
        supports=(Support("wall", Box((-0.5, -1, -1), (0.5, 11, 11), facing=(-1, 0, 0)), ""),),
    ),
)
#: A steel plate the block sits on, cut from sheet (its stock is measured: 2 mm sheet)
PLATE = MaterialPart(
    name="plate",
    description="A steel plate",
    builder=lambda: cube([40, 20, 2]),
    handles={"top": Handle(face_handle([20, 10, 2], (0, 0, 1)), "face")},
    material=LIBRARY.material("steel"),
    structural=False,
    kind=PartKind.SHEET,
)
#: The tube the plate rests on, cut to length (top at z = 0 where the stack places it)
LEG = RectTube(20, 20, 2, 40, material="S235")
#: The floor under it: there already, not made or bought
FLOOR = Part(
    name="floor",
    description="The floor the stack stands on",
    builder=lambda: cube([60, 40, 5]),
    kind=PartKind.REFERENCE,
)
#: A part with no material yet
TAG = Part(name="tag", description="A printed tag", builder=lambda: cube([5, 5, 1]))

PARTS: dict[str, Part] = {p.name: p for p in (BLOCK, PLATE, TAG, FLOOR)} | slide.PARTS


def _define_stack(asm: AssemblyBuilder) -> None:
    plate = asm.ground(PLATE)
    asm.add(BLOCK).connect("bottom", plate.handle("top"))
    asm.place(LEG, handle([0, 10, -10]))
    asm.place(FLOOR, handle([-10, -10, -25]), color="LightGray")


ASSEMBLIES = {
    "stack": Assembly(name="stack", description="The block on the plate", define=_define_stack),
    "sled": slide.SLED_ASSEMBLY,
    "slide": slide.SLIDE_ASSEMBLY,
}


def _glued_stack() -> BondedCheck:
    """The block glued on the plate, the plate held at one end: placed as the stack places them."""
    stack = ASSEMBLIES["stack"].model()
    return BondedCheck(
        name="glued_stack",
        description="The block glued on the plate, the plate a cantilever",
        members=(Member.placed(stack, "plate"), Member.placed(stack, "block")),
        bonds=(Bond("plate", "block", Box((9, 4, 1.5), (31, 16, 2.5)), "glued over the block's base"),),
        fem=FemSpec(
            load_cases=(
                LoadCase(
                    "press",
                    "pressed on the block's top",
                    (Force(Box((9, 4, 11.5), (31, 16, 12.5)), (0, 0, -20)),),
                    "test",
                ),
            ),
            supports=(Support("end", Box((-0.5, -1, -1), (0.5, 21, 3), facing=(-1, 0, 0)), "the plate's end, held"),),
            default_displacement_limit_mm=None,
        ),
    )


@cache
def _bonded_checks() -> dict[str, BondedCheck]:
    """Built on first use: placing the members solves the stack."""
    return {"glued_stack": _glued_stack()}


def _components() -> list[Component]:
    return [
        Component("plate", PLATE.solid(), "base", (200, 200, 200)),
        Component("block_0", BLOCK.solid().translate([0, 5, 2]), "slider", (255, 140, 0)),
        Component("block_1", BLOCK.solid().translate([20, 5, 2]), "slider", (255, 140, 0)),
    ]


def _joints() -> list[Joint]:
    return [Joint("Slider", "plate", "block_0", (10, 10, 2), (1, 0, 0), "Block slides", (-5, 5))]


SLIDE = FreeCadAssembly(
    name="Slide",
    label="Demo slide",
    description="Two blocks sliding on the plate",
    components=_components,
    bodies=(Body("base", "plate", grounded=True), Body("slider", "block_0")),
    joints=_joints,
)


#: The plate's holes, drilled from a template
PLATE_HOLES = DrilledBoard(
    name="Plate",
    size=(40, 20, 2),
    holes=(Hole("Mount", 5, 10, 4, note="M3 screw"), Hole("Mount", 35, 10, 4)),
    source="`project.py`",
)


def _checks() -> Iterator[tuple[bool, str]]:
    yield PLATE.builder is not None, "the plate exists"
    yield BLOCK.fem is not None, "the block has an FEM spec"


PROJECT = Project(
    name="demo",
    spec="demo.project:PROJECT",
    root=HERE.parents[1],
    parts="demo.project:PARTS",
    assemblies="demo.project:ASSEMBLIES",
    root_assembly="slide",
    bonded_checks=_bonded_checks,
    freecad_assemblies=lambda: {SLIDE.name: SLIDE},
    drilled_boards=lambda: {"plate": PLATE_HOLES},
    stock=lambda: {
        "Sheet 2 mm (steel)": SheetSpec((SheetSize(2000, 1000, price=80),), kerf_mm=2),
        "Square tube 20×20×2": BarSpec((BarLength(3000, price=12), BarLength(6000, price=20))),
    },
    design_checks=_checks,
    report=lambda: "block: 20 × 10 × 10",
    notes={"fem": "docs/fem.md"},
)
