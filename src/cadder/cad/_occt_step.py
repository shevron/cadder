"""STEP files from the OpenCASCADE backend: parts and assemblies with names, colors and placements.

Written through OpenCASCADE's XCAF document, which build123d's own STEP export does not use for
this: the face colors of a :class:`~cadder.cad._occt.Solid` become one style per face, an
assembly's instances share the shape of their part (one B-rep in the file, however many
placements), and every part and instance carries its name.
"""

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.collections import Sequence_TDF_Label
from OCP.gp import gp_Trsf
from OCP.IFSelect import IFSelect_RetDone
from OCP.Message import Message
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from cadder.cad._b3d import b3d
from cadder.cad._occt import RGBA, Solid, _key, parse_color
from cadder.cad._step import StepNode
from cadder.types import Matrix


@contextlib.contextmanager
def _quiet() -> Iterator[None]:
    """Keep OpenCASCADE's transfer statistics off standard output."""
    messenger = Message.DefaultMessenger_s()
    printers = list(messenger.Printers())
    messenger.ChangePrinters().Clear()
    try:
        yield
    finally:
        for printer in printers:
            messenger.AddPrinter(printer)


def _new_document() -> TDocStd_Document:
    document = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    XCAFApp_Application.GetApplication_s().NewDocument(TCollection_ExtendedString("MDTV-XCAF"), document)
    return document


def _name(label: TDF_Label, name: str) -> None:
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))


def _location(matrix: Matrix | None) -> TopLoc_Location:
    if matrix is None:
        return TopLoc_Location()
    array = np.asarray(matrix, dtype=float)
    transform = gp_Trsf()
    transform.SetValues(*(float(v) for v in array[:3, :4].ravel()))
    return TopLoc_Location(transform)


def write_step(root: StepNode, path: str | Path) -> None:
    """Write the tree under ``root`` to ``path`` as STEP (millimeters)."""
    document = _new_document()
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    parts: dict[Any, TDF_Label] = {}

    def part_label(node: StepNode) -> TDF_Label:
        assert node.solid is not None
        solid = node.solid
        if node.color:  # colors belong to the shape: a repainted instance needs a copy of its own
            copy = b3d.Shape.cast(BRepBuilderAPI_Copy(solid.shape.wrapped, True).Shape())
            solid = Solid(copy).color(node.color)
        key = (node.key if node.key is not None else id(node.solid), node.color)
        if key not in parts:
            solid = solid.baked()
            label = shapes.AddShape(solid.shape.wrapped, False)
            _name(label, node.product or node.name)
            for face in solid.shape.faces():
                rgba: RGBA | None = solid._colors.get(_key(face))
                if rgba is not None:
                    color = Quantity_Color(rgba[0], rgba[1], rgba[2], Quantity_TOC_sRGB)
                    colors.SetColor(face.wrapped, color, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
            parts[key] = label
        return parts[key]

    def build(node: StepNode) -> TDF_Label:
        if node.solid is not None:
            return part_label(node)
        assembly = shapes.NewShape()
        _name(assembly, node.name)
        for child in node.children:
            instance = shapes.AddComponent(assembly, build(child), _location(child.placement))
            _name(instance, child.name)
        return assembly

    build(root)
    shapes.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    with _quiet():
        writer.Transfer(document, STEPControl_AsIs)
        written = writer.Write(str(path))
    if written != IFSelect_RetDone:
        raise RuntimeError(f"writing {path} failed")


@dataclass
class StepPart:
    """A part or assembly read back from a STEP file."""

    name: str  #: the instance's name (the root's: its own)
    product: str  #: the part's or assembly's name (instances of one part share it)
    placement: list[list[float]]  #: in its parent's frame
    solids: int  #: number of solids in a part
    volume: float  #: of a part's shape (mm³)
    colors: set[tuple[float, float, float]] = field(default_factory=set)  #: face colors (sRGB), rounded to 3 places
    children: list[StepPart] = field(default_factory=list)

    def walk(self) -> list[StepPart]:
        """This node and everything below it."""
        return [self, *(n for child in self.children for n in child.walk())]


def _srgb(color: Quantity_Color) -> tuple[float, float, float]:
    red, green, blue = color.Values(Quantity_TOC_sRGB)
    return round(float(red), 3), round(float(green), 3), round(float(blue), 3)


def read_step(path: str | Path) -> StepPart:
    """The first free shape of a STEP file as a tree of parts (what the file holds, to check it)."""
    document = _new_document()
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    reader.SetNameMode(True)
    with _quiet():
        readable = reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(document)
    if not readable:
        raise ValueError(f"{path} is not a STEP file cadder can read")
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())

    def label_name(label: TDF_Label) -> str:
        found = TDataStd_Name()
        return str(found.Get().ToExtString()) if label.FindAttribute(TDataStd_Name.GetID_s(), found) else ""

    def read(label: TDF_Label, component: bool) -> StepPart:
        """``label``: a free shape, or (``component``) an instance of a shape in an assembly."""
        target = label
        placement = np.eye(4)
        if component:
            target = TDF_Label()
            shapes.GetReferredShape_s(label, target)
            transform = shapes.GetLocation_s(label).Transformation()
            placement = np.array([[transform.Value(r, c) for c in range(1, 5)] for r in range(1, 4)] + [[0, 0, 0, 1]])
        node = StepPart(
            name=label_name(label) or label_name(target),
            product=label_name(target),
            placement=placement.tolist(),
            solids=0,
            volume=0.0,
        )
        if shapes.IsAssembly_s(target):
            components = Sequence_TDF_Label()
            shapes.GetComponents_s(target, components)
            node.children = [read(components.Value(k), True) for k in range(1, components.Length() + 1)]
        else:
            shape = b3d.Shape.cast(shapes.GetShape_s(target))
            node.solids = len(shape.solids())
            node.volume = float(shape.volume)
            for face in shape.faces():
                color = Quantity_Color()
                if colors.GetColor(face.wrapped, XCAFDoc_ColorType.XCAFDoc_ColorSurf, color):
                    node.colors.add(_srgb(color))
        return node

    free = Sequence_TDF_Label()
    shapes.GetFreeShapes(free)
    if free.Length() == 0:
        raise ValueError(f"{path} holds no shapes")
    return read(free.Value(1), False)


__all__ = ["StepNode", "StepPart", "parse_color", "read_step", "write_step"]
