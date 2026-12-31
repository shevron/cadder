"""Checking assemblies: the sum of the members' FEM displacements plus the play between them.

Works on the members' recorded results (``fem/results/<part>/result.json``), so the parts must
have been checked first, and their verdicts must be current (the verdicts file says which spec and
geometry each result belongs to). See :class:`cadder.assembly.AssemblyCheck`.
"""

import datetime
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from cadder.assembly import AssemblyCheck
from cadder.fem import verdicts as verdict_file
from cadder.fem.evaluate import Status
from cadder.fem.reasons import Code, Reason, inconclusive, of_criterion, status_of
from cadder.fem.summary import reason_lines
from cadder.part import MaterialPart


@dataclass
class AssemblyRow:
    """One limit of one load case: the terms, their sum and the verdict."""

    name: str
    case: str
    terms: list[tuple[str, float]]
    total: float
    limit: float
    utilization: float
    #: why it is no plain PASS; :attr:`status` follows from them
    reasons: tuple[Reason, ...] = ()

    @property
    def status(self) -> Status:
        """Its outcome."""
        return status_of(self.reasons)


@dataclass
class AssemblyResult:
    """The outcome of an assembly check."""

    assembly: str
    rows: list[AssemblyRow] = field(default_factory=list)
    #: why it can't be judged, or not in full
    missing: list[Reason] = field(default_factory=list)

    @property
    def reasons(self) -> list[Reason]:
        """Why it is no plain PASS."""
        return [reason for row in self.rows for reason in row.reasons] + self.missing

    @property
    def status(self) -> Status:
        """The verdict: the worst that one of its :attr:`reasons` causes."""
        return status_of(self.reasons)

    @property
    def notes(self) -> list[str]:
        """What is missing, in words."""
        return [reason.why for reason in self.missing]

    def to_dict(self) -> dict[str, object]:
        """JSON-ready form."""
        return {
            "assembly": self.assembly,
            "status": self.status.value,
            "reasons": [reason.to_dict() for reason in self.reasons],
            "rows": [
                {
                    "name": r.name,
                    "case": r.case,
                    "terms": [{"term": d, "mm": v} for d, v in r.terms],
                    "total_mm": r.total,
                    "limit_mm": r.limit,
                    "utilization": r.utilization,
                    "status": r.status.value,
                }
                for r in self.rows
            ],
            "notes": self.notes,
        }


def _base(parts: Mapping[str, MaterialPart], name: str) -> str:
    """The part whose check applies to ``name`` (itself, or the original of a mirror image)."""
    return parts[name].mirror_of or name


def _member_values(results: Path, base: str) -> dict[tuple[str, str], float]:
    """(criterion name, load case) → value, from a part's recorded result."""
    path = results / base / "result.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    return {(c["name"], c["case"]): float(c["value"]) for c in data.get("criteria", [])}


def check_assembly(
    assembly: AssemblyCheck,
    parts: Mapping[str, MaterialPart],
    results: Path,
    verdicts: Path | None = None,
) -> AssemblyResult:
    """Sum the members' displacements and the rigid terms per limit and load case; judge them."""
    values: dict[str, dict[tuple[str, str], float]] = {}
    missing: list[Reason] = []
    for member in assembly.members:
        base = _base(parts, member)
        values[member] = _member_values(results, base)
        if not values[member]:
            why = f"{member}: no recorded FEM result under {results / base}; run it first"
            missing.append(inconclusive(Code.MEMBER_NOT_CHECKED, why))
    if missing:
        return AssemblyResult(assembly.name, missing=missing)
    recorded = _recorded(verdicts)
    for member in assembly.members:
        entry = recorded.get(_base(parts, member))
        if entry is not None and entry.get("verdict") == "INCONCLUSIVE":
            missing.append(inconclusive(Code.MEMBER_INCONCLUSIVE, f"{member}: its own check was inconclusive"))
    cases = sorted({case for v in values.values() for _, case in v})
    rows = []
    for limit in assembly.limits:
        for case in cases:
            terms: list[tuple[str, float]] = []
            complete = True
            for term in limit.terms:
                if term.part is None:
                    terms.append((term.description, term.rigid_mm))
                    continue
                value = values[term.part].get((term.criterion or "", case))
                if value is None:
                    complete = False
                    why = f"{term.part} has no {term.criterion} for load case {case}"
                    missing.append(inconclusive(Code.TERM_MISSING, why, limit.name, case))
                    break
                terms.append((term.description, value))
            if not complete:
                continue
            total = sum(v for _, v in terms)
            utilization = total / limit.limit_mm
            rows.append(
                AssemblyRow(
                    limit.name, case, terms, total, limit.limit_mm, utilization,
                    of_criterion(limit.name, case, utilization, round(total, 4), limit.limit_mm, "mm"),
                )
            )  # fmt: skip
    if not rows and not missing:
        missing.append(inconclusive(Code.NOTHING_JUDGED, "no limit of the assembly check was judged"))
    return AssemblyResult(assembly.name, rows, missing)


def markdown(assembly: AssemblyCheck, result: AssemblyResult) -> str:
    """The report: verdict and, per limit and load case, every term of the sum."""
    lines = [
        f"# Assembly check: {assembly.name}",
        "",
        assembly.description,
        "",
        f"**Verdict: {result.status.value}**",
        "",
        *(f"- {text}" for text in reason_lines([r.to_dict() for r in result.reasons])),
        *([""] if result.reasons else []),
        "| Limit | Load case | Total | Limit | Used | Status |",
        "|---|---|---|---|---|---|",
    ]
    for r in result.rows:
        lines.append(
            f"| {r.name} | {r.case} | {r.total:.3f} | {r.limit:g} mm | {r.utilization:.0%} | {r.status.value} |"
        )
    lines += ["", "## Terms (mm)", ""]
    for r in result.rows:
        parts = "; ".join(f"{d} {v:.3f}" for d, v in r.terms)
        lines.append(f"- {r.name} ({r.case}): {parts}")
    lines += ["", "## Notes", ""]
    lines += [f"- {n}" for n in result.notes] or ["- none"]
    lines += ["", f"Source: {assembly.source}", ""]
    return "\n".join(lines)


def _recorded(path: Path | None) -> dict[str, dict[str, str]]:
    """The verdicts file's entries."""
    return verdict_file.read(path)


def _hashed_data(assembly: AssemblyCheck, parts: Mapping[str, MaterialPart], verdicts: Path) -> list[object]:
    """What an assembly's verdict depends on: its definition and its members' verdicts."""
    recorded = _recorded(verdicts)
    members = {m: recorded.get(_base(parts, m), {}) for m in assembly.members}
    return [assembly.to_dict(), members]


def update_verdicts(
    path: Path, assembly: AssemblyCheck, parts: Mapping[str, MaterialPart], result: AssemblyResult
) -> None:
    """Record the verdict of ``assembly`` next to the parts' (kept in the same sorted file)."""
    entry = {
        "verdict": result.status.value,
        "date": datetime.date.today().isoformat(),
        "spec": verdict_file.data_hash(_hashed_data(assembly, parts, path)),
    }
    verdict_file.record(path, assembly.name, entry)


def run_assemblies(
    checks: Mapping[str, AssemblyCheck],
    names: list[str],
    parts: Mapping[str, MaterialPart],
    out_dir: Path,
    verdicts: Path | None,
    record: bool = True,
    log: Callable[[str], None] = print,
) -> list[AssemblyResult]:
    """Check the named assembly checks from the members' recorded results; write the reports."""
    results = []
    for name in names:
        assembly = checks[name]
        result = check_assembly(assembly, parts, out_dir, verdicts)
        folder = out_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "report.md").write_text(markdown(assembly, result))
        (folder / "result.json").write_text(json.dumps(result.to_dict(), indent=2))
        if verdicts is not None and record:
            update_verdicts(verdicts, assembly, parts, result)
        log(f"{name}: {result.status.value}; report: {folder / 'report.md'}")
        for text in reason_lines([r.to_dict() for r in result.reasons]):
            log(f"  {text}")
        results.append(result)
    return results


def assembly_status_lines(
    assemblies: Mapping[str, AssemblyCheck], parts: Mapping[str, MaterialPart], verdicts: Path
) -> list[str]:
    """One line per assembly: its last verdict, and whether a member's verdict changed since."""
    recorded = _recorded(verdicts)
    lines = []
    for name, assembly in assemblies.items():
        entry = recorded.get(name)
        if entry is None:
            state = "never checked"
        elif not verdict_file.is_current(entry.get("spec"), _hashed_data(assembly, parts, verdicts)):
            state = f"STALE (a member or the assembly changed since {entry['date']}; was {entry['verdict']})"
        else:
            state = f"{entry['verdict']} ({entry['date']})"
        lines.append(f"{'assembly ' + name:<28} {state}")
    return lines
