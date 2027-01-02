"""Written results of a run: the Markdown report and the committed verdicts file."""

import datetime
import functools
import hashlib
import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path

from cadder.assembly.bonded import BondedCheck, covering_checks
from cadder.fem import verdicts as verdict_file
from cadder.fem.export import export_part_stl
from cadder.fem.reasons import FAILURE_WORDS, digits, pull_text
from cadder.fem.result import FemResult, SupportPull, criterion_key
from cadder.fem.stl import clean_stl
from cadder.fem.summary import elapsed_text, stored
from cadder.fem.summary import markdown as summary_markdown
from cadder.part import MaterialPart, Part
from cadder.project import Project


def spec_hash(target: MaterialPart | BondedCheck) -> str:
    """Hash of everything the check depends on besides geometry (a part's properties; a bonded
    check's definition with its members' parts)."""
    return verdict_file.data_hash(target.to_dict())


def stored_spec_hash(folder: Path) -> str | None:
    """Hash of the spec a result in ``folder`` was computed from (its ``part.json``), or ``None``."""
    path = folder / "part.json"
    return verdict_file.data_hash(json.loads(path.read_text())) if path.is_file() else None


def file_hash(path: Path) -> str:
    """Short hash of a file's contents."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _summary_lines(result: FemResult) -> list[str]:
    """The summary the report starts with (the ``summary`` of ``result.json``), and the picture to
    look at first."""
    sheet = result.to_dict()["summary"]["sheet"]  # type: ignore[index]
    picture = [f"- overview picture: [{sheet}]({sheet})"] if sheet else []
    return [*summary_markdown(result.to_dict()["summary"]), *picture, ""]  # type: ignore[arg-type]


def _comparison(result: FemResult) -> list[str]:
    """How the utilizations changed since the baseline run (the previous or the official one)."""
    baseline = result.baseline
    if not baseline:
        return []
    before = baseline["utilization"]
    assert isinstance(before, dict)
    lines = [
        f"## Change since {baseline['source']} ({baseline['finished'] or 'date unknown'}: {baseline['status']})",
        "",
        "| Criterion | Load case | Before | Now | Change |",
        "|---|---|---|---|---|",
    ]
    for c in result.criteria:
        old = before.get(criterion_key(c.name, c.case))
        change = "new" if old is None else f"{c.utilization - old:+.0%}".replace("-0%", "+0%")
        shown = "-" if old is None else f"{old:.0%}"
        lines.append(f"| {c.name} | {c.case} | {shown} | {c.utilization:.0%} | {change} |")
    gone = sorted(set(before) - {criterion_key(c.name, c.case) for c in result.criteria})
    if gone:
        lines += ["", f"No longer checked: {', '.join(gone)}"]
    return [*lines, ""]


def _vector(components: Sequence[float]) -> str:
    """``"(x, y, z)"``."""
    return f"({', '.join(f'{c:g}' for c in components)})"


def _joint_lines(result: FemResult) -> list[str]:
    """The joints of the spec: what each was made into, and the force it puts on the part."""
    if not result.joints:
        return []
    lines = [
        "",
        "## Joints",
        "",
        "How the part is joined to what holds it, as its spec says, and the force each joint puts on the part (N, "
        "x y z). Its supports are named `<joint>/<support>` in the sections below.",
        "",
    ]
    for name, joint in result.joints.items():
        forces = "; ".join(f"{case} {_vector(force)}" for case, force in joint.reactions.items())
        lines.append(f"- **{name}** ({joint.kind}): {joint.made_of}. Force: {forces}")
    return lines


def _pull_lines(result: FemResult) -> list[str]:
    """How hard each support that isn't push-only pulls on the part."""
    if not any(result.pulls.values()):
        return []
    lines = [
        "",
        "## Pull at the supports",
        "",
        "How hard each support that may also pull (not a push-only or radial one) pulls on the part, over the faces "
        "that pull. A screw, a pin or a base can only push: where it would let go, the part is less stiff than "
        "computed. This doesn't affect the verdict.",
        "",
    ]
    for case, supports in result.pulls.items():
        if supports:
            lines.append(f"- {case}: " + "; ".join(f"{name} {_pull(pull)}" for name, pull in supports.items()))
    named = result.to_dict()["summary"]["pulling_supports"]  # type: ignore[index]
    return [*lines, *(f"- **{pull_text(row)}**" for row in named)]


def _pull(pull: SupportPull) -> str:
    """``"416 N (6.9 times the load, over 48% of its area)"``."""
    if not pull.force_n:
        return "none"
    glued = "; glued, so it may" if pull.may_pull else ""
    share = "no load to compare with" if pull.load_share is None else f"{digits(pull.load_share, 2)} times the load"
    return f"{digits(pull.force_n, 3)} N ({share}, over {pull.area_share:.0%} of its area{glued})"


def _attempt_lines(result: FemResult) -> list[str]:
    """The meshes whose solve failed."""
    if not result.failed_attempts:
        return []
    return [
        "",
        "## Failed attempts",
        "",
        "The meshes whose solve failed, in order. Their numbers are not in this result.",
        "",
        "| Mesh | Load case | Failure | Took | Message |",
        "|---|---|---|---|---|",
        *(
            f"| {a.mesh}, {a.tets} tets | {a.case or '-'} | {FAILURE_WORDS[a.kind]} | {elapsed_text(a.seconds)} | "
            f"{' '.join(a.error.split()).replace('|', '/')}"
            f"{f'; input kept as `{a.kept_input}`' if a.kept_input else ''} |"
            for a in result.failed_attempts
        ),
    ]


def markdown(result: FemResult) -> str:
    """The report: verdict, criteria, change since the baseline, sanity checks, assumptions."""
    lines = [
        f"# FEM check: {result.part}",
        "",
        f"**Verdict: {result.status.value}** ({result.seconds:g} s, {result.finished or 'not run'})",
        "",
        *_summary_lines(result),
        "| Criterion | Load case | Value | Limit | Used | Status |",
        "|---|---|---|---|---|---|",
    ]
    for c in result.criteria:
        lines.append(
            f"| {c.name} | {c.case} | {c.value:g} | {c.limit:g} {c.unit} | {c.utilization:.0%} | {c.status.value} |"
        )
    lines += ["", *_comparison(result), "Details:", ""]
    lines += [f"- {c.name} ({c.case}): {c.detail}" for c in result.criteria if c.detail]
    lines += ["", "## Sanity checks", ""]
    lines += [f"- {'ok' if c.ok else '**FAILED**'} {c.name}: {c.detail}" for c in result.checks]
    lines += _attempt_lines(result)
    lines += _joint_lines(result)
    if result.reactions:
        lines += [
            "",
            "## Support reactions",
            "",
            "The force each support and held rigid body puts on the part (N, x y z), and the couple a support puts "
            "on it about the middle of the faces in its region (N·mm). A held rigid body is free to turn: no couple.",
            "",
        ]
        lines += [
            f"- {case}: "
            + "; ".join(
                f"{name} {_vector(force)}"
                + (f", couple {_vector(couples[name])}" if any(couples.get(name, ())) else "")
                for name, force in supports.items()
            )
            for case, supports in result.reactions.items()
            for couples in (result.couples.get(case, {}),)
        ]
    lines += _pull_lines(result)
    if result.pictures:
        lines += ["", "## Pictures", ""]
        lines += [f"- [{p}]({p})" for p in result.pictures]
        lines += [
            "",
            "Utilization = failure index × safety factor (1.0 = at the allowable; blue is fine, "
            "red is over). `<case>_sheet.png` shows the front utilization, both hot-spot close-ups "
            "and the displacement on one image. The `.vtu` files open in ParaView or FreeCAD.",
        ]
    lines += ["", "## Assumed inputs", ""]
    lines += [f"- {a}" for a in result.assumed]
    lines += ["", "## Notes", ""]
    lines += [f"- {n}" for n in result.notes]
    lines += ["", f"Mesh: {json.dumps(result.mesh)}", ""]
    return "\n".join(lines)


def geometry_hash(folder: Path, target: MaterialPart | BondedCheck) -> str:
    """Hash of the geometry a result in ``folder`` was computed from: a part's cleaned STL; for a
    bonded check, of its parts' (each in its analysis frame; their placements are in the spec)."""
    if isinstance(target, MaterialPart):
        return file_hash(folder / "part.stl")
    return _parts_hash({part.name: file_hash(folder / f"part_{part.name}.stl") for part in target.parts()})


def _parts_hash(hashes: Mapping[str, str]) -> str:
    """One hash of several parts' geometry hashes."""
    return verdict_file.data_hash(dict(sorted(hashes.items())))


def update_verdicts(path: Path, target: MaterialPart | BondedCheck, result: FemResult, geometry: str) -> None:
    """Record the verdict, date and input hashes of a part or bonded check in the committed
    verdicts file."""
    entry = {
        "verdict": result.status.value,
        "date": datetime.date.today().isoformat(),
        "geometry": geometry,
        "spec": spec_hash(target),
    }
    verdict_file.record(path, target.name, entry)


def current_geometry_hash(name: str, project: str) -> str:
    """Hash of the cleaned FEM STL of the part ``name`` as it is now (what a check would hash);
    the part is exported from ``project`` (its spec)."""
    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / "raw.stl"
        export_part_stl(name, raw, project)
        return file_hash(clean_stl(raw, Path(folder) / "clean.stl").path)


def status_lines(
    names: list[str],
    parts: Mapping[str, Part],
    verdicts: Path,
    check_geometry: bool = True,
    project: str = "",
    bonded: Mapping[str, BondedCheck] | None = None,
) -> list[str]:
    """One line per part, then per bonded check: its FEM state, and whether the last verdict is
    stale. A part with no spec of its own that a bonded check covers says so. Checking the
    geometry exports each part from ``project`` (its spec)."""
    recorded = _recorded(verdicts)
    bonded = bonded or {}
    covered = covering_checks(list(bonded.values()))
    geometry = functools.cache(partial(current_geometry_hash, project=project))
    lines = []
    for name in names:
        match parts.get(name):
            case MaterialPart() as part if part.unchecked_state() is None:
                state = _state(recorded.get(name), part, partial(geometry, name), check_geometry)
            case MaterialPart() as part if part.fem is None and part.structural and name in covered:
                state = f"checked in bonded check {', '.join(covered[name])}"
            case part:
                state = (part.unchecked_state() if part else None) or "no material or FEM data yet"
        lines.append(f"{name:<28} {state}")
    for name, check in bonded.items():
        current = partial(_bonded_geometry, check, geometry)
        state = _state(recorded.get(name), check, current, check_geometry)
        lines.append(f"{'bonded ' + name:<28} {state}")
    return lines


def _bonded_geometry(check: BondedCheck, geometry: Callable[[str], str]) -> str:
    """A bonded check's geometry hash, from its parts' (``geometry``: a part's by name)."""
    return _parts_hash({part.name: geometry(part.name) for part in check.parts()})


def _state(
    entry: Mapping[str, str] | None,
    target: MaterialPart | BondedCheck,
    geometry: Callable[[], str],
    check_geometry: bool,
) -> str:
    """A check's state from its verdicts entry: never checked, its verdict, or stale (and why)."""
    if entry is None:
        return "never checked"
    stale = []
    if not verdict_file.is_current(entry.get("spec"), target.to_dict()):
        stale.append("spec")
    if check_geometry and entry.get("geometry") != geometry():
        stale.append("geometry")
    if stale:
        return f"STALE ({' and '.join(stale)} changed since {entry['date']}; was {entry['verdict']})"
    return f"{entry['verdict']} ({entry['date']})"


def _recorded(path: Path) -> dict[str, dict[str, str]]:
    """The verdicts file's entries by part name."""
    return verdict_file.read(path)


def fem_state(part: Part, parts: Mapping[str, Part], verdicts: Path, results: Path) -> dict[str, object]:
    """A part's FEM state for a viewer (cadder studio), JSON-ready, without exporting anything:

    - ``checked_as``: the part whose check applies (the part, or the original of a mirror image);
    - ``unchecked``: why no check applies (``None`` if one does);
    - ``verdict``: the recorded verdict (``verdict``, ``date``, ``geometry`` hash), or ``None``;
    - ``result``: the latest official result in ``results`` (its ``result.json``, with the
      ``geometry`` hash of its ``part.stl`` and whether ``report.md`` exists), or ``None``;
    - each of ``verdict`` and ``result`` has ``stale``: the inputs changed since (``"spec"``, and
      ``"geometry"`` once :func:`mark_geometry` compared the current geometry);
    - ``geometry_checked``: whether the geometry was compared.
    """
    target = part
    if isinstance(part, MaterialPart) and part.mirror_of and isinstance(parts.get(part.mirror_of), MaterialPart):
        target = parts[part.mirror_of]
    unchecked = target.unchecked_state()
    state: dict[str, object] = {
        "part": part.name,
        "checked_as": target.name,
        "unchecked": unchecked,
        "verdict": None,
        "result": None,
        "geometry_checked": False,
    }
    if unchecked is not None or not isinstance(target, MaterialPart):
        return state
    entry = _recorded(verdicts).get(target.name)
    if entry is not None:
        state["verdict"] = {
            "verdict": entry.get("verdict", ""),
            "date": entry.get("date", ""),
            "geometry": entry.get("geometry"),
            "stale": [] if verdict_file.is_current(entry.get("spec"), target.to_dict()) else ["spec"],
        }
    state["result"] = _result_state(results / target.name, spec_hash(target))
    return state


def _result_state(folder: Path, current_spec: str) -> dict[str, object] | None:
    """The official result in ``folder`` (a part's), with its input hashes and staleness."""
    if not (folder / "result.json").is_file():
        return None
    data: dict[str, object] = json.loads((folder / "result.json").read_text())
    stl = folder / "part.stl"
    data["geometry"] = file_hash(stl) if stl.is_file() else None
    data["stale"] = [] if stored_spec_hash(folder) == current_spec else ["spec"]
    data["report"] = (folder / "report.md").is_file()
    return data


def mark_geometry(state: dict[str, object], current: str) -> dict[str, object]:
    """``state`` (:func:`fem_state`) with ``"geometry"`` added to the ``stale`` of its verdict
    and result if they were made from other geometry than ``current`` (its hash)."""
    for key in ("verdict", "result"):
        entry = state.get(key)
        if isinstance(entry, dict) and entry.get("geometry") != current and "geometry" not in entry["stale"]:
            entry["stale"].append("geometry")
    state["geometry_checked"] = True
    return state


def summaries(
    names: list[str],
    parts: Mapping[str, MaterialPart],
    bonded: Mapping[str, BondedCheck],
    folder: Path,
    project: str,
    check_geometry: bool = True,
    official: bool = True,
    stale_only: bool = False,
) -> list[dict[str, object]]:
    """The summary (:mod:`cadder.fem.summary`) of the result in ``folder`` of each named part or
    bonded check, with its ``name``, the inputs that changed since (``stale``: ``"spec"``,
    ``"geometry"``) and whether it is ``official``; a name with no result has ``no_result`` (and is
    stale). A mirror image gives its original's. ``stale_only`` keeps those with a ``stale`` list
    or no result. Checking the geometry exports each part from ``project`` (its spec)."""
    geometry = functools.cache(partial(current_geometry_hash, project=project))
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for name in names:
        base = (parts[name].mirror_of if name in parts else None) or name
        if base in seen:
            continue
        seen.add(base)
        target: MaterialPart | BondedCheck = bonded[base] if base in bonded else parts[base]
        path = folder / base / "result.json"
        if not path.is_file():
            rows.append({"name": base, "no_result": True, "verdict": "", "stale": ["no result"], "official": official})
            continue
        stale = _result_stale(
            folder / base,
            target,
            (
                partial(_bonded_geometry, target, geometry)
                if isinstance(target, BondedCheck)
                else partial(geometry, base)
            )
            if check_geometry
            else None,
        )
        data = json.loads(path.read_text())
        rows.append(
            {
                "name": base,
                **stored(data),
                "stale": stale,
                "official": official and data.get("official", True),
                "quick": not data.get("official", True),
            }
        )
    return [r for r in rows if r["stale"]] if stale_only else rows


class UnknownCheckError(LookupError):
    """A name is no part with a material and no bonded check."""


def project_summaries(
    project: Project, names: list[str], stale: bool, folder: Path, check_geometry: bool
) -> list[dict[str, object]]:
    """The summaries of the named checks (all the checkable parts and bonded checks if none is
    named); with ``stale``, only those with no result or one that is out of date.
    :class:`UnknownCheckError` if a name is neither."""
    parts = project.material_parts()
    bonded = project.bonded_checks()
    known = {*parts, *bonded}
    unknown = [n for n in names if n not in known]
    if unknown:
        raise UnknownCheckError(f"No material or FEM data: {', '.join(unknown)}. Defined: {', '.join(sorted(known))}")
    wanted = names or [n for n, p in parts.items() if p.unchecked_state() is None] + list(bonded)
    official = folder.resolve() == project.path("fem").resolve()
    return summaries(wanted, parts, bonded, folder, project.spec, check_geometry, official, stale)


def _result_stale(folder: Path, target: MaterialPart | BondedCheck, geometry: Callable[[], str] | None) -> list[str]:
    """What changed since the result in ``folder`` was made: its ``"spec"`` and, if ``geometry``
    (the current geometry hash) is given, the ``"geometry"``."""
    stale = []
    if stored_spec_hash(folder) != spec_hash(target):
        stale.append("spec")
    if geometry is not None:
        try:
            made = geometry_hash(folder, target)
        except OSError:
            made = ""
        if made != geometry():
            stale.append("geometry")
    return stale
