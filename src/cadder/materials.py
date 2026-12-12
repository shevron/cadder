"""Materials and print profiles for the FEM checks, loaded from a project's TOML files.

A project keeps its data in two places: one TOML file of materials (a table per material) and a
folder of print profiles (``<name>.toml``, slicer settings plus the FEM knockdowns in a ``[fem]``
table). :class:`MaterialLibrary` reads them; cadder ships no data of its own.

A material table holds the fields of :class:`Material` (except ``name``, the table's name), or,
for an isotropic material, the arguments of :meth:`Material.isotropic` (``e_mpa``, ``nu``,
``strength_mpa``...)::

    [petg]                               [steel_s235]
    description = "Printed PETG"         description = "Structural steel S235"
    density_g_cm3 = 1.27                 density_g_cm3 = 7.85
    e_axial_mpa = 1600                   e_mpa = 210000
    e_transverse_mpa = 2000              nu = 0.3
    nu_axial = 0.38                      strength_mpa = 235
    nu_transverse = 0.38                 assumed = false
    g_axial_mpa = 600                    source = "EN 10025-2, yield"
    strength_axial_mpa = 20
    strength_transverse_mpa = 40
    shear_strength_mpa = 20
    sustained_factor = 0.5
    assumed = true
    source = "Generic datasheet ranges"
"""

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Self

#: The key that marks an isotropic material's table: its one Young's modulus
ISOTROPIC_KEY = "e_mpa"


@dataclass(frozen=True, kw_only=True)
class Material:
    """A material, transversely isotropic about one axis (MPa, g/cm³).

    The axis is the material's distinct direction: the layer normal (build direction) of a print,
    the grain of wood, the extrusion direction of a profile, the normal of a plywood panel.
    *Axial* values are along it (for shear: in planes that contain it), *transverse* values in the
    plane across it. An isotropic material (metals; :meth:`isotropic`) has the same values both
    ways, and the FEM check judges it by its von Mises stress.
    """

    name: str
    description: str
    density_g_cm3: float
    e_axial_mpa: float  #: Young's modulus along the axis (across a print's layers)
    e_transverse_mpa: float  #: Young's modulus across the axis (within a print's layers)
    #: Poisson ratio of contraction along the axis under a stress across it (CalculiX's ν13, the
    #: axis being 3). For wood this is ν_TL ≈ ν_LT · E_T / E_L, about 0.02, not ν_LT ≈ 0.4
    nu_axial: float
    nu_transverse: float  #: Poisson ratio within the transverse plane
    g_axial_mpa: float  #: shear modulus in planes that contain the axis
    strength_axial_mpa: float  #: tensile strength along the axis (a print's interlayer strength)
    strength_transverse_mpa: float  #: strength across the axis in tension (and compression, by default)
    shear_strength_mpa: float  #: shear strength in planes that contain the axis (between layers)
    sustained_factor: float  #: share of the strength allowed for continuous loads
    assumed: bool
    source: str
    #: strength across the axis in compression, when it differs from the tension one (wood:
    #: f_c,90 is several times f_t,90); ``None``: the same as :attr:`strength_transverse_mpa`
    strength_transverse_compression_mpa: float | None = None
    #: bending strength along the axis, when it differs from the tension one (wood: f_m is well
    #: above f_t,0). The FEM check then splits the stress along the axis into its section's mean
    #: (tension) and the rest (bending); ``None``: all of it is judged as tension
    strength_bending_mpa: float | None = None

    @property
    def compression_transverse_mpa(self) -> float:
        """Strength across the axis in compression."""
        if self.strength_transverse_compression_mpa is None:
            return self.strength_transverse_mpa
        return self.strength_transverse_compression_mpa

    def __post_init__(self) -> None:
        """Reject values that cannot be a real material."""
        positive = (
            self.density_g_cm3,
            self.e_axial_mpa,
            self.e_transverse_mpa,
            self.g_axial_mpa,
            self.strength_axial_mpa,
            self.strength_transverse_mpa,
            self.shear_strength_mpa,
            self.compression_transverse_mpa,
            1.0 if self.strength_bending_mpa is None else self.strength_bending_mpa,
        )
        if min(positive) <= 0:
            raise ValueError(f"material {self.name}: moduli, strengths and density must be > 0")
        if not (0 < self.nu_axial < 0.5 and 0 < self.nu_transverse < 0.5):
            raise ValueError(f"material {self.name}: Poisson ratios must be in (0, 0.5)")
        # the compliance of the normal stresses must be positive definite: along the axis,
        # ν31 = ν13 · E_axial / E_transverse
        nu_31 = self.nu_axial * self.e_axial_mpa / self.e_transverse_mpa
        if 1 - self.nu_transverse**2 - 2 * self.nu_axial * nu_31 * (1 + self.nu_transverse) <= 0:
            raise ValueError(
                f"material {self.name}: nu_axial {self.nu_axial:g} is too large for its moduli (no real "
                f"material): it is the contraction along the axis under a stress across it, about "
                f"nu_LT · E_transverse / E_axial = {0.4 * self.e_transverse_mpa / self.e_axial_mpa:.3g} for ν_LT = 0.4"
            )
        if not 0 < self.sustained_factor <= 1:
            raise ValueError(f"material {self.name}: sustained_factor must be in (0, 1]")

    @classmethod
    def isotropic(
        cls,
        *,
        name: str,
        description: str,
        density_g_cm3: float,
        e_mpa: float,
        nu: float,
        strength_mpa: float,
        sustained_factor: float = 1.0,
        assumed: bool,
        source: str,
        shear_strength_mpa: float | None = None,
    ) -> Self:
        """A material with the same values in every direction (steel, aluminum): the shear
        modulus follows from ``e_mpa`` and ``nu``, the shear strength defaults to von Mises'
        ``strength_mpa / √3``."""
        return cls(
            name=name,
            description=description,
            density_g_cm3=density_g_cm3,
            e_axial_mpa=e_mpa,
            e_transverse_mpa=e_mpa,
            nu_axial=nu,
            nu_transverse=nu,
            g_axial_mpa=e_mpa / (2 * (1 + nu)),
            strength_axial_mpa=strength_mpa,
            strength_transverse_mpa=strength_mpa,
            shear_strength_mpa=strength_mpa / math.sqrt(3) if shear_strength_mpa is None else shear_strength_mpa,
            sustained_factor=sustained_factor,
            assumed=assumed,
            source=source,
        )

    @property
    def is_isotropic(self) -> bool:
        """The same stiffness and strength in every direction (as :meth:`isotropic` makes it)."""
        same = (
            (self.e_axial_mpa, self.e_transverse_mpa),
            (self.nu_axial, self.nu_transverse),
            (self.strength_axial_mpa, self.strength_transverse_mpa),
            (self.g_axial_mpa, self.e_transverse_mpa / (2 * (1 + self.nu_transverse))),
        )
        return all(math.isclose(a, b, rel_tol=1e-3) for a, b in same)


@dataclass(frozen=True)
class PrintProfile:
    """How a part is printed, and how a solid FEM model stands in for the real part."""

    name: str
    description: str
    material: str  #: name of a material in the same library
    nozzle_mm: float
    layer_height_mm: float
    perimeters: int
    infill_percent: float
    infill_pattern: str
    stiffness_factor: float  #: real part's stiffness relative to a solid print
    strength_factor: float  #: real part's strength relative to a solid print

    def __post_init__(self) -> None:
        """Reject values that cannot be a real print setup."""
        if min(self.nozzle_mm, self.layer_height_mm, self.perimeters) <= 0:
            raise ValueError(f"profile {self.name}: nozzle, layer height and perimeters must be > 0")
        if not 0 <= self.infill_percent <= 100:
            raise ValueError(f"profile {self.name}: infill_percent must be in [0, 100]")
        if not (0 < self.stiffness_factor <= 1 and 0 < self.strength_factor <= 1):
            raise ValueError(f"profile {self.name}: FEM factors must be in (0, 1]")

    @property
    def wall_mm(self) -> float:
        """Thickness of the perimeter shell on each side."""
        return self.perimeters * self.nozzle_mm


class MaterialLibrary:
    """A project's materials (``materials_file``) and print profiles (``profiles_dir``).

    A loader, not a record: it reads the files on first use and keeps what it read."""

    def __init__(self, materials_file: Path, profiles_dir: Path, default_profile: str = "default") -> None:
        self.materials_file = materials_file
        self.profiles_dir = profiles_dir
        self.default_profile = default_profile
        self._cache: dict[str, object] = {}

    @classmethod
    def beside(cls, module_file: str | Path, default_profile: str = "default") -> Self:
        """The library kept next to a module: ``materials.toml`` and ``profiles/`` in its folder
        (``MaterialLibrary.beside(__file__)``)."""
        folder = Path(module_file).resolve().parent
        return cls(folder / "materials.toml", folder / "profiles", default_profile)

    def _materials(self) -> dict[str, dict[str, object]]:
        """The parsed materials file."""
        if "materials" not in self._cache:
            with self.materials_file.open("rb") as f:
                self._cache["materials"] = tomllib.load(f)
        return self._cache["materials"]  # type: ignore[return-value]

    def material_names(self) -> list[str]:
        """Names of all known materials."""
        return list(self._materials())

    def material(self, name: str) -> Material:
        """The material called ``name`` (a table in the materials file)."""
        table = self._materials()
        if name not in table:
            raise KeyError(f"Unknown material {name!r}. Available: {', '.join(table)}")
        values = dict(table[name])
        try:
            if ISOTROPIC_KEY in values:  # one modulus: an isotropic material
                return Material.isotropic(name=name, **values)  # type: ignore[arg-type]
            return Material(name=name, **values)  # type: ignore[arg-type]
        except TypeError as exc:
            raise ValueError(f"{self.materials_file.name}, [{name}]: {exc}") from exc

    def profile_names(self) -> list[str]:
        """Names of all print profiles."""
        return sorted(p.stem for p in self.profiles_dir.glob("*.toml"))

    def profile(self, name: str | None = None) -> PrintProfile:
        """The print profile ``<profiles_dir>/<name>.toml`` (default: :attr:`default_profile`)."""
        name = name or self.default_profile
        key = f"profile:{name}"
        if key not in self._cache:
            self._cache[key] = self._load_profile(name)
        return self._cache[key]  # type: ignore[return-value]

    def _load_profile(self, name: str) -> PrintProfile:
        path = self.profiles_dir / f"{name}.toml"
        if not path.is_file():
            raise KeyError(f"Unknown print profile {name!r}. Available: {', '.join(self.profile_names())}")
        with path.open("rb") as f:
            data = tomllib.load(f)
        fem = data.pop("fem", {})
        try:
            return PrintProfile(
                name=name,
                stiffness_factor=fem["stiffness_factor"],
                strength_factor=fem["strength_factor"],
                **data,
            )
        except (TypeError, KeyError) as exc:
            raise ValueError(f"{self.profiles_dir.name}/{name}.toml: missing or unexpected field {exc}") from exc
