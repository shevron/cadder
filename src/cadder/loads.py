"""FEM loads of belt drives: a stepper motor on its mount and the belt runs it pulls.

Forces in N, torques in N·mm, lengths in mm. A project states its own (usually ASSUMED) values
once, as instances of these classes, and its parts' load cases read them.
"""

from dataclasses import dataclass

from cadder.geometry import lever_couple
from cadder.hardware import PULLEY_SPEC
from cadder.part import Force, Load, Moment, RigidLoad
from cadder.regions import Region
from cadder.types import Vec3

#: Standard gravity (m/s²): a mass in kg times ``G`` is its weight in N
G = 9.80665


@dataclass(frozen=True)
class MotorLoads:
    """A stepper motor driving a belt through a pulley."""

    stall_torque: float  #: holding torque (N·mm): the most a jam can add
    weight: float  #: N
    pulley_radius: float = PULLEY_SPEC.pitch_dia / 2  #: pitch radius of the drive pulley

    @property
    def jam_share(self) -> float:
        """Extra tension on the driven run of a belt at stall: torque / radius, half per run."""
        return self.stall_torque / self.pulley_radius / 2


@dataclass(frozen=True)
class BeltLoads:
    """Tension of one belt run."""

    preload_n: float  #: set when tensioning; acts continuously
    dynamic_n: float  #: added on the driven run at a jam (e.g. :attr:`MotorLoads.jam_share`)

    @property
    def peak_n(self) -> float:
        """Tension of the most loaded run at a jam."""
        return self.preload_n + self.dynamic_n


def motor_loads(
    region: Region,
    motor: MotorLoads,
    belt: BeltLoads,
    jam: bool,
    pulley_point: Vec3,
    region_point: Vec3,
    pull: Vec3,
    shaft: Vec3,
    couples: bool = True,
) -> list[Load]:
    """Loads a belt-driving motor puts on the faces of ``region`` (its seat on the mount, or the
    part under the mount): the radial pull of two belt runs (a unit vector ``pull`` toward the
    idler) moved from the pulley to ``region_point``, the motor's weight (down, -z), and at a
    jam the stall torque about the unit vector ``shaft``. With ``couples=False`` only the forces
    are returned (for a region on a clamped joint, which carries the couples through its bolts:
    a linear distribution would pull on a contact that can only push)."""
    run = belt.peak_n if jam else belt.preload_n
    force = (2 * run * pull[0], 2 * run * pull[1], 2 * run * pull[2])
    arm = (
        pulley_point[0] - region_point[0],
        pulley_point[1] - region_point[1],
        pulley_point[2] - region_point[2],
    )
    loads: list[Load] = [Force(region, force)]
    if couples:
        loads.append(Moment(region, lever_couple(arm, force)))
    loads.append(Force(region, (0.0, 0.0, -motor.weight)))
    if jam and couples:
        torque = motor.stall_torque
        loads.append(Moment(region, (torque * shaft[0], torque * shaft[1], torque * shaft[2])))
    return loads


def motor_rigid_loads(
    body: str,
    motor: MotorLoads,
    belt: BeltLoads,
    jam: bool,
    pull: Vec3,
    shaft: Vec3,
    mass_center: Vec3,
) -> list[Load]:
    """Loads of a belt-driving motor modeled as a :class:`~cadder.part.RigidBody` (``body``) whose
    reference is the pulley's belt center: the radial pull of two belt runs there (a unit vector
    ``pull`` toward the idler), the motor's weight (down, -z) at ``mass_center``, and at a jam the
    stall torque about the unit vector ``shaft``."""
    run = belt.peak_n if jam else belt.preload_n
    loads: list[Load] = [
        RigidLoad(body, force=(2 * run * pull[0], 2 * run * pull[1], 2 * run * pull[2])),
        RigidLoad(body, force=(0.0, 0.0, -motor.weight), point=mass_center),
    ]
    if jam:
        torque = motor.stall_torque
        loads.append(RigidLoad(body, moment=(torque * shaft[0], torque * shaft[1], torque * shaft[2])))
    return loads
