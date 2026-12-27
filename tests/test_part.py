"""Parts: classes, materials, profiles, FEM specs and regions."""

import dataclasses

import pytest
from demo import slide
from demo.project import BLOCK, LIBRARY, PLATE

from cadder.cad import cube
from cadder.handles import Handle, face_handle, handle
from cadder.hardware import SocketHeadScrew
from cadder.materials import Material
from cadder.part import (
    FemSpec,
    LoadCase,
    MaterialPart,
    Part,
    PrintedPart,
    Support,
)
from cadder.regions import Box, Cylinder, select_faces
from cadder.testing import bounding_box, handle_problems, volume


def test_unknown_profile_and_material_are_reported():
    with pytest.raises(KeyError, match="Unknown print profile"):
        LIBRARY.profile("nope")
    with pytest.raises(KeyError, match="Unknown material"):
        LIBRARY.material("nope")


def test_effective_properties_apply_the_knockdowns():
    material, profile = LIBRARY.material("petg"), LIBRARY.profile()
    part = PrintedPart(
        name="p",
        description="",
        builder=lambda: None,  # type: ignore[arg-type, return-value]
        material=material,
        profile=profile,
        build_direction=(0, 0, 1),
    )
    eff = part.effective_properties()
    assert eff["e_transverse_mpa"] == pytest.approx(material.e_transverse_mpa * profile.stiffness_factor)
    assert eff["sustained_strength_axial_mpa"] == pytest.approx(
        material.strength_axial_mpa * profile.strength_factor * material.sustained_factor
    )
    assert eff["shear_strength_mpa"] == pytest.approx(material.shear_strength_mpa * profile.strength_factor)


def test_material_library_reads_transversely_isotropic_and_isotropic_tables():
    petg, steel = LIBRARY.material("petg"), LIBRARY.material("steel")
    assert not petg.is_isotropic
    assert steel.is_isotropic
    assert steel.e_axial_mpa == steel.e_transverse_mpa
    assert steel.g_axial_mpa == pytest.approx(steel.e_axial_mpa / 2.6)
    assert steel.shear_strength_mpa == pytest.approx(steel.strength_axial_mpa / 3**0.5)
    assert steel.sustained_factor == 1.0


def test_material_rejects_impossible_values():
    with pytest.raises(ValueError, match="Poisson"):
        Material.isotropic(
            name="m", description="", density_g_cm3=1, e_mpa=1, nu=0.6, strength_mpa=1, assumed=True, source=""
        )


def test_material_rejects_a_poisson_ratio_its_moduli_cannot_have():
    wood = {
        "name": "wood",
        "description": "",
        "density_g_cm3": 0.5,
        "e_axial_mpa": 11000,
        "e_transverse_mpa": 370,
        "nu_transverse": 0.3,
        "g_axial_mpa": 690,
        "strength_axial_mpa": 14,
        "strength_transverse_mpa": 0.4,
        "shear_strength_mpa": 4,
        "sustained_factor": 0.6,
        "assumed": True,
        "source": "",
    }
    with pytest.raises(ValueError, match=r"nu_axial 0\.4 is too large"):
        Material(nu_axial=0.4, **wood)  # wood's ν_LT, given where ν_TL belongs
    assert Material(nu_axial=0.013, **wood).nu_axial == 0.013
    assert Material(nu_axial=0.013, **wood).compression_transverse_mpa == 0.4  # as in tension
    crushing = Material(nu_axial=0.013, strength_transverse_compression_mpa=2.5, **wood)
    assert crushing.compression_transverse_mpa == 2.5
    with pytest.raises(ValueError, match="must be > 0"):
        Material(nu_axial=0.013, strength_transverse_compression_mpa=0, **wood)


def test_load_cases_are_unique_and_a_support_is_required():
    case = LoadCase("a", "", (), "test")
    support = Support("s", Box((0, 0, 0), (1, 1, 1)), "")
    with pytest.raises(ValueError, match="unique"):
        FemSpec((case, case), (support,))
    with pytest.raises(ValueError, match="support"):
        FemSpec((case,), ())


def test_non_structural_part_cannot_have_a_fem_spec():
    spec = FemSpec((LoadCase("a", "", (), "test"),), (Support("s", Box((0,) * 3, (1,) * 3), ""),))
    with pytest.raises(ValueError, match="non-structural"):
        MaterialPart(
            name="p",
            description="",
            builder=lambda: None,  # type: ignore[arg-type, return-value]
            material=LIBRARY.material("petg"),
            structural=False,
            fem=spec,
        )


def test_facing_filter_selects_by_outward_normal():
    points = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    up, down = [0, 1, 2, 3], [3, 2, 1, 0]
    region = Box((-1, -1, -1), (2, 2, 1), facing=(0, 0, 1))
    assert select_faces(region, points, [up, down]) == [0]


def test_cylinder_ring_excludes_the_hole():
    ring = Cylinder((0, 0, 0), (0, 0, 1), radius=4, inner_radius=2, half_length=1)
    assert ring.contains((3, 0, 0)) and not ring.contains((1, 0, 0))
    assert not ring.contains((3, 0, 2))


def test_moment_load_is_a_plain_dataclass_in_json():
    data = BLOCK.to_dict()
    kinds = {
        load["type"]
        for case in data["fem"]["load_cases"]  # type: ignore[index]
        for load in case["loads"]
    }
    assert kinds <= {"force", "moment", "acceleration"}


# --- the part as a component: geometry, frames, handles, mirror image --------------------------


def _wedge(**fields: object) -> PrintedPart:
    """A part modeled standing up (its model frame), printed lying on its side."""
    defaults: dict[str, object] = {
        "name": "wedge",
        "description": "a block standing up",
        "builder": lambda: cube([10, 4, 30]),
        "handles": {
            "top": Handle(face_handle([5, 2, 30], (0, 0, 1)), "face"),
            "holes": tuple(Handle(face_handle([x, 0, 15], (0, -1, 0)), "hole", 3) for x in (3, 7)),
        },
        "print_pose": handle([0, 0, 0], [0, 90, 0]),  # lying down: z → -x
        "material": LIBRARY.material("petg"),
        "profile": LIBRARY.profile(),
        "build_direction": (1, 0, 0),
        "frame": "installed",
        "fem": FemSpec((LoadCase("a", "", (), "test"),), (Support("s", Box((0,) * 3, (1,) * 3), ""),)),
    }
    return PrintedPart(**(defaults | fields))  # type: ignore[arg-type]


def test_solid_is_built_once():
    calls = []
    part = Part(name="p", description="", builder=lambda: calls.append(1) or cube(1))
    assert part.solid() is part.solid()
    assert calls == [1]


def test_a_part_without_geometry_says_so():
    with pytest.raises(NotImplementedError, match="no geometry"):
        Part(name="p", description="").solid()


def test_print_solid_applies_the_print_pose():
    part = _wedge()
    low, high = bounding_box(part.print_solid())
    assert high[2] - low[2] == pytest.approx(10)  # lying down: the 10 mm side is the height
    assert bounding_box(part.solid())[1][2] == pytest.approx(30)  # the model frame is unchanged


def test_the_analysis_frame_picks_the_geometry():
    assert bounding_box(_wedge().analysis_geometry())[1][2] == pytest.approx(30)
    output = _wedge(frame="output", fem=None)
    assert bounding_box(output.analysis_geometry())[1][2] - bounding_box(output.analysis_geometry())[0][2] == (
        pytest.approx(10)
    )


def test_handles_by_name_and_group():
    part = _wedge()
    assert part.handle("top").kind == "face"
    assert part.handle("holes", 1).origin == (7, 0, 15)
    assert list(part.all_handles()) == ["top", "holes[0]", "holes[1]"]
    with pytest.raises(KeyError, match="a group of 2"):
        part.handle("holes")
    with pytest.raises(KeyError, match="no handle 'nope'"):
        part.handle("nope")


def test_parts_compare_by_their_fields():
    part = _wedge()
    same = dataclasses.replace(part, handles={}, print_pose=None)
    assert part == same  # geometry, handles and pose don't take part
    assert part != dataclasses.replace(part, name="other")


def test_mirrored_part_mirrors_geometry_handles_and_material_axis():
    part = _wedge()
    image = part.mirrored((1, 0, 0), name="wedge_mirror")
    low, high = bounding_box(image.solid())
    assert low[0] == pytest.approx(-10) and high[0] == pytest.approx(0)
    assert image.handle("holes", 1).origin == pytest.approx((-7, 0, 15))
    assert image.handle("top").z == pytest.approx((0, 0, 1))
    assert image.fem is None and image.mirror_of == "wedge"
    assert image.build_direction == pytest.approx((-1, 0, 0))
    print_low, print_high = bounding_box(image.print_solid())
    assert print_low[2] == pytest.approx(bounding_box(part.print_solid())[0][2])  # same side down
    assert print_high[2] - print_low[2] == pytest.approx(10)
    assert volume(image.print_solid()) == pytest.approx(volume(part.print_solid()))


def test_mirror_through_a_flat_plane_keeps_the_print_on_the_bed():
    part = _wedge(print_pose=None, frame="output", fem=None, build_direction=(0, 0, 1))
    image = part.mirrored((0, 0, 1), name="flipped")  # upside down in the model frame
    assert image.print_pose is None
    assert image.build_direction == pytest.approx((0, 0, -1))


@pytest.mark.parametrize("part", [BLOCK, PLATE, *slide.PARTS.values()], ids=lambda part: part.name)
def test_fixture_part_handles_sit_on_their_faces(part):
    assert part.handles and handle_problems(part) == []


def test_equal_parts_share_one_solid_and_different_ones_do_not():
    assert SocketHeadScrew.iso4762(3, 8).solid() is SocketHeadScrew.iso4762(3, 8).solid()
    assert SocketHeadScrew.iso4762(3, 8).solid() is not SocketHeadScrew.iso4762(3, 10).solid()
