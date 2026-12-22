"""Installing CalculiX for the FEM checks: conda-forge's build, fetched with py-rattler (no conda).

conda-forge's ``calculix`` package is the one FreeCAD bundles, built with the multithreaded
SPOOLES solver; the package and its libraries (about 26 MB) go into cadder's tools folder.
"""

import asyncio
import shutil
from collections.abc import Callable
from pathlib import Path

from cadder.tools import tools_dir

#: The conda-forge package installed by ``cadder fem-setup`` (bump it to upgrade CalculiX).
CALCULIX_SPEC = "calculix 2.24.*"
#: File in the install folder that records which spec it holds.
SPEC_FILE = "cadder-spec.txt"


def calculix_prefix() -> Path:
    """Where ``cadder fem-setup`` installs CalculiX."""
    return tools_dir() / "calculix"


def installed_spec(prefix: Path) -> str | None:
    """The spec installed in ``prefix``, if any."""
    marker = prefix / SPEC_FILE
    return marker.read_text().strip() if marker.is_file() and (prefix / "bin" / "ccx").is_file() else None


async def _install(spec: str, prefix: Path) -> list[str]:
    """Solve and install ``spec`` from conda-forge into ``prefix``; returns the packages."""
    from rattler import Platform, VirtualPackage, install, solve  # noqa: PLC0415 - needs the fem extra

    records = await solve(
        sources=["conda-forge"],
        specs=[spec],
        platforms=[Platform.current(), Platform("noarch")],
        virtual_packages=VirtualPackage.detect(),
    )
    await install(records, target_prefix=prefix)
    return [f"{record.name.normalized} {record.version}" for record in records]


def install_calculix(force: bool = False, log: Callable[[str], None] = print) -> Path:
    """Install :data:`CALCULIX_SPEC` unless it is already there; returns the ``ccx`` binary."""
    prefix = calculix_prefix()
    ccx = prefix / "bin" / "ccx"
    if not force and installed_spec(prefix) == CALCULIX_SPEC:
        log(f"CalculiX ({CALCULIX_SPEC}) is already installed: {ccx}")
        return ccx
    try:
        import rattler  # noqa: F401, PLC0415 - only to report a missing extra clearly
    except ImportError as exc:
        raise RuntimeError("py-rattler is missing: install cadder's fem extra (uv sync --extra fem)") from exc
    if prefix.exists():
        shutil.rmtree(prefix)
    log(f"installing {CALCULIX_SPEC} from conda-forge into {prefix}")
    packages = asyncio.run(_install(CALCULIX_SPEC, prefix))
    log(f"  {', '.join(packages)}")
    if not ccx.is_file():
        raise RuntimeError(f"the calculix package installed no {ccx}")
    (prefix / SPEC_FILE).write_text(CALCULIX_SPEC + "\n")
    return ccx
