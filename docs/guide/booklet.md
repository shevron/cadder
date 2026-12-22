# Booklets (`cadder docs`)

A project's instructions, written in Markdown ([MyST](https://myst-parser.readthedocs.io)) and built
to one HTML page and a PDF. Pictures, tables, counts and sizes come from the model, so none is typed.
The demo project's [booklet](../../tests/fixture/booklet) uses everything below.

Needs the `docs` extra of cadder, and Pango for the PDF (`brew install pango`, or the system's
`libpango`).

```bash
cadder docs                  # booklet/ → build/docs/index.html and <project>.pdf
cadder docs --strict         # a warning is an error
```

## Pages

`index.md` holds the front matter (`title`, `subtitle`) and usually only a `toctree` naming the other
files; a heading above the `toctree` pushes their headings a level down. Every `#` heading, step and
module starts a page, `---` breaks one, and `::::{container} row` sets pictures side by side (give each
its `:width:`).

## Directives

| Directive | Makes |
|---|---|
| `{cadder:step} patterns` | A numbered page adding those instances of the root assembly to what the file's earlier steps added (drawn grey), pulled out the way they go in, with a box of the hardware they take. Its text follows the picture. `:title:` heads it, `:only:` draws just some of its pieces |
| `{cadder:detail}` | Inside a step, a close-up of it (`:only:`, `:focus:`, `:view:`) |
| `{cadder:module} instance` | A sub-assembly: an exploded drawing with a letter for each kind of part, the parts by letter (with cut sizes), and the text. `:title:`; `:also:` names instances the page covers too (a variant), to count them |
| `{cadder:parts}`, `{cadder:hardware}` | Pictures of the modules (with their overall size), and of the bought parts, with how many; `hardware :loose:` only what goes in as the assembly is put together |
| `{cadder:cutlist}`, `{cadder:bom}` | Tables (`[assembly]`; `bom` also takes `:path:`) |
| `{cadder:render} [name]` | An assembly or a part (`:show:`, `:ghost:`, `:explode:`); `:print:` shows a part as printed |

**Patterns** are instance paths or their first names, with globs and braces: `rail`, `box/screw_*`,
`slat_panel/slat_{3,4}`. A step names units at that depth: `box` moves as one.

**Pictures** take `:view:` (OpenSCAD's `rx ry rz`; cadder turns it a little to show more),
`:focus:` (with `:pad:` mm round it), `:explode:` (`{pattern: [x, y, z]}`, mm), `:place:` and `:lift:`, `:width:` and `:height:` (mm).

**Which way things go in** is derived from the handle connections: a part is pulled out along the face
it sits on, and hardware stacked on hardware (a bolt on its washer) goes its way. Where nothing
connects a part to what is already there (boxes standing side by side, say), or the face is not the way
in (a bracket), give `:explode:`.

**A part in no assembly** (a jig) is placed by mating its handle: `:place: jig.slat on panel/slat_5.top`
(a registered part's handle on any instance's), held `:lift:` mm off. A warning says if it runs into
what is shown.

## Values in the text

| Role | Gives |
|---|---|
| `` {param}`BOLTS.length` `` | A value from the parameters' module (`[tool.cadder.docs] params`, or the project's `params_file`); `:.2f` sets the format |
| `` {handle}`side.holes[0].x` `` | A handle's distance from the part's lowest face along an axis: a hole from an edge |
| `` {cadder:count}`modules` ``, `` {cadder:count}`*_bolt` `` | How many the root assembly has |
| `` {cadder:size}`jig` ``, `` {cadder:volume}`jig` `` | A part's size (as cut, else as printed) and volume in cm³ |
| `` {part}`bottom` ``, `` {part}`A` `` | In a module's text, the letter of the part named (or that letter) |

## Checks

A name that isn't in the model is a warning, as is a part of an assembly with steps that no step adds,
or that two add.

## Settings

```toml
[tool.cadder.docs]
title = "Assembly instructions"   # default: the project's name
paper = "A4"                      # A4, A5, Letter
margin = 14                       # mm
colors = {accent = "#224466", arrow = "#ffffff", arrow-outline = "#373e4a"}  # also text, background
css = ["booklet/extra.css"]
source = "booklet"
params = "myproject.params"
```
