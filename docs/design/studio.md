# cadder studio

`cadder studio` is a local web app to look at a project: its assemblies and parts in 3D, their
information, checks, downloads, print plates, and what changed between two revisions. It never edits
the project; Python stays the only source (C4). Code: `cadder.studio` and `studio-app/`.

## Architecture

```
browser app (studio-app, built into cadder/studio/static)
     │  JSON and binary meshes
server (FastAPI on 127.0.0.1)
     │  requests over a pipe                       │  starts
build worker (imports the project)          jobs: a design diff, a FEM check
```

| Module | Does |
|---|---|
| `server` | Routes (listed in its docstring), watching the sources |
| `worker`, `handlers` | The subprocess that holds the project, and the requests it answers |
| `scene` | The model as JSON and meshes; plain functions, no web server |
| `diffjob`, `femjob` | Long jobs in subprocesses of their own |

- **Project code runs only in the worker and the jobs.** A crash there doesn't stop the server, and
  changed sources are loaded by starting a new worker.
- **The worker answers one request at a time.** That keeps it simple; a slow request (the first exact
  STEP of a large assembly) holds up the others. What takes longer runs as a job.
- **Reloading is the user's choice.** The server watches the sources and the page offers a Reload, which
  keeps the selection and parameters. The page polls `/api/status` every two seconds; nothing is
  pushed.
- **It is a local tool for one user:** it listens on 127.0.0.1 only and has no accounts.

## Scene and meshes

The tree and placements come from handles alone, so they are there at once; meshes follow part by part.
A part is meshed once however many instances it has.

- A slider sends the assembly's parameter values and gets a new scene. The page merges the steps of a
  drag into the latest value.
- Meshes are a small binary format (`scene.mesh_bytes`: positions, indices, a palette and a color index
  per triangle), cached in `build/studio/meshes/` by a hash of the sources and the part's fields.
- An assembly's size and mass (`scene.assembly_info`) need every part's mesh, so they are a request of their
  own. They are computed from the cached meshes, and the page asks once the view has loaded them.
- A part's id is its name as a slug, with a number when different parts share a name.

## Front end

TypeScript with Lit and Web Awesome for the panels, and three.js used directly for the 3D view, built
with Vite. The page is mostly a viewer whose scene comes from data, and a UI framework would add a layer
over three.js without removing any code.

- The view and the selection are in the URL's hash, so a link opens the same thing. Settings are in
  `localStorage`.
- `make studio` builds the app into `src/cadder/studio/static/`, which is git-ignored and included in
  wheels. Without it `cadder studio` says what to run.

## Print plates

`cadder.layout` lays out an assembly's printed parts on beds, for the studio and `cadder plates`. It
packs their bounding rectangles with `rectpack`, trying several algorithms and orders and keeping the
first with the fewest plates. Parts of another material or print profile go on other plates. A plate's
STL holds separate bodies, not a union. A part too large for the bed is reported, not dropped silently.

## Downloads

`cadder.formats` has a table of formats for parts, one for assemblies and one for print plates, which
`cadder export` uses too. An entry says for which parts it makes sense, by their kind (C9): an STL only for a
printed one. The scene lists the formats of each part and assembly, the page builds its menus from that, and one
endpoint serves each table. So a new format is a function that returns bytes and an entry in a table.

### PNG of the view

The page says what its view shows (camera, hidden and faded parts, section, the theme's colors), and
`studio.picture` draws it with `cadder.render_vtk` from the cached meshes. It isn't in the table of formats, as it
needs a view.

- **Not from the page's canvas,** so that the studio, `cadder render` and the pictures of instructions share the
  code for transparency, cropping, resolution and edges ([geometry](geometry.md#outputs)). The price is that the
  light differs from the screen's, and that the worker is busy while it draws.
- The camera is a full one, so what is drawn covers the same pixels as in the view.
  `studio-app/scripts/png-check.mjs` compares the two in a browser.

## FEM

The panel of a part with a material shows its recorded verdict, whether it is stale, and the latest
result. Comparing the spec is instant; comparing the geometry exports the part, so it comes later and is
cached. **Run the check** starts the ordinary `cadder fem NAME --viz` ([`fem.md`](fem.md)): the studio
has no way of its own to judge a part.

## The design diff

`cadder.diff` compares two git revisions, or a revision and the working tree, for the studio's Changes
tab and `cadder diff`. The guide is [`docs/guide/diff.md`](../guide/diff.md).

- **Each revision is built from its own sources** in a temporary `git worktree`, by a subprocess, and
  cached by commit. It is built with the cadder installed now, not the one it used then.
- **Parts** are compared by mesh, and what was added and removed is a mesh boolean.
- **Instances** match by path when both revisions have an assembly model, otherwise by shape and
  position. The same shape elsewhere is *moved*; a changed shape is *modified*, even if only a hole in
  it moved.
- **The report is the same page.** The Changes tab is one element (`changes.ts`), and `report.html` is
  that element built into a single file with the diff's data inside. It opens from disk and can be
  sent.

## Open proposals

[The cut plan in the studio](../rfc/cutplan-studio.md), and [export formats and technical drawings](../rfc/export-formats.md).
