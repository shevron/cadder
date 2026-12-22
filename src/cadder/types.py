"""Basic types shared across cadder. Depends on no other module of the package."""

from enum import Enum
from typing import Literal

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]

#: Held or free along each axis (x, y, z)
Axes = tuple[bool, bool, bool]

#: A handle: a 4×4 transformation matrix marking a position and orientation on a part.
Matrix = list[list[float]]

#: A coordinate axis
Axis = Literal["x", "y", "z"]

#: The coordinate frame a part is analyzed in: its output frame (the STL; for a print, the print
#: bed) or its installed frame (its model frame, where assemblies place it and loads are easiest
#: to state).
Frame = Literal["output", "installed"]


class Side(Enum):
    """Which of a mirrored pair a part or unit is: the left or the right one."""

    LEFT = "left"
    RIGHT = "right"
