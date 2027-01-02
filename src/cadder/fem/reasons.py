"""Why a FEM result has its status: the one place where a status is derived, and where its causes are put in words.

What limits a verdict is a :class:`Reason` with a stable :class:`Code`. A status is :func:`status_of` its reasons and
nothing else, so the two can't disagree. A remark is a reason without a status: it is reported and changes nothing.

Results stored before there were reasons get them back from what they do say (:func:`rebuilt`).
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from cadder.fem.ccx import Failure
from cadder.fem.evaluate import MARGINAL_FROM, Status, worst

#: ASSUMED: a support that pulls on the part with more than this share of the load is named. It rests on few parts:
#: whole faces held where only screws hold them pulled 1.2 to 6.9 times the load, a pressed foot 0.01, most screws' own
#: patches under 0.5.
PULL_NAMED_FROM = 0.5

Data = Mapping[str, object]
Point = tuple[float, float, float]


class Code(StrEnum):
    """What a reason is, for a program to match."""

    OVER_LIMIT = "over_limit"
    NEAR_LIMIT = "near_limit"
    SLIP = "slip"  #: a screwed joint slips, or nearly
    RAW_PEAK = "raw_peak"
    NOT_CONVERGED = "not_converged"
    UNBALANCED = "unbalanced"
    VOLUME_DIFFERS = "volume_differs"
    COARSE_BESIDE_WELD = "coarse_beside_weld"
    FINE_MESH_NOT_SOLVED = "fine_mesh_not_solved"
    SANITY_CHECK = "sanity_check"  #: a sanity check that this module doesn't know
    NOT_RUN = "not_run"
    MEMBER_NOT_CHECKED = "member_not_checked"
    MEMBER_INCONCLUSIVE = "member_inconclusive"
    TERM_MISSING = "term_missing"
    NOTHING_JUDGED = "nothing_judged"
    UNKNOWN = "unknown"  #: a stored result that doesn't say why
    SUPPORT_PULLS = "support_pulls"
    SOLVER_FAULT = "solver_fault"  #: failed attempts that are no mesh's fault (:data:`SOLVER_FAULTS`)
    SOLVE_FAILED = "solve_failed"  #: other failed attempts


@dataclass(frozen=True)
class Kind:
    """What all reasons of one code share."""

    settle: str  #: what would settle it
    guide: str  #: the section that explains it, as ``cadder help`` takes it


KINDS = {
    Code.OVER_LIMIT: Kind(
        "Look at the picture of that load case and change the part where it governs; if the model holds or loads the "
        "part otherwise than in reality there, correct the model first.",
        "fem verdict",
    ),
    Code.NEAR_LIMIT: Kind(
        "Go through the assumed inputs in the report: if one of them may be worse than assumed, make the part "
        "stronger or stiffer there.",
        "fem verdict",
    ),
    Code.SLIP: Kind(
        "Use more screws, place them nearer to the load's line or further apart, or tighten them more if the material "
        "under their heads takes it; or let a pin or a shoulder take the force, and model that. A higher friction "
        "needs a source.",
        "fem slip of a screwed joint",
    ),
    Code.RAW_PEAK: Kind(
        "Look at that spot in the pictures, and by hand compare the force there over the area it really acts on with "
        "the material's strength: under a screw's head that is the preload over the ring, a real bearing pressure.",
        "fem raw peaks",
    ),
    Code.NOT_CONVERGED: Kind(
        "Repeat it as a diagnostic run with a smaller `--size`: if that converges, the spec needs that "
        "`mesh_size_mm`; if not, look for a load or a support on a very small patch.",
        "fem sanity checks",
    ),
    Code.UNBALANCED: Kind(
        "Don't use its numbers. Compare the report's support reactions with the loads, and repeat it with a finer "
        "mesh; if it stays, the solution itself is wrong, which is a problem of cadder's to report.",
        "fem sanity checks",
    ),
    Code.VOLUME_DIFFERS: Kind(
        "Look at the mesh for what is missing, and repeat it with a finer one.",
        "fem sanity checks",
    ),
    Code.COARSE_BESIDE_WELD: Kind(
        "Give that bond a smaller `mesh_size_mm`.",
        "fem strength beside a weld",
    ),
    Code.FINE_MESH_NOT_SOLVED: Kind(
        "Out of time: allow more with `--ccx-timeout`. Out of memory: a machine with more, or coarser elements where "
        "little happens (a member's own `mesh_size_mm`).",
        "fem memory",
    ),
    Code.SANITY_CHECK: Kind("Read that check in the report before using any number.", "fem sanity checks"),
    Code.NOT_RUN: Kind("Correct what the message names, and run it again.", "fem verdict"),
    Code.MEMBER_NOT_CHECKED: Kind("Check that part, then this assembly check again.", "fem assembly checks"),
    Code.MEMBER_INCONCLUSIVE: Kind(
        "Settle that part's own check first (`cadder fem-summary`).", "fem assembly checks"
    ),
    Code.TERM_MISSING: Kind(
        "Give that part the limit for this load case, or correct the term's name in the assembly check.",
        "fem assembly checks",
    ),
    Code.NOTHING_JUDGED: Kind("Give the assembly check a limit whose terms its members have.", "fem assembly checks"),
    Code.UNKNOWN: Kind("Run the check again: a new result says why.", "fem verdict"),
    Code.SUPPORT_PULLS: Kind(
        "If it stands for a screw, a pin or a base, model it as one and compare; if the face really is glued or "
        "welded, say so in the support's description.",
        "fem pull at the supports",
    ),
    Code.SOLVER_FAULT: Kind(
        "A sound deck does neither, whatever the mesh: report it as a problem of cadder's or CalculiX's, with the "
        "check's `run.log` and, after a crash, the input file kept beside it (`crashed_*.inp`).",
        "fem failed attempts",
    ),
    Code.SOLVE_FAILED: Kind(
        "Bad elements or no convergence: if it happens in each run, look at the mesh and the contacts there. Killed "
        "or out of memory: run fewer things beside it, or use coarser elements where little happens. Out of time: "
        "allow more with `--ccx-timeout`.",
        "fem failed attempts",
    ),
}

#: The failures that are CalculiX's or the deck's, not the mesh's.
SOLVER_FAULTS = (Failure.CRASHED, Failure.REFUSED_DECK)
#: What a failure is called in a count of them (``"4 crashed"``).
FAILURE_WORDS = {
    Failure.CRASHED: "crashed",
    Failure.KILLED: "killed from outside",
    Failure.REFUSED_DECK: "refused the deck",
    Failure.BAD_ELEMENTS: "bad elements",
    Failure.NOT_CONVERGED: "no convergence",
    Failure.OUT_OF_MEMORY: "out of memory",
    Failure.OUT_OF_TIME: "out of time",
    Failure.OTHER: "other failure",
}


@dataclass(frozen=True, kw_only=True)
class Reason:
    """One cause of a status, or a remark."""

    code: Code
    status: Status | None  #: the status it causes; ``None``: none, it is a remark
    why: str  #: one sentence
    criterion: str = ""  #: the criterion or sanity check it is about
    case: str = ""  #: the load case
    value: float | None = None
    limit: float | None = None
    unit: str = ""
    at: Point | None = None  #: where on the part (mm, in the check's frame)
    near: str = ""  #: the load, support, seat or bond closest to that point

    @property
    def settle(self) -> str:
        """What would settle it, in a sentence."""
        return KINDS[self.code].settle

    @property
    def guide(self) -> str:
        """The command that prints the part of the guide that explains it."""
        return f"cadder help {KINDS[self.code].guide}"

    def to_dict(self) -> dict[str, object]:
        """JSON-ready form, without what isn't known. ``status`` is always there (``None``: a remark)."""
        known = {
            "criterion": self.criterion,
            "case": self.case,
            "value": self.value,
            "limit": self.limit,
            "unit": self.unit,
            "at": list(self.at) if self.at else None,
            "near": self.near,
        }
        return {
            "code": self.code.value,
            "status": self.status.value if self.status else None,
            **{key: value for key, value in known.items() if value not in (None, "")},
            "why": self.why,
            "settle": self.settle,
            "guide": self.guide,
        }


def status_of(reasons: Sequence[Reason]) -> Status:
    """The status that ``reasons`` add up to: the worst that one of them causes, PASS without any."""
    return worst([reason.status for reason in reasons if reason.status is not None])


@dataclass(frozen=True)
class RawPeak:
    """The largest stress of all, in the strip beside a load, a support or a bond where strength isn't judged."""

    utilization: float
    at: Point | None = None
    near: str = ""


def of_criterion(
    criterion: str,
    case: str,
    utilization: float,
    value: float,
    limit: float,
    unit: str,
    at: Point | None = None,
    near: str = "",
    raw_peak: RawPeak | None = None,
) -> tuple[Reason, ...]:
    """Why a criterion is no plain PASS: over its limit, or over :data:`MARGINAL_FROM` of it, or the raw peak
    (``raw_peak``) is over it. None if nothing is."""
    where = (criterion, case, utilization, value, limit, unit, at, near)
    if utilization > 1:
        return (_of_limit(Code.OVER_LIMIT, *where),)
    found = [_of_limit(Code.NEAR_LIMIT, *where)] if utilization > MARGINAL_FROM else []
    if raw_peak is not None and raw_peak.utilization > 1:
        found.append(_raw_peak(criterion, case, raw_peak, utilization))
    return tuple(found)


def of_slip(criterion: str, case: str, utilization: float, value: float, limit: float) -> tuple[Reason, ...]:
    """Why a screwed joint is no plain PASS: the force along its face at a screw (``value``, N) is over what friction
    holds there (``limit``), or over :data:`MARGINAL_FROM` of it. Empty if it isn't."""
    if utilization <= MARGINAL_FROM:
        return ()
    slips = utilization > 1
    state = "slips" if slips else f"holds, but with over {MARGINAL_FROM:.0%} of its friction"
    return (
        Reason(
            code=Code.SLIP,
            status=Status.FAIL if slips else Status.MARGINAL,
            why=f"{label(criterion, case)}: the screwed joint {criterion.partition('/')[2]} {state}: {value:.4g} N "
            f"along its face at a screw, where friction holds {limit:.4g} N ({used(utilization)}).",
            criterion=criterion,
            case=case,
            value=value,
            limit=limit,
            unit="N",
            near=f"joint {criterion.partition('/')[2]}",
        ),
    )


def used(utilization: float) -> str:
    """``utilization`` in percent, with decimals only where rounding would put it on a band's edge."""
    for decimals in (0, 1, 2):
        text = f"{utilization:.{decimals}%}"
        if float(text[:-1]) not in (100 * MARGINAL_FROM, 100):
            break
    return text


def _place(at: Point | None, near: str) -> str:
    """``" at (1, 2, 3), nearest to support foot"``, as far as it is known."""
    point = f" at ({', '.join(f'{c:g}' for c in at)})" if at else ""
    return point + (f"{',' if point else ''} nearest to {near}" if near else "")


def _of_limit(
    code: Code,
    criterion: str,
    case: str,
    utilization: float,
    value: float,
    limit: float,
    unit: str,
    at: Point | None,
    near: str,
) -> Reason:
    """A criterion over its limit (``code`` :attr:`Code.OVER_LIMIT`), or near it."""
    over = code is Code.OVER_LIMIT
    state = "is over its limit" if over else f"is within its limit, but over {MARGINAL_FROM:.0%} of it"
    return Reason(
        code=code,
        status=Status.FAIL if over else Status.MARGINAL,
        why=f"{label(criterion, case)} {state}: {used(utilization)}{_place(at, near)}.",
        criterion=criterion,
        case=case,
        value=value,
        limit=limit,
        unit=unit,
        at=at,
        near=near,
    )


def _raw_peak(criterion: str, case: str, peak: RawPeak, judged: float) -> Reason:
    place = _place(peak.at, peak.near) or " (the stored result doesn't say where)"
    value = round(peak.utilization, 3)
    if value <= 1:
        value = round(peak.utilization, 6)  # over the limit by a hair, not at it
    return Reason(
        code=Code.RAW_PEAK,
        status=Status.MARGINAL,
        why=f"{label(criterion, case)}: the raw stress is {used(value)} of the limit{place}, right beside "
        f"a load, a support or a bond, where strength is deliberately not judged; further away it is {used(judged)}.",
        criterion=criterion,
        case=case,
        value=value,
        limit=1.0,
        unit="utilization (failure index × safety factor)",
        at=peak.at,
        near=peak.near,
    )


#: What a failed sanity check means, by how its name starts.
_CHECKS = (
    ("convergence/", Code.NOT_CONVERGED, "the two meshes disagree on how stiff the part is, so neither is trusted"),
    ("equilibrium/", Code.UNBALANCED, "the supports' forces don't balance the loads"),
    ("moment_equilibrium/", Code.UNBALANCED, "the supports' moments don't balance the loads"),
    ("volume", Code.VOLUME_DIFFERS, "the mesh doesn't have the part's volume"),
    (
        "mesh beside ",
        Code.COARSE_BESIDE_WELD,
        "the elements beside the weld are too large for the distance from which strength is judged",
    ),
    (
        "fine mesh solved",
        Code.FINE_MESH_NOT_SOLVED,
        "a criterion is too close to its limit for the coarse mesh to decide, and the finer one was not solved",
    ),
)


def of_check(name: str, detail: str, value: float | None = None, limit: float | None = None, unit: str = "") -> Reason:
    """Why the sanity check ``name``, which failed, makes a result INCONCLUSIVE."""
    code, meaning = next(
        ((code, meaning) for start, code, meaning in _CHECKS if name.startswith(start)),
        (Code.SANITY_CHECK, "a sanity check of the analysis failed"),
    )
    return Reason(
        code=code,
        status=Status.INCONCLUSIVE,
        why=f"{name}: {meaning} ({detail}).",
        criterion=name,
        case=name.partition("/")[2] if code in (Code.NOT_CONVERGED, Code.UNBALANCED) else "",
        value=value,
        limit=limit,
        unit=unit,
    )


def inconclusive(code: Code, why: str, criterion: str = "", case: str = "") -> Reason:
    """A reason for which there is no verdict, in its own words."""
    return Reason(code=code, status=Status.INCONCLUSIVE, why=why, criterion=criterion, case=case)


def not_run(error: str) -> Reason:
    """The check stopped with ``error``."""
    return inconclusive(Code.NOT_RUN, f"The check could not be run: {error.rstrip('.')}.")


def pulling_supports(pulls: object) -> list[dict[str, object]]:
    """The supports that pull on the part with more than :data:`PULL_NAMED_FROM` of the load (``pulls``: a result's,
    by load case and support) and aren't glued, each in the load case where its share is largest (``support``,
    ``case``, ``force_n``, ``load_share``), the largest first."""
    largest: dict[str, dict[str, object]] = {}
    shares: dict[str, float] = {}
    pulls = pulls or {}
    assert isinstance(pulls, Mapping)
    for case, supports in pulls.items():
        for name, pull in supports.items():
            share = pull["load_share"]
            if share is not None and not pull.get("may_pull") and share > max(PULL_NAMED_FROM, shares.get(name, 0.0)):
                shares[name] = share
                largest[name] = {"support": name, "case": case, "force_n": pull["force_n"], "load_share": share}
    return sorted(largest.values(), key=lambda row: -shares[str(row["support"])])


def digits(value: float, count: int) -> str:
    """``value`` with ``count`` significant digits, but all those before the point (never ``1.3e+04``)."""
    return f"{value:.0f}" if abs(value) >= 10**count else f"{value:.{count}g}"


def pull_text(row: Data) -> str:
    """What a support that pulls too hard (a row of :func:`pulling_supports`) does, in words."""
    return (
        f"support {row['support']} pulls {digits(float(row['force_n']), 3)} N on the part, "  # type: ignore[arg-type]
        f"{digits(float(row['load_share']), 2)} times the load ({row['case']}); a screw or a base can only push"  # type: ignore[arg-type]
    )


def of_pulls(pulls: object) -> list[Reason]:
    """The remarks on the supports that pull too hard: they cause no status."""
    return [
        Reason(
            code=Code.SUPPORT_PULLS,
            status=None,
            why=f"{pull_text(row)}. This doesn't affect the verdict.",
            case=str(row["case"]),
            value=float(row["load_share"]),  # type: ignore[arg-type]
            limit=PULL_NAMED_FROM,
            unit="times the load",
            near=f"support {row['support']}",
        )
        for row in pulling_supports(pulls)
    ]


def counted_attempts(attempts: Sequence[Data]) -> list[dict[str, object]]:
    """The failed ``attempts`` (a result's) of the same ``kind``, ``mesh`` and ``case``, with their ``count``."""
    counts = Counter((str(row["kind"]), str(row["mesh"]), str(row["case"])) for row in attempts)
    return [{"kind": kind, "mesh": mesh, "case": case, "count": n} for (kind, mesh, case), n in counts.items()]


def attempts_text(counted: Sequence[Data]) -> str:
    """``"4 failed attempts: 4 crashed (fine mesh, half)"``, of :func:`counted_attempts`."""
    total = sum(int(str(row["count"])) for row in counted)
    each = ", ".join(
        f"{row['count']} {FAILURE_WORDS[Failure(str(row['kind']))]} "
        f"({row['mesh']} mesh{f', {row["case"]}' if row['case'] else ''})"
        for row in counted
    )
    return f"{total} failed attempt{'s' if total > 1 else ''}: {each}"


def of_attempts(attempts: Sequence[Data]) -> list[Reason]:
    """The remarks on the meshes whose solve failed, CalculiX's own faults apart: they cause no status."""
    faults = [row for row in attempts if row["kind"] in SOLVER_FAULTS]
    others = [row for row in attempts if row["kind"] not in SOLVER_FAULTS]
    return [
        Reason(
            code=code,
            status=None,
            why=f"{attempts_text(counted_attempts(rows))}. The result has no numbers from them.",
            value=len(rows),
            unit="failed attempts",
        )
        for code, rows in ((Code.SOLVER_FAULT, faults), (Code.SOLVE_FAILED, others))
        if rows
    ]


def label(name: object, case: object) -> str:
    """A criterion of a load case, in words: ``"<criterion> (<case>)"``, or its name alone if that has the case."""
    return str(name) if not case or str(name).endswith(f"/{case}") else f"{name} ({case})"


# -- results stored before there were reasons ----------------------------------------------------------------------

_OLD_PEAK = re.compile(r"raw peak ([\d.]+) exceeds the limit")
_OLD_POINT = re.compile(r"(?:governs|max) at \(([^()]*)\)")
_OLD_NEAR = re.compile(r" mm from the edge of ([^;]+)")


def rebuilt(data: Data) -> list[Reason]:
    """The reasons of a result stored without them, from its rows, its details and its failed checks. What it doesn't
    say (where a raw peak is) stays unknown, and if its status can't be explained, a reason says that."""
    found: list[Reason] = []
    for row in _rows(data, "criteria"):
        found += _old_criterion(row)
    found += [
        of_check(str(check["name"]), str(check.get("detail", "")), check.get("change"))  # type: ignore[arg-type]
        for check in _rows(data, "checks")
        if not check["ok"]
    ]
    if data.get("error"):
        found.append(not_run(str(data["error"])))
    if data.get("status") and status_of(found) != data["status"]:
        found.append(_unknown(Status(str(data["status"])), "The result"))
    return found + of_pulls(data.get("pulls"))


def _rows(data: Data, name: str) -> list[Data]:
    rows = data.get(name) or []
    assert isinstance(rows, list)
    return rows


def _unknown(status: Status, what: str) -> Reason:
    why = f"{what} is {status.value}, and was stored by a version of cadder that didn't say why."
    return Reason(code=Code.UNKNOWN, status=status, why=why)


def _old_criterion(row: Data) -> list[Reason]:
    """Why a stored criterion has its status: the stored one, as its utilization is rounded."""
    status, detail = Status(str(row["status"])), str(row.get("detail", ""))
    if status is Status.PASS:
        return []
    name, case, utilization = str(row["name"]), str(row["case"]), float(row["utilization"])  # type: ignore[arg-type]
    point, close = _OLD_POINT.search(detail), _OLD_NEAR.search(detail)
    x, y, z = (float(c) for c in point[1].split(",")) if point else (0.0, 0.0, 0.0)
    at = (x, y, z) if point else None
    where = (
        name,
        case,
        utilization,
        float(row["value"]),  # type: ignore[arg-type]
        float(row["limit"]),  # type: ignore[arg-type]
        str(row["unit"]),
        at,
        close[1] if close else "",
    )
    if status is Status.FAIL:
        return [_of_limit(Code.OVER_LIMIT, *where)]
    peak = _OLD_PEAK.search(detail)
    found = (
        [_of_limit(Code.NEAR_LIMIT, *where)]
        if utilization > MARGINAL_FROM or (utilization == MARGINAL_FROM and not peak)
        else []
    )
    if peak:
        found.append(_raw_peak(name, case, RawPeak(float(peak[1])), utilization))
    return found or [_unknown(status, label(name, case))]
