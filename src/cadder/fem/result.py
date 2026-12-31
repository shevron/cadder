"""What an FEM check produces: its criteria, its sanity checks and the result they make up."""

from dataclasses import asdict, dataclass, field

from cadder.fem.evaluate import Status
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
    status: Status
    detail: str = ""
    #: relative change of the peak stress from the first to the second mesh (``None``: one mesh)
    mesh_change: float | None = None


@dataclass
class Check:
    """A sanity check of the analysis itself."""

    name: str
    ok: bool
    detail: str
    change: float | None = None  #: the measured change, for a check that compares two meshes


@dataclass(frozen=True)
class SupportPull:
    """How hard a support that isn't push-only pulls on the part in one load case, which only glue can do."""

    force_n: float  #: summed over the faces that pull
    load_share: float | None  #: ``force_n`` over the size of the case's load (``None``: there is no load)
    area_share: float  #: of the support's area


@dataclass
class FemResult:
    """Everything one run produced."""

    part: str
    status: Status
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
    #: the pull of each support that isn't push-only, by load case and support name; it never affects the status
    pulls: dict[str, dict[str, SupportPull]] = field(default_factory=dict)
    #: the result this one is compared with: ``source``, ``finished``, ``status`` and the
    #: ``utilization`` of each criterion (by ``"<criterion> (<case>)"``); empty if there is none
    baseline: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """JSON-ready form."""
        data = asdict(self)
        data["status"] = self.status.value
        for row in data["criteria"]:
            row["status"] = row["status"].value
        return {**data, "summary": summary_of(data)}


def criterion_key(name: str, case: str) -> str:
    """How a criterion is matched between two runs: ``"<criterion> (<case>)"``."""
    return f"{name} ({case})"
