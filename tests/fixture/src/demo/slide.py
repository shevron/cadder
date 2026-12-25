"""A sled on a rail: a nested assembly placed by connecting handles.

The ``sled`` sub-assembly is a printed sled with a cover held by two screws (the cover is
placed through its first hole; the second hole is a check that the patterns match) and a
mirrored pair of tabs on its sides. The ``slide`` assembly grounds the rail and slides the sled
along it (parameter ``position``).
"""

from cadder.assembly import Assembly, AssemblyBuilder, Parameter, Slider
from cadder.cad import cube, cylinder
from cadder.handles import Handle, face_handle
from cadder.hardware import SocketHeadScrew
from cadder.part import Part, PartKind, PrintedPart, PurchasedPart
from demo.materials import LIBRARY, PROFILE

HOLE_X = (5, 15)  #: the sled's and the cover's screw holes, along x
SCREW = SocketHeadScrew.iso4762(3, 8)  #: through the 2 mm cover, 6 mm into the sled


def _printed(**fields: object) -> PrintedPart:
    return PrintedPart(
        build_direction=(0, 0, 1),
        profile=PROFILE,
        material=LIBRARY.material(PROFILE.material),
        structural=False,
        **fields,  # type: ignore[arg-type]
    )


#: A 100 × 10 × 5 bar along x; the sled slides from its start face
RAIL = PurchasedPart(
    name="rail",
    description="A bought rail, 100 long",
    builder=lambda: cube([100, 10, 5]),
    handles={"start": Handle(face_handle([0, 5, 5], (-1, 0, 0), (0, 1, 0)), "slide")},
)


def _sled() -> object:
    holes = [cylinder(d=2.5, h=7).translate([x, 5, 4]) for x in HOLE_X]
    return cube([20, 10, 10]) - holes


#: 20 × 10 × 10, rear face at x = 0, two M3 holes on top, a tab on each side
SLED = _printed(
    name="sled",
    description="The sled",
    builder=_sled,
    handles={
        "rear": Handle(face_handle([0, 5, 0], (-1, 0, 0), (0, 1, 0)), "slide"),
        "holes": tuple(Handle(face_handle([x, 5, 10], (0, 0, 1)), "threaded_hole", 3, symmetric=True) for x in HOLE_X),
        "side_left": Handle(face_handle([10, 10, 5], (0, 1, 0)), "face"),
        "side_right": Handle(face_handle([10, 0, 5], (0, -1, 0)), "face"),
    },
)


def cover(pitch: float = HOLE_X[1] - HOLE_X[0], name: str = "cover") -> PrintedPart:
    """A 20 × 10 × 2 cover with two M3 clearance holes ``pitch`` apart."""
    xs = (HOLE_X[0], HOLE_X[0] + pitch)
    return _printed(
        name=name,
        description="The sled's cover",
        builder=lambda: cube([20, 10, 2]) - [cylinder(d=3.4, h=4).translate([x, 5, -1]) for x in xs],
        handles={
            "holes_bottom": tuple(Handle(face_handle([x, 5, 0], (0, 0, -1)), "hole", 3, symmetric=True) for x in xs),
            "holes_top": tuple(Handle(face_handle([x, 5, 2], (0, 0, 1)), "hole", 3, symmetric=True) for x in xs),
        },
    )


COVER = cover()

#: An L-shaped tab with one corner cut (so it has a left and a right hand)
TAB = _printed(
    name="tab",
    description="Side tab, left",
    builder=lambda: (cube([8, 2, 10]) | cube([8, 6, 2])) - cube([2, 3, 3]).translate([-1, -1, 8]),
    handles={"mount": Handle(face_handle([4, 0, 5], (0, -1, 0)), "face")},
)
TAB_RIGHT = TAB.mirrored((0, 1, 0), name="tab_right", description="Side tab, right")


#: A block held against the sled's side while working on it: in no assembly, only shown in pictures
#: (bought, so it is in no STL export or print plate)
GAUGE = Part(
    name="gauge",
    description="A gauge for the sled's side",
    kind=PartKind.PURCHASED,
    builder=lambda: cube([6, 4, 2]),
    handles={"face": Handle(face_handle([3, 2, 0], (0, 0, -1)), "face")},
)


def _define_sled(asm: AssemblyBuilder) -> None:
    sled = asm.ground(SLED, color="Orange")
    lid = asm.add(COVER, color="Gold")
    lid.connect(lid.handle("holes_bottom", 0), sled.handle("holes", 0))
    lid.connect(lid.handle("holes_bottom", 1), sled.handle("holes", 1), check=True)  # the patterns match
    for i, hole in enumerate(lid.handles("holes_top")):
        asm.add(SCREW, name=f"screw_{i}").connect("seat", hole)
    asm.add(TAB, color="Orange").connect("mount", sled.handle("side_left"))
    asm.add(TAB_RIGHT, color="Orange").connect("mount", sled.handle("side_right"))
    asm.expose("rear", sled.handle("rear"))


SLED_ASSEMBLY = Assembly(
    name="sled",
    description="The sled with its cover, screws and tabs",
    define=_define_sled,
)


def _define_slide(asm: AssemblyBuilder, position: float) -> None:
    rail = asm.ground(RAIL, color="Silver")
    sled = asm.add(SLED_ASSEMBLY)
    sled.connect("rear", rail.handle("start"), Slider(position, limits=(0, 80), aligned=True))


SLIDE_ASSEMBLY = Assembly(
    name="slide",
    description="The sled on the rail",
    parameters=(Parameter("position", 20, "mm", (0, 80), "the sled's rear face from the rail's start"),),
    define=_define_slide,
)

PARTS = {part.name: part for part in (RAIL, SLED, COVER, TAB, TAB_RIGHT, GAUGE)}
