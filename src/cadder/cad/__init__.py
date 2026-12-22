"""cadder's geometry API: solids, 2D shapes and exports, with OpenSCAD semantics.

Parts, hardware and projects import their geometry from here, never from a geometry library
(``build123d`` is imported by the backend modules alone; ruff's TID251 enforces it). The names,
arguments and units are OpenSCAD's: millimeters and degrees, ``center=``, ``d=``/``r=``,
``rotate`` as X-then-Y-then-Z Euler angles, ``.align(4×4 matrix)``. The solids are exact
(OpenCASCADE B-reps, through build123d); see ``docs/design/geometry.md``.
"""

from cadder.cad._errors import BooleanError
from cadder.cad._export import export, export_step
from cadder.cad._occt import (
    Solid,
    circle,
    cube,
    cylinder,
    exact_size,
    hull,
    linear_extrude,
    mirror,
    multmatrix,
    osimport,
    polygon,
    rotate_extrude,
    sphere,
    square,
    translate,
    union,
)
from cadder.cad._occt import paint as color  # its own name is free for the ``color=`` arguments
from cadder.cad._step import StepNode

__all__ = [
    "BooleanError",
    "Solid",
    "StepNode",
    "circle",
    "color",
    "cube",
    "cylinder",
    "exact_size",
    "export",
    "export_step",
    "hull",
    "linear_extrude",
    "mirror",
    "multmatrix",
    "osimport",
    "polygon",
    "rotate_extrude",
    "sphere",
    "square",
    "translate",
    "union",
]
