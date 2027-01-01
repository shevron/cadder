"""The short form of a FEM result: verdict, governing criterion, what changed, what to doubt.

:func:`summary_of` condenses a result's data (``result.json``) into a flat dictionary; the runner
stores it as the result's ``summary`` key and the report starts with it, so nobody parses
Markdown to find the verdict. :func:`line` is its one-line text (a passing part costs about
25 tokens) and :func:`block` the ten lines ``cadder fem`` ends with.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

from cadder.fem.reasons import (
    Code,
    attempts_text,
    counted_attempts,
    label,
    pull_text,
    pulling_supports,
    rebuilt,
    used,
)

#: The mesher that needs no mention.
DEFAULT_MESHER = "gmsh"
#: Criteria shown in a block: those used at least this much (at most :data:`BLOCK_CRITERIA`).
SHOWN_FROM, BLOCK_CRITERIA = 0.6, 5
#: How many criteria a reason names besides the worst.
OTHERS_NAMED = 3

Data = Mapping[str, object]


def _key(name: object, case: object) -> str:
    """How a criterion is matched between runs: ``"<criterion> (<case>)"``."""
    return f"{name} ({case})"


def _criteria(data: Data) -> list[Data]:
    rows = data.get("criteria") or []
    assert isinstance(rows, list)
    return rows


def _change(data: Data, criteria: Sequence[Data]) -> dict[str, object] | None:
    """The utilization that moved most since the baseline run: ``source``, ``criterion``,
    ``before``, ``now`` and ``delta``; ``None`` if there is no baseline or nothing moved."""
    baseline = data.get("baseline")
    if not isinstance(baseline, Mapping) or not baseline:
        return None
    before = baseline["utilization"]
    assert isinstance(before, Mapping)
    moved = [
        (float(c["utilization"]) - float(before[k]), k, float(before[k]), float(c["utilization"]))  # type: ignore[arg-type]
        for c in criteria
        if (k := _key(c["name"], c["case"])) in before
    ]
    moved = [m for m in moved if round(m[0], 2) != 0]
    if not moved:
        return None
    delta, key, was, now = max(moved, key=lambda m: abs(m[0]))
    return {
        "source": baseline.get("source", ""),
        "criterion": key,
        "before": round(was, 3),
        "now": round(now, 3),
        "delta": round(delta, 3),
    }


def _mesh_change(criteria: Sequence[Data]) -> dict[str, object] | None:
    """The largest change of a strength criterion from the first to the second mesh."""
    changes = [(float(c["mesh_change"]), c) for c in criteria if c.get("mesh_change") is not None]  # type: ignore[arg-type]
    if not changes:
        return None
    change, row = max(changes, key=lambda m: abs(m[0]))
    return {"criterion": _key(row["name"], row["case"]), "change": round(change, 3)}


def _convergence(checks: Sequence[Data]) -> float | None:
    """The largest compliance change between the two meshes (``None``: a single mesh)."""
    changes = [float(c["change"]) for c in checks if c.get("change") is not None]  # type: ignore[arg-type]
    return round(max(changes), 4) if changes else None


def _reasons(data: Data) -> list[dict[str, object]]:
    """The result's reasons, or for one stored without them, what it still tells."""
    stored_ones = data.get("reasons")
    return list(stored_ones) if isinstance(stored_ones, list) else [r.to_dict() for r in rebuilt(data)]


def _excess(reason: Data) -> float:
    """How far a reason's value is beyond its limit, as their ratio (0 without them)."""
    value, limit = reason.get("value"), reason.get("limit")
    return float(value) / float(limit) if value is not None and limit else 0.0  # type: ignore[arg-type]


def grouped(reasons: Sequence[Data]) -> list[dict[str, object]]:
    """One reason of each code, the worst, with the criteria (for a remark, the places) of the ``others``; those that
    cause the worst status first, remarks last."""
    by_code: dict[object, list[Data]] = {}
    for reason in sorted(reasons, key=_excess, reverse=True):
        by_code.setdefault(reason["code"], []).append(reason)
    found = [
        {
            **first,
            **(
                {"others": [label(r.get("criterion") or r.get("near", ""), r.get("case", "")) for r in rest]}
                if rest
                else {}
            ),
        }
        for first, *rest in by_code.values()
    ]
    order = ["INCONCLUSIVE", "FAIL", "MARGINAL", None]
    return sorted(found, key=lambda reason: order.index(reason["status"]))  # type: ignore[arg-type]


def summary_of(data: Data) -> dict[str, object]:
    """The summary of one result's data (:meth:`cadder.fem.result.FemResult.to_dict`, or its
    ``result.json``). Keys: ``part``, ``verdict``, ``governing`` (its criterion row, or ``None``),
    ``passing`` and ``criteria`` (counts), ``change`` (what moved most since the baseline run),
    ``mesh_change`` (the same between the two meshes), ``convergence`` (the compliance change
    between them), ``failed_checks`` (names), ``reasons`` (why it is no plain PASS,
    :func:`grouped`), ``joints`` (each one's kind, by name), ``pulling_supports`` (those that pull on the part
    too hard for a screw or a base; they don't affect the verdict), ``failed_attempts`` (the meshes whose solve
    failed, :func:`~cadder.fem.reasons.counted_attempts`; nor do they), ``mesher``, ``sheet`` (the governing case's
    overview picture, relative to the result's folder; ``None`` if not drawn)."""
    criteria = _criteria(data)
    checks = data.get("checks") or []
    assert isinstance(checks, list)
    top = max(criteria, key=lambda c: float(c["utilization"]), default=None)  # type: ignore[arg-type]
    pictures = data.get("pictures") or []
    sheet = f"viz/{top['case']}_sheet.png" if top and f"viz/{top['case']}_sheet.png" in pictures else None  # type: ignore[operator]
    mesh = data.get("mesh") or {}
    assert isinstance(mesh, Mapping)
    attempts = data.get("failed_attempts") or []
    assert isinstance(attempts, list)
    joints = data.get("joints") or {}
    assert isinstance(joints, Mapping)
    return {
        "part": data.get("part", ""),
        "verdict": data.get("status", ""),
        "governing": {k: top[k] for k in ("name", "case", "value", "limit", "unit", "utilization")} if top else None,
        "passing": sum(c["status"] == "PASS" for c in criteria),
        "criteria": len(criteria),
        "change": _change(data, criteria),
        "mesh_change": _mesh_change(criteria),
        "convergence": _convergence(checks),
        "failed_checks": [c["name"] for c in checks if not c["ok"]],
        "reasons": grouped(_reasons(data)),
        "joints": {name: joint["kind"] for name, joint in joints.items()},
        "pulling_supports": pulling_supports(data.get("pulls")),
        "failed_attempts": counted_attempts(attempts),
        "mesher": mesh.get("mesher", ""),
        "sheet": sheet,
    }


def stored(data: Data) -> dict[str, object]:
    """The summary in a result's data, or computed for a result written before there was one; one written before it
    had reasons gets them."""
    summary = data.get("summary")
    if not isinstance(summary, Mapping):
        return summary_of(data)
    return dict(summary) if "reasons" in summary else {**summary, "reasons": grouped(_reasons(data))}


def _percent(value: float) -> str:
    return f"{value:+.0%}".replace("-0%", "+0%")


def _state(info: Data) -> str:
    stale = info.get("stale")
    return f"STALE({'+'.join(stale)})" if stale else "fresh"  # type: ignore[arg-type]


def _why(info: Data) -> str:
    """What causes the verdict, in a few words: the codes, and what the rest of the line doesn't say."""
    top = info["governing"]
    governing = _key(top["name"], top["case"]) if isinstance(top, Mapping) else ""
    parts = []
    for reason in _group_rows(info):
        if reason["status"] != info["verdict"]:
            continue
        text = str(reason["code"])
        name, case = reason.get("criterion", ""), reason.get("case", "")
        if reason["code"] == Code.RAW_PEAK:
            place = f" beside {reason['near']}" if reason.get("near") else ""
            text += f", {used(float(reason['value']))} of the limit{place}, where strength is not judged"  # type: ignore[arg-type]
        elif reason["code"] in (Code.NOT_RUN, Code.UNKNOWN):
            text += f", {reason['why']}"
        if reason["code"] in (Code.RAW_PEAK, Code.NEAR_LIMIT) and _key(name, case) != governing:
            text += f" ({label(name, case)})"
        others = reason.get("others")
        parts.append(text + (f" (+{len(others)} more)" if isinstance(others, list) else ""))
    return "; ".join(parts)


def _group_rows(info: Data) -> list[Data]:
    """The grouped reasons of a summary."""
    rows = info.get("reasons") or []
    assert isinstance(rows, list)
    return rows


def _reason_line(reason: Data) -> str:
    """A grouped reason in full: its code, why, what would settle it, and where the guide explains it."""
    others = reason.get("others") or []
    assert isinstance(others, list)
    more = ", ".join(others[:OTHERS_NAMED]) + (", ..." if len(others) > OTHERS_NAMED else "")
    also = f" Also {len(others)} more: {more}." if others else ""
    start = f"why {reason['status']}: {reason['code']}. " if reason["status"] else f"remark: {reason['code']}. "
    return f"{start}{reason['why']}{also} To settle it: {reason['settle']} ({reason['guide']})"


def reason_lines(reasons: Sequence[Data]) -> list[str]:
    """``reasons`` in full, a line per code (see :func:`grouped`)."""
    return [_reason_line(reason) for reason in grouped(reasons)]


def line(info: Data) -> str:
    """One line for a result: ``info`` is its :func:`stored` summary plus ``name`` and ``stale``
    (the inputs that changed since: a list), and ``official`` (False: a diagnostic run's result).
    Quiet things are left out: a mesh change under 25 %, a clean convergence, gmsh, the picture of a
    passing part."""
    verdict = info["verdict"]
    if info.get("no_result"):
        return f"{info['name']}  no result yet"
    parts = [f"{info['name']}  {verdict}  {_state(info)}"]
    top = info["governing"]
    if isinstance(top, Mapping):
        parts.append(f"{top['name']} ({top['case']}) {float(top['utilization']):.0%}")
    parts.append(f"{info['passing']}/{info['criteria']} pass")
    if why := _why(info):
        parts.append(f"why: {why}")
    change = info.get("change")
    if isinstance(change, Mapping):
        parts.append(f"{_percent(float(change['delta']))} {change['criterion']} since {change['source']}")
    mesh = info.get("mesh_change")
    if isinstance(mesh, Mapping) and abs(float(mesh["change"])) > 0.1:
        parts.append(f"peak {_percent(float(mesh['change']))} between meshes ({mesh['criterion']})")
    convergence = info.get("convergence")
    if convergence is not None and float(convergence) > 0.02:  # type: ignore[arg-type]
        parts.append(f"convergence {float(convergence):.1%}")  # type: ignore[arg-type]
    failed = info.get("failed_checks")
    if failed:
        parts.append(f"FAILED checks: {', '.join(failed)}")  # type: ignore[arg-type]
    pulling = info.get("pulling_supports") or []
    assert isinstance(pulling, list)
    if pulling:
        parts.append(pull_text(pulling[0]) + (f" (and {len(pulling) - 1} more)" if len(pulling) > 1 else ""))
    attempts = info.get("failed_attempts") or []
    assert isinstance(attempts, list)
    if attempts:
        parts.append(attempts_text(attempts))
    if info.get("mesher") not in ("", DEFAULT_MESHER):
        parts.append(f"mesher {info['mesher']}")
    if info.get("quick"):
        parts.append("QUICK RUN, NOT A VERDICT")
    elif not info.get("official", True):
        parts.append("diagnostic, not official")
    if verdict != "PASS" and info.get("sheet"):
        parts.append(f"picture {info['sheet']}")
    return "  |  ".join(parts)


def block(info: Data, rows: Sequence[Data], folder: Path) -> str:
    """The summary ``cadder fem`` ends a part with: its :func:`line`, the criteria that matter
    (``rows``: the result's criteria rows; used from :data:`SHOWN_FROM`, at most
    :data:`BLOCK_CRITERIA`, the highest first), its reasons, and where to read more."""
    out = [line(info)]
    shown = sorted(rows, key=lambda c: -float(c["utilization"]))  # type: ignore[arg-type]
    for c in [c for c in shown if float(c["utilization"]) >= SHOWN_FROM][:BLOCK_CRITERIA]:  # type: ignore[arg-type]
        out.append(f"  {c['name']} ({c['case']}): {float(c['utilization']):.0%} {c['status']}")  # type: ignore[arg-type]
    for reason in _group_rows(info):
        if reason["status"]:
            out.append(f"  {_reason_line(reason)}")
        else:  # the line above says why
            out.append(f"  {reason['code']}, a remark: {reason['settle']} ({reason['guide']})")
    joints = info.get("joints") or {}
    assert isinstance(joints, Mapping)
    if joints:
        out.append(f"  held by: {', '.join(f'{name} ({kind})' for name, kind in joints.items())}")
    out.append(f"  report: {folder / 'report.md'}; log: {folder / 'run.log'}")
    return "\n".join(out)


def markdown(summary: Data) -> list[str]:
    """The lines a report starts with: the summary as a short list (the same keys as
    ``result.json``'s ``summary``)."""
    lines = [f"- verdict: {summary['verdict']}; {summary['passing']} of {summary['criteria']} criteria pass"]
    top = summary["governing"]
    if isinstance(top, Mapping):
        lines.append(f"- governing: {top['name']} ({top['case']}), {float(top['utilization']):.0%} of its limit")
    change = summary["change"]
    if isinstance(change, Mapping):
        lines.append(
            f"- largest change since {change['source']}: {change['criterion']} {_percent(float(change['delta']))}"
        )
    mesh = summary["mesh_change"]
    if isinstance(mesh, Mapping):
        lines.append(f"- peak stress between the meshes: {_percent(float(mesh['change']))} ({mesh['criterion']})")
    if summary["convergence"] is not None:
        lines.append(f"- convergence (compliance, between the meshes): {float(summary['convergence']):.1%}")  # type: ignore[arg-type]
    if summary["failed_checks"]:
        lines.append(f"- failed sanity checks: {', '.join(summary['failed_checks'])}")  # type: ignore[arg-type]
    joints = summary.get("joints") or {}
    assert isinstance(joints, Mapping)
    if joints:
        lines.append(f"- held by: {', '.join(f'{name} ({kind})' for name, kind in joints.items())}")
    return lines + [f"- {_reason_line(reason)}" for reason in _group_rows(summary)]


def elapsed_text(seconds: float) -> str:
    """``seconds`` as ``1h02m``, ``3m05s`` or ``12s``."""
    whole = int(seconds)
    if whole >= 3600:
        return f"{whole // 3600}h{whole % 3600 // 60:02d}m"
    return f"{whole // 60}m{whole % 60:02d}s" if whole >= 60 else f"{whole}s"
