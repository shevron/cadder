# Pictures and booklets

A project's instructions are Markdown, and their pictures and numbers come from the model. The guide is
[`docs/guide/booklet.md`](../guide/booklet.md). Code: `cadder.illustrate` (pictures) and `cadder.docs` (booklets).

**The author names what to show, never a coordinate, a size or an image file.** So instructions follow
the design: when a part changes, its pictures, cut sizes and counts change with it, and a name that no
longer exists is a warning.

## Pictures

`cadder.illustrate` (C17) works on *pieces*: placed solids taken from an assembly, which can be
selected, painted, exploded and drawn.

- **A picture never changes the model.** A moved or painted piece is a copy, so no BOM or cut list is
  affected.
- **A part in no assembly** (a jig, a tool) is placed by mating its handle to one in the model. There
  are no "in use" assemblies made only for pictures.
- **The background is transparent,** so the page shows through.
- **Arrows and letters are annotations over the render, not geometry.** No part can hide them, and they
  stay vectors (SVG) on the page.
- **Framing is automatic:** the view is turned by a few degrees to where the subject fills its place on
  the page best (`framing`).

## Booklets

`cadder docs` builds HTML with Sphinx and MyST, and the PDF with WeasyPrint (C18).

- **No `conf.py`.** cadder calls Sphinx's API with its own extension and theme; a project's few settings
  are in `[tool.cadder.docs]`.
- **The theme owns the whole page,** because Sphinx's themes break the page flow in print.
- **WeasyPrint, not a browser or LaTeX:** a pinned Python dependency that numbers the pages of the table
  of contents. It needs Pango, and a theme that gives pictures fixed sizes.

### Drawing is a pass of its own

A directive only records a `PictureRequest`. After all files are read, the pictures are drawn in
parallel, each kept under a hash of the request and the geometry it shows. Editing the text draws
nothing again.

### What the model tells

- **Which way a part goes in** follows from the connections: it is pulled out along the normal of the
  face it sits on, and hardware stacked on hardware goes the same way. Where that is wrong or nothing
  connects, the author gives `:explode:`.
- **Modules and hardware** follow from the tree: a top-level instance is a module unless all its parts
  are bought.
- **Every part is added once.** An assembly's part that no step adds, or that two add, is a warning.
