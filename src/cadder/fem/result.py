"""What an FEM check produces: its criteria, its sanity checks and the result they make up."""

from dataclasses import asdict, dataclass, field

from cadder.fem.ccx import Failure
from cadder.fem.evaluate import Status
from cadder.fem.reasons import Reason, not_run, of_attempts, of_check, of_pulls, status_of
from cadder.fem.summary import summary_of


@dataclass
class Criterion:
    """One checked criterion of one load case."""

    name: str
    case: str
    value: float
    limit: float
    unit: str
    utilization: float
    #: why it is no plain PASS; :attr:`status` follows from them
    reasons: tuple[Reason, ...] = ()
    detail: str = ""
    #: relative change of the peak stress from the first to the second mesh (``None``: one mesh)
    mesh_change: float | None = None

    @property
    def status(self) -> Status:
        """Its outcome."""
        return status_of(self.reasons)


@dataclass
class Check:
    """A sanity check of the analysis itself."""

    name: str
    ok: bool
    detail: str
    change: float | None = None  #: the measured change, for a check that compares two meshes
    value: float | None = None  #: what was measured, where it is one number
    limit: float | None = None  #: the most that ``value`` may be
    unit: str = ""


@dataclass(frozen=True)
class SupportPull:
    """How hard a support that isn't push-only pulls on the part in one load case, which only glue can do."""

    force_n: float  #: summed over the faces that pull
    load_share: float | None  #: ``force_n`` over the size of the case's load (``None``: there is no load)
    area_share: float  #: of the support's area
    may_pull: bool = False  #: a joint says that the face is glued


@dataclass(frozen=True)
class JointResult:
    """What a joint of the specification was made into, and what it carries."""

    kind: str  #: its class, such as ``"Screwed"``
    made_of: str  #: what its supports were made from
    supports: list[str]  #: their names, as in the reactions and pulls
    reactions: dict[str, list[float]]  #: the force it puts on the part (N), by load case


@dataclass(frozen=True)
class FailedAttempt:
    """A mesh whose solve failed. None of its numbers are in the result."""

    mesh: str  #: ``"rough"``, ``"coarse"`` or ``"fine"``
    tets: int
    case: str  #: the load case that failed first (``""``: none in particular, as when the mesh is too large)
    kind: Failure
    error: str
    seconds: float  #: wall time it took, meshing and waiting for memory included
    kept_input: str = ""  #: the input file of a crash, kept in the check's results folder


@dataclass
class FemResult:
    """Everything one run produced."""

    part: str
    criteria: list[Criterion] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)
    mesh: dict[str, object] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    pictures: list[str] = field(default_factory=list)
    seconds: float = 0.0
    finished: str = ""  #: local date and time the run ended (ISO)
    #: ``False`` for a quick run (``--quick``): a coarse look at the design, never a verdict
    official: bool = True
    #: why the check could not be run (a solver or spec error); empty if it ran
    error: str = ""
    #: each support's reaction on the part (N, the force it puts on the part), by load case and
    #: support name, and each held rigid body's (``"rigid body <name>"``)
    reactions: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    #: the couple each support puts on the part (N·mm) about the middle of the faces in its region,
    #: by load case and support name
    couples: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    #: the joints of the spec, by name (:mod:`cadder.joints`)
    joints: dict[str, JointResult] = field(default_factory=dict)
    #: the pull of each support that isn't push-only, by load case and support name; it never affects the status
    pulls: dict[str, dict[str, SupportPull]] = field(default_factory=dict)
    #: the meshes whose solve failed, in order, whatever was done then; they never affect the status
    failed_attempts: list[FailedAttempt] = field(default_factory=list)
    #: the result this one is compared with: ``source``, ``finished``, ``status`` and the
    #: ``utilization`` of each criterion (by ``"<criterion> (<case>)"``); empty if there is none
    baseline: dict[str, object] = field(default_factory=dict)

    @property
    def reasons(self) -> list[Reason]:
        """Why it is no plain PASS: of its criteria, its failed checks and its error; and the remarks, which
        cause no status."""
        found = [reason for criterion in self.criteria for reason in criterion.reasons]
        found += [of_check(c.name, c.detail, c.value, c.limit, c.unit) for c in self.checks if not c.ok]
        if self.error:
            found.append(not_run(self.error))
        found += of_pulls({case: {n: asdict(p) for n, p in row.items()} for case, row in self.pulls.items()})
        return found + of_attempts([asdict(attempt) for attempt in self.failed_attempts])

    @property
    def status(self) -> Status:
        """The verdict: the worst that one of its :attr:`reasons` causes."""
        return status_of(self.reasons)

    def to_dict(self) -> dict[str, object]:
        """JSON-ready form."""
        fields = asdict(self)
        for row, criterion in zip(fields["criteria"], self.criteria, strict=True):
            del row["reasons"]  # they are all in the result's own
            row["status"] = criterion.status.value
        data = {
            "part": fields.pop("part"),
            "status": self.status.value,
            "reasons": [reason.to_dict() for reason in self.reasons],
            **fields,
        }
        return {**data, "summary": summary_of(data)}


def criterion_key(name: str, case: str) -> str:
    """How a criterion is matched between two runs: ``"<criterion> (<case>)"``."""
    return f"{name} ({case})"
