"""Text and JSON reports of a project's parts (the ``part`` command)."""

import json
from collections.abc import Mapping
from pathlib import Path

from cadder.assembly.bonded import BondedCheck, covering_checks
from cadder.cad import export
from cadder.part import Part


def list_parts(parts: Mapping[str, Part], bonded: Mapping[str, BondedCheck] | None = None) -> str:
    """One line per part: its profile, material and FEM state (and the bonded checks it is in);
    then one line per bonded check."""
    bonded = bonded or {}
    covered = covering_checks(list(bonded.values()))
    lines = [
        part.listing() + (f" (in bonded check {', '.join(covered[name])})" if name in covered else "")
        for name, part in parts.items()
    ]
    lines += [
        f"{name:<28} {'bonded':<9} FEM: bonded check of {', '.join(m.name for m in check.members)}"
        for name, check in bonded.items()
    ]
    return "\n".join(lines)


def _get(name: str, parts: Mapping[str, Part]) -> Part:
    """The part called ``name``, or a helpful error."""
    if name in parts:
        return parts[name]
    raise SystemExit(f"{name}: unknown part. Defined: {', '.join(parts)}")


def _get_any(name: str, parts: Mapping[str, Part], bonded: Mapping[str, BondedCheck] | None) -> Part | BondedCheck:
    """The part or bonded check called ``name``, or a helpful error."""
    if bonded and name in bonded:
        return bonded[name]
    if name in parts:
        return parts[name]
    raise SystemExit(f"{name}: unknown part or bonded check. Defined: {', '.join([*parts, *(bonded or {})])}")


def export_part_stl(name: str, dest: Path, parts: Mapping[str, Part]) -> None:
    """Write the part, in its analysis frame, as an STL file for the FEM mesher.

    It is made from the exact B-rep (a :class:`~cadder.cad.BooleanError` if OpenCASCADE cannot
    build it): a mesh boolean of coarse facets leaves needles and steps where
    curved surfaces coincide, which the mesher then has to resolve.
    """
    export(_get(name, parts).analysis_geometry().exact(), str(dest))


def part_json(
    name: str,
    parts: Mapping[str, Part],
    notes: Mapping[str, str] | None = None,
    bonded: Mapping[str, BondedCheck] | None = None,
) -> str:
    """Everything the FEM sub-agent needs about a part or bonded check, as JSON; ``notes`` are
    the project's notes by topic (paths), added as ``"notes"`` when given."""
    data = _get_any(name, parts, bonded).to_dict()
    if notes:
        data["notes"] = dict(notes)
    return json.dumps(data, indent=2)


def part_text(name: str, parts: Mapping[str, Part], bonded: Mapping[str, BondedCheck] | None = None) -> str:
    """A readable summary of a part or bonded check."""
    return "\n".join(_get_any(name, parts, bonded).describe())
