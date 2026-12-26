# Coding standards

How code is written in cadder and in the CAD projects built on it: style, preferred patterns,
CAD conventions and testing. They apply to everyone, human or AI agent. A project's own
`CODING_STANDARDS.md` refers to this file and adds only what is specific to it (its parameter
names, its measured tolerances, its layout); on anything else, this file wins. The working
process of a project is in [its guide](docs/guide/working-process.md), cadder's own in
[`CONTRIBUTING.md`](CONTRIBUTING.md).

**Contents:** 1 Language and style · 2 Code structure and design · 3 Type annotations ·
4 Comments and docblocks · 5 CAD conventions · 6 2D sketches · 7 Testing · 8 Client-side code

---

## 1. Language and style

- **US English spelling** everywhere: docs, comments, docstrings, identifiers, sketch
  comments (center, color, modeled, leveling, aluminum, millimeter, catalog...).
- PEP 8, enforced by `ruff format` and `ruff check` (config in `pyproject.toml`; line length 119).
- An exception from a lint rule is written where it applies, with its reason: `# noqa: RULE - reason`
  on the line, or for a whole file `# ruff: noqa: RULE` at its top under a comment with the reason.
  Not in `per-file-ignores` in `pyproject.toml`.
- No star imports (`from x import *`): import names explicitly
  (`from cadder.cad import cube, cylinder`). The one exception is a package `__init__`
  republishing another package's whole public API, marked `# noqa: F403` with the reason.
  Enforced by ruff (F403, F405).
- Don't parenthesize a returned tuple that fits on one line: `return x, y`, not
  `return (x, y)`. Parentheses stay where a tuple spans several lines.
- **Names favor readability over brevity.** Spell words out (`height`, `outer_dia`,
  `thickness`, not `h`, `od`, `t`), including in dataclass fields and parameters. Engineering
  shorthand is not an exception. Don't copy a module constant into a shorter local name; use
  the constant's own name. One or two letters are fine only in a very narrow scope
  (comprehensions, short loops, temporaries) or where the short name is the convention, such
  as coordinate letters (`x`, `y`, `z`, `u`, `v`). The wider the scope, the more descriptive
  the name. Allowed abbreviations: names set by a library (such as OpenSCAD's `r` and `h`),
  `min`, `max`, `id`, `dia` (diameter), `tol` (tolerance), `rect` (rectangle) and unit
  suffixes (`_mm`, `_mpa`, `_g`, `_deg`). Names that belong to a file format or external
  interface (CPSK, TOML keys, `--json` output, the CLI) keep their spelling.
- **Metric units** in code and docs: millimeters, degrees, newtons, grams.
- Mark assumed values with an `ASSUMED` comment, design choices with `DESIGN` (a project may add
  its task ID: `DESIGN (T3.4)`).
- **Command-line tools use [Typer](https://typer.tiangolo.com)**: arguments and options from
  type-annotated function parameters, output with `typer.echo` / `typer.secho` (errors to stderr
  with `err=True`, failures as `raise typer.Exit(code)`), not `argparse`, `click` or bare
  `print` / `sys.exit`. Exception: scripts that run in a limited environment without our
  dependencies (the FreeCAD Python, code embedded in a subprocess): there keep to the
  standard library.

## 2. Code structure and design

- Entry-point code runs only under a guard, `if __name__ == "__main__":`, so importing a
  module never runs it. A script run by `freecadcmd` uses
  `if __name__ in ("__main__", "<file name>"):` and ends a failure with `sys.exit(1)`.
  Exception: files a host application is meant to run on load (FreeCAD's `Init.py`).
- **Flat is better than nested.** Write functions at module level, prefixed with `_` when
  private to the module. Nest a function only if it is short (up to 8 lines) and is one of:
  - a local callable used right where it is defined, such as in a comprehension or as `key=`;
  - a closure that updates enclosing state, such as a `nonlocal` counter or a signal or event
    handler;
  - glue that gives an API callback extra context (prefer `functools.partial`, or a lambda
    if it is one line with no logic);
  - a mock or monkeypatch replacement in a test.

  The length limit does not apply to the function a decorator or factory builds and returns,
  when there is little code outside it.
- **Imports go at the top of the module.** A local import (inside a function or method) is an
  explicit decision with a good reason, one of:
  - it is slow to load and most runs don't need it (OpenCASCADE, VTK, the PDF writers): a
    performance optimization, so measure it (`python -X importtime`); a few milliseconds are no
    reason;
  - it comes with an optional extra, or exists only in some environments (FreeCAD's modules),
    and the rest of the module works without it.

  Say which on its line: `# noqa: PLC0415 - needs the docs extra`. Two exemptions are broader: the
  command-line modules (`cadder.cli`, `cadder.photo.cli`), where each command imports what it
  runs if that is slow or needs an extra, say so for the whole file; and the libraries in
  `banned-module-level-imports` (`pyproject.toml`) are always imported locally. Tests follow the
  rule too. Imports under a module-level `if TYPE_CHECKING:` or `try:` are not local. Enforced by
  ruff (PLC0415, TID253).
- **No circular imports.** Two modules that need each other are split wrong: move what both need
  into a third module that both import, or move the code that joins them up to one that imports
  both. A local import only hides the cycle, so it is no solution. Under `if TYPE_CHECKING:` a
  cycle is acceptable, where a module only names the other's class in annotations. In cadder,
  `tests/test_import_cycles.py` checks this.
- Don't give a local variable or parameter the name of something at module level (an import,
  function, class or variable). Pytest fixtures requested as parameters are the exception.
- **Prefer polymorphism to type checks.** Behavior that depends on an object's class, or
  mainly works on its data, is a method of that class, and subclasses extend or override it.
  Treat `isinstance` on our own classes as a code smell. A method must not pull a higher
  layer into the class (a solver, an exporter, a renderer or the CLI): there, dispatching
  with `isinstance` is fine. Use `match` only when its patterns take values apart and that
  makes the code clearer. `isinstance` is also fine for validating outside input, for
  built-in and library types, and for picking out members of a mixed collection.
- **`@dataclass` is for data, not for saving an `__init__`.** The decorator is a signal to the
  reader: "this holds data; it has little logic and does not work with other objects in the
  system". A reader should know what a class is about without reading it closely, so a class
  that is marked `@dataclass` but runs complex logic, or acts as a service that talks to other
  parts of the system, misleads. If a class *does* something beyond working on its own data
  and representing it, it is not a data class. Technically, a dataclass says "this is a
  record: its fields are what it *is*, and two with equal fields are equal". Use it for a class
  whose purpose is to hold, validate or represent data: a value object, a spec, a result, a
  configuration, a row, a parsed document. A few methods are fine if they derive from the
  fields (computed properties, conversions such as `to_dict`, validation in `__post_init__`,
  small queries); the fields stay the point of the class. Prefer `frozen=True`; a mutable
  dataclass needs a reason (say it in the docblock). Use `kw_only=True` for many fields.

  Write a plain class with an explicit `__init__` when its purpose is behavior and the fields
  are only what the behavior needs. Signs of a class that is not data:
  - it is a worker, builder, parser, reader, exporter, service or session: it is created, run
    and thrown away, or it holds a resource, a cache or a connection;
  - its methods are the bulk of the class, and the fields are working state: lists it fills,
    dicts it caches into, a cursor, a result it builds up (such fields are not constructor
    arguments; a dataclass would make them ones, with `field(default_factory=...)`);
  - it needs `field(compare=False)`, `field(init=False)` or `object.__setattr__` in
    `__post_init__` to keep the generated `__init__`, `__eq__` or `__hash__` from getting
    in the way: the class is fighting the decorator;
  - two instances with equal fields should not be equal (equality of identity, not of
    value), or comparing them is expensive or meaningless (large mutable collections, trees,
    arrays).

  Test: *would the class make sense with `__eq__`, `__hash__` and `__repr__` generated from
  all of its fields?* If not, write the constructor. When the constructor derives attributes
  from its arguments (a parsed file, a computed signature), it is a plain class too.
  The reverse holds as well: a plain class whose `__init__` only assigns its arguments and has
  no behavior of note is a dataclass; a `NamedTuple` or `TypedDict` is not a substitute where
  the record is built in code (use it only to match a library's or a file's interface).
  A declarative spec whose equality is a feature (equal hardware is one bill-of-materials
  line; parts are keys of a mesh cache) stays a frozen dataclass even when it has many
  methods: its fields define it.

  A subclass of a dataclass is a dataclass, so the rule applies to the family: do not make a
  class hierarchy of behavior dataclasses only for the base's fields.
- Don't give a function the same name as its module inside a package `__init__`
  (`from .bracket import bracket` shadows the submodule); import modules there.
- Dependencies in `pyproject.toml`: list every package the code imports, and nothing it
  doesn't; a package that only comes with another (a transitive dependency) is not listed unless
  the code imports it. A project takes cadder's optional features as extras of the cadder
  dependency (`cadder[diff,fem,studio]`), not as extras of its own; development tools go in the
  `dev` dependency group. `deptry` checks this (part of `make check`); an exception goes in
  `[tool.deptry]` with its reason.

## 3. Type annotations

- All code must pass type checking with `mypy` in strict mode (`make typecheck`, part of
  `make check`). Annotate all new functions and public attributes.
- No `from __future__ import annotations`: no Python we support needs it, as annotations are lazy
  in Python 3.14. Forward references need no quotes either, except in the code that also runs on
  FreeCAD's Python 3.11 (`cpsk_core`, the FreeCAD addon): quote them there
  (`-> "Element | None"`). Enforced by ruff (TID251; F821 for a missing quote).
- Follow PEP 604 (`X | Y` unions) and PEP 673 (`Self`).
- Use `collections.abc` for generic collection types over deprecated `typing` types.
- Prefer structural typing (duck typing) such as `Protocol`s over strict inheritance,
  unless inheritance also serves other purposes beyond type adherence (such as code reuse).
- Geometry comes from `cadder.cad`, never from a geometry library (ruff's TID251 bans
  `build123d`; the backend modules `cadder.cad._occt*` are its importers). `Solid` is
  importable from `cadder.cad`; under `if TYPE_CHECKING:` it costs nothing (annotations are lazy
  in Python 3.14). Its types are the backend's own (`cadder.cad._occt`), so mypy checks a
  project's geometry calls wherever cadder is installed. Add a function to `cadder.cad` when
  using a new one.

## 4. Comments and docblocks

- Files, classes and functions have a short docblock (at least a one-liner, PEP 257 style)
  describing the purpose of the unit: "what this is", not "how this works".
- A Google-style docstring may describe a function in more detail, beyond what naming and
  type annotations already say, if necessary.
- Inline comments should be rare, and never explain what the code does or repeat what is
  obvious from reading it.
- A short inline comment is fine for a non-obvious block or something others may find
  confusing or counter-intuitive, but code should be self-documenting; a comment is a
  last resort.

## 5. CAD conventions

A project's CAD is a Python package built on cadder. Geometry comes from `cadder.cad` (OpenSCAD
semantics on exact OpenCASCADE solids; see
[`docs/design/geometry.md`](docs/design/geometry.md)). The
building blocks are in [Setting up a project](docs/guide/project-setup.md#building-blocks).

- **Where code goes:** anything another CAD project could use as is (a helper, a part or
  assembly class, a vendor part, a check, an export, a test) belongs in cadder; anything about one
  design (its dimensions, parts, loads, layout) belongs in the project. **cadder never imports a
  project** (decision C1); its tests use their own fixture project (`tests/fixture`). A change to
  cadder needs a cadder test, and is committed in the cadder repository.
- **Environment:** packages are managed with [uv](https://docs.astral.sh/uv/); run commands in
  the activated `.venv` or with `uv run`. Don't install packages with `pip`; add them to the
  `pyproject.toml` of the package that needs them and re-sync.
- **Parametric first.** Shared dimensions live in the project's parameter module (`params.py`),
  grouped into frozen dataclasses with one module-level instance each (`TOL`, `FRAME`,
  `BRACKET`...). Vendor-part dimensions and simple models are in `cadder.hardware`
  (`NEMA17_SPEC`, `SK10_SPEC`, fasteners...); a project's own purchased parts in its own
  `hardware` package. Derived values are `@property`s, never typed-in numbers. No magic numbers
  in part modules: add a parameter instead.
- **Design rules** live in the parameter module's `design_checks()` (`(ok, message)` pairs, the
  project's `Project.design_checks`); a broken rule raises `cadder.checks.DesignError`. Add a rule
  whenever a new constraint appears (clearance, travel, fit).
- One printable part per module in the project's `parts/` package, with a function that builds
  it in the frame it is designed in (its model frame: `*_installed()`, `*_left()`, or the print
  frame itself). Register every part in the parts registry (`PARTS`; name = STL file name) with
  that function as its `builder` and, when the model frame isn't the print bed, a `print_pose`
  that turns it there (flat face on z = 0); `part.solid()` is the model, `part.print_solid()` the
  STL. Use a `cadder.part.PrintedPart` once it has a print profile, material and FEM data
  ([FEM checks](docs/guide/working-process.md#fem-checks)), a plain `Part` until then. A non-printed part
  of a known material (a plate, a purchased part in a check) is a `MaterialPart`; a bought part
  is a `PurchasedPart`. A part that is not printed says how it is made with its `kind` (C9):
  `PartKind.CUT` (stock cut to length; `cadder.hardware` stock for a plain piece), `SHEET` (cut
  from sheet; give its `stock`, e.g. "Plywood 18 mm"), `PURCHASED`, or `REFERENCE` for existing
  geometry modeled for context, such as a wall (C11).
- Hardware is parts: `cadder.hardware` classes (`SocketHeadScrew.iso4762(5, 20).solid()`), never
  functions returning bare solids. Code works with parts and reaches solids through
  `part.solid()`; don't set attributes on a part's solid (it is cached).
- Assemblies in the project's `assemblies/` package are registered in its `ASSEMBLIES` as
  `cadder.assembly.Assembly` objects, defined by connecting handles (`define=`: ground one
  part, `add` the others and `connect` their handles; redundant screws of a pattern are
  `check=True`; positions are `Parameter`s; `place` only for what has no natural handle, such
  as a stand-in box or a gallery). A screw whose thread is modeled (a nut, a T-nut, a threaded
  hole) goes in with `asm.fasten(screw, seat, thread=...)`, which checks its length; a nut
  trap is a `nut_trap` handle on the wall its nut bears on (the one toward the screw's head),
  and a screw that joins two units is fastened in the assembly that holds both. A FreeCAD
  assembly is derived from the model (`cadder.freecad.from_model`): a motion it should have is a
  moving joint in the model (a `Revolute`, or a `Slider` with limits).
- **Print tolerances:** the project's `TOL`, a `cadder.printing.Tolerances` with cadder's
  defaults (PETG, 0.4 mm nozzle) and the values measured on the project's own prints (tune after
  a test print). cadder's defaults:
  - Bolt clearance holes: nominal + 0.3–0.4 mm (M3 → 3.4 mm, M5 → 5.4 mm)
  - Sliding fit +0.2 mm; press fit −0.1 to 0 mm
  - Nut traps: across-flats + 0.3 mm
  - Minimum wall: 1.6 mm (4 perimeters at 0.4 mm nozzle)
- **Handles:** a part that hardware or other parts attach to exposes named handles, and
  assemblies connect things by them rather than repeating the part's coordinates (C4).
  Handles are declared on the part (`Part(handles=...)`, as `cadder.handles.Handle`: kind,
  size, symmetry) and follow the convention of C4 (z = the contact face's outward normal);
  `cadder.testing.handle_problems(part)` checks them.
- **Nuts are pressed in, not heat-set** where the design allows it. **Nut slots pressed in from
  an edge** (a nut slid in sideways): use `cadder.printing.nut_slot(size, reach, axis, entrance,
  tol=TOL)`. The nut goes in **flat-first** (a flat faces the pressing direction, so a thumb
  pushes straight onto it instead of rotating a pointy nut), and the pocket follows the hex
  outline at the bottom (flat floor, 60° sloped sides up to the corners) so the nut **cannot
  turn** when the bolt is tightened; above the corners the walls run straight out to the
  entrance. A plain rectangular slot wide enough for the corners lets the nut spin. Hex shafts
  (nut seated along its axis) use `TOL.nut_trap_across_corners` / `nut_trap_height` instead.
  Slots come out slightly off their designed size on most printers; `TOL.nut_slot` and
  `TOL.nut_thickness` allow for it.
- Prefer designs printable without supports (teardrop holes from `cadder.geometry`, 45°
  overhangs); note any required supports in the module docstring.
- Each part module starts with a docstring: purpose, required hardware (with
  quantities), print settings (material, layer height, infill, orientation). A part defined as a
  `PrintedPart` names its print profile instead of repeating the settings.
- Circles are exact: there is no facet count to set. A regular polygon or prism is a `circle` or
  `cylinder` with `sides`: `cylinder(d=across_corners, h=thickness, sides=6)` is a hex nut.
- 3D booleans and hulls are computed on meshes; their exact B-rep is built only for STEP
  export, the FreeCAD export and the FEM export. So a `cadder.cad.BooleanError`, which means
  OpenCASCADE cannot compute a boolean, appears in `cadder step`, `cadder freecad` and
  `cadder fem`, rarely in tests or renders (only for a solid whose mesh is not a closed surface):
  run them after changing round geometry. The usual cause is surfaces that are tangent or
  nearly coincide (a ball on the end of a rod of the same radius): make one a little larger
  (0.001 mm) or move it.
- `Solid.volume` is exact for a primitive or an extrusion and the mesh's (a few tenths of a
  percent off on round shapes) for a boolean or hull; compare volumes with a tolerance (a sum of
  volumes, such as a mass, steps by that much when a primitive is combined with something).
- Prefer the method style for transforms (`cube(...).rotate(...).translate(...)`): it
  reads in the order the operations happen. Note that this is the reverse of the
  OpenSCAD nesting order.

## 6. 2D sketches

On trial (C2): a shape that is easier to draw than to code can be an SVG file next to the Python
module that uses it. `cadder.geometry.load_sketch(path)` imports it as a 2D object, which the
module extrudes:

```python
profile = load_sketch(Path(__file__).with_name("vslot_2040.svg"))
beam = linear_extrude(profile, height=520)
```

- Draw at **1 user unit = 1 mm**: `width`/`height` in mm and a `viewBox` with the same
  numbers. The viewBox's bottom-left corner is the CAD origin; the sketch keeps the
  orientation it is drawn in.
- Every shape is imported **filled**; strokes and colors are ignored and separate
  shapes are unioned. Make holes sub-paths of one `<path>` with `fill-rule="evenodd"`
  (Inkscape: *Path → Combine*). Convert text and clones to paths.
- A profile used at several lengths is loaded directly (`VSlot(length, size)` picks
  the 2020 or 2040 sketch). A part with fixed 3D dimensions gets a module with the same
  name as its sketch (`foo.svg` + `foo.py`) that extrudes it.
- The sketches can be edited in Inkscape or as text; note the dimensions in a comment at
  the top of the file.
- Parametric/constrained sketches (C3): a CPSK file ([spec](docs/cpsk/spec-0.1.md)), drawn in
  FreeCAD with the CPSK addon or by hand, loaded by `load_sketch` with `params` overrides; or
  draw them in your CAD tool and export the solved outline as SVG.

## 7. Testing

Tests exist to make changes faster and safer: they should fail when the code is broken
and stay quiet when a design value changes on purpose. A test that only makes changes
slower has negative value; delete it.

**Test:**
- Pure functions that are reused or more than trivial (geometry helpers, the sketch
  loader, the measuring helpers in `cadder.testing`).
- cadder's tests (`tests/`) run against the fixture project, never against a real project; a
  project's tests cover its own parts, assemblies and specs.
- Solids are sane: every printable part is one piece with no enclosed voids, has a
  plausible volume and rests on the print bed.
- Assemblies hold together: parts touch what they mount on, nothing floats.
- Behavior at the public interface: the design rules pass, a broken rule is reported,
  errors for bad input, the STL export writes its files.

**Don't test:**
- Parameter or geometry values that are expected to change (key numbers, reference
  volumes or bounding boxes). That duplicates the configuration and breaks on every
  intended change. A real constraint belongs in `design_checks()` instead.
- Trivial behavior: Python operators, one-line arithmetic, other libraries.
- Implementation details and private (`_name`) code.
- Anything through a mock that replaces the code under test. Overriding a parameter
  set (e.g. `dataclasses.replace` on a params instance) is fine; faking the
  implementation is not.

Measure with `cadder.testing`. For fit checks use `shared_volumes(solid, others)` or
`collisions(assembly.solids())`, not `volume(a & b)` over your own pairs: a boolean of two solids
is far slower than the helpers' intersection of their meshes. Keep a solid in a variable or
fixture when several checks measure it: its mesh is extracted once per solid object.

Run with `make test`. Assemblies are fit-check models: when a connection test fails
because a model is too crude (a missing nut or bushing), fix the model.

## 8. Client-side code

The front end of cadder studio and of the diff report (`studio-app/`): TypeScript, Lit, Web Awesome and
three.js. The baseline is the [Google TypeScript Style Guide](https://google.github.io/styleguide/tsguide.html);
for components, [Lit's documentation](https://lit.dev/docs/). The rules below add to them, and win where they
differ. The rules above on spelling, names, comments, import cycles and shadowed names hold here too.

New code follows this section, and code that you change is moved toward it. Older code doesn't all follow it
yet. `make studio-check` runs Prettier, [Oxlint](https://oxc.rs/docs/guide/usage/linter), the type checks and the
tests; CI runs it too. The lint rules are in `studio-app/.oxlintrc.jsonc`, a rule of our own in `studio-app/lint/`;
what no rule there covers is checked in review.

An exception from a lint rule is written where it applies, with its reason:
`// oxlint-disable-next-line RULE -- reason`. One that is no longer needed is an error.

### Formatting

- [Prettier](https://prettier.io) formats TypeScript, JavaScript, CSS, HTML and JSON, with its defaults except
  the line length of 119 (`studio-app/.prettierrc.json`). Run `make studio-format`; don't format by hand.
- `// prettier-ignore` only where the layout carries meaning, such as a matrix, with the reason.

### Functions and closures

Flat is better than nested, as in Python (§2). A named function says what it does, can be read on its own and
shows up by name in a stack trace.

- **Write functions as named declarations** at module level, or as methods: `function save() {...}`, not
  `const save = () => {...}`.
- **An inline arrow function is short glue:** a single expression with no logic of its own, such as
  `items.filter((item) => item.visible)`. One that branches or takes several steps gets a name.
- **Nest a function only if it needs the variables around it,** and keep it to 8 lines. Otherwise move it to
  module level and pass it what it needs.
- **At most two levels of nested callbacks.**
- **Don't use closures as hidden objects.** Functions that share changing state are the methods of a class.
- **Event handlers are named methods:** `@click=${this.onSave}`, which Lit binds to the component. In a template
  that a plain function returns, pass a named function. A one-line arrow is fine where it only passes an
  argument, such as the item of a list: `@click=${() => this.select(item)}`.

```ts
// no: the steps are hidden in an anonymous function, inside another
button.addEventListener("click", () => {
  fetchParts().then((parts) => {
    const visible = parts.filter((part) => !part.hidden);
    store.show(visible);
  });
});

// yes
async function showVisibleParts(): Promise<void> {
  const parts = await fetchParts();
  store.show(parts.filter((part) => !part.hidden));
}

button.addEventListener("click", showVisibleParts);
```

### Types

- `tsc` passes in strict mode (part of `make studio-check`). Module-level functions and methods declare their return
  type.
- No `any`: use `unknown` and narrow it (`isRecord` in `guards.ts`).
- No non-null assertion (`!`): handle the missing value, or throw an error that says what is missing (`required`
  in `guards.ts`). An element of a list or a record may be missing too: the compiler counts it as `| undefined`.
- `as` doesn't check anything. Don't use it to give data from outside (the server, the address, storage) a type
  that nothing has verified. For what an event is about, use the functions in `dom.ts`.
- A `switch` over a union handles every member, so that adding one is a compile error where it is not handled.
- Named exports only. Exception: a tool's configuration file whose tool reads the default export.

### Control flow and state

- `async`/`await`, not chains of `.then()`. Every promise is awaited or its failure handled; mark one that is
  deliberately left alone with `void`.
- No nested ternaries. Always use braces, also around a single statement. Return early instead of nesting.
- `for...of` for side effects, not `forEach`. `map` and `filter` for building a list; `reduce` only for a plain
  sum or the like.
- Don't reassign parameters, and don't export variables that change.

### Components

- `render()` reads state and never changes it.
- Data goes down as properties and comes up as events.
- A listener or observer added outside the component (`window`, `document`) in `connectedCallback` is removed in
  `disconnectedCallback`.

### Size

The linter's limits, not targets to fill: 60 lines in a function, 500 in a file, 4 parameters,
3 levels of nested blocks, a cyclomatic complexity of 12. When code reaches one, split it by what it does;
don't raise the limit.
