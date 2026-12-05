"""Written results of a run: the Markdown report and the committed verdicts file."""

import datetime
import hashlib
import json
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path

from cadder.fem.runner import FemResult, criterion_key, export_part_stl
from cadder.fem.stl import clean_stl
from cadder.part import MaterialPart, Part


def spec_hash(part: MaterialPart) -> str:
    """Hash of everything the check depends on besides geometry (part properties)."""
    return _data_hash(part.to_dict())


def _data_hash(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def file_hash(path: Path) -> str:
    """Short hash of a file's contents."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _governing_line(result: FemResult) -> list[str]:
    """The criterion with the highest utilization, and the picture to look at first."""
    if not result.criteria:
        return []
    top = max(result.criteria, key=lambda c: c.utilization)
    sheet = f"viz/{top.case}_sheet.png"
    picture = f"; overview picture: [{sheet}]({sheet})" if sheet in result.pictures else ""
    return [f"Governing: {top.name} ({top.case}) at {top.utilization:.0%}, {top.status.value}{picture}", ""]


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


def markdown(result: FemResult) -> str:
    """The report: verdict, criteria, change since the baseline, sanity checks, assumptions."""
    lines = [
        f"# FEM check: {result.part}",
        "",
        f"**Verdict: {result.status.value}** ({result.seconds:g} s, {result.finished or 'not run'})",
        "",
        *_governing_line(result),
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


def update_verdicts(path: Path, part: MaterialPart, result: FemResult, geometry_hash: str) -> None:
    """Record the verdict, date and input hashes of ``part`` in the committed verdicts file."""
    entries: dict[str, dict[str, str]] = {}
    if path.is_file():
        with path.open("rb") as f:
            entries = tomllib.load(f)
    entries[part.name] = {
        "verdict": result.status.value,
        "date": datetime.date.today().isoformat(),
        "geometry": geometry_hash,
        "spec": spec_hash(part),
    }
    lines = ["# Last FEM verdict per part (written by the `fem` command).", ""]
    for name in sorted(entries):
        lines.append(f"[{name}]")
        lines += [f'{k} = "{v}"' for k, v in entries[name].items()]
        lines.append("")
    path.write_text("\n".join(lines))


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
) -> list[str]:
    """One line per part: its FEM state, and whether the last verdict is stale. Checking the
    geometry exports each part from ``project`` (its spec)."""
    recorded = _recorded(verdicts)
    lines = []
    for name in names:
        match parts.get(name):
            case MaterialPart() as part if part.unchecked_state() is None:
                if name not in recorded:
                    state = "never checked"
                else:
                    entry = recorded[name]
                    stale = []
                    if entry.get("spec") != spec_hash(part):
                        stale.append("spec")
                    if check_geometry and entry.get("geometry") != current_geometry_hash(name, project):
                        stale.append("geometry")
                    changed = " and ".join(stale)
                    state = (
                        f"STALE ({changed} changed since {entry['date']}; was {entry['verdict']})"
                        if stale
                        else f"{entry['verdict']} ({entry['date']})"
                    )
            case part:
                state = (part.unchecked_state() if part else None) or "no material or FEM data yet"
        lines.append(f"{name:<28} {state}")
    return lines


def _recorded(verdicts: Path) -> dict[str, dict[str, str]]:
    """The verdicts file's entries by part name."""
    if not verdicts.is_file():
        return {}
    with verdicts.open("rb") as f:
        return tomllib.load(f)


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
    current = spec_hash(target)
    entry = _recorded(verdicts).get(target.name)
    if entry is not None:
        state["verdict"] = {
            "verdict": entry.get("verdict", ""),
            "date": entry.get("date", ""),
            "geometry": entry.get("geometry"),
            "stale": [] if entry.get("spec") == current else ["spec"],
        }
    state["result"] = _result_state(results / target.name, current)
    return state


def _result_state(folder: Path, current_spec: str) -> dict[str, object] | None:
    """The official result in ``folder`` (a part's), with its input hashes and staleness."""
    if not (folder / "result.json").is_file():
        return None
    data: dict[str, object] = json.loads((folder / "result.json").read_text())
    spec_file, stl = folder / "part.json", folder / "part.stl"
    spec = _data_hash(json.loads(spec_file.read_text())) if spec_file.is_file() else None
    data["geometry"] = file_hash(stl) if stl.is_file() else None
    data["stale"] = [] if spec == current_spec else ["spec"]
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
