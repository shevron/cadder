# cadder studio

`cadder studio` shows the project in a browser: its assemblies and parts in 3D, their information, checks
and downloads, and what changed between two revisions. It never edits the project.

```bash
cadder studio                       # http://127.0.0.1:8766/, opened in the browser
cadder studio --port 9000 --no-open
```

It needs the `studio` extra, and its page built once with `make studio` in the cadder checkout (Node.js).

## Browse

- **The tree** lists each assembly once, in the tree of the top-level assembly that holds it, and the
  parts. The page opens on the project's `root_assembly`, or else on the first top-level one. The filter
  narrows the tree, and **List hardware** adds the bought parts that are otherwise left out.
- **Select** by clicking a part in the view or in the tree. Clicking it again selects its parent;
  clicking empty space, the whole assembly.
- **Hide** a part with the eye on its row or with <kbd>H</kbd>. **Show all** brings everything back.
- **Show only** a part or an assembly with <kbd>Cmd</kbd>+click (<kbd>Ctrl</kbd>+click on Windows and Linux)
  on its eye, or with <kbd>Shift</kbd>+<kbd>H</kbd>. The same again goes back to what was shown before.
- **Parameters** are sliders: the assembly's joint positions and build options.
- **Tools** at the bottom: fit the view, a section along X, Y or Z, the selection's handles and
  connections, edges, **Ghost** (fades everything but the selection) and **Isolate** (shows only the
  selection).
- **The address** holds the view, the selection and the parameters, so a link opens the same thing.

When the project's sources change, the page offers **Reload**, which keeps the selection and the
parameters.

## Details

| Selected | Shown |
|---|---|
| A part | Size, handles, material and print data, connections, its FEM verdict |
| An assembly | Size, materials, mass, problems, bill of materials, print plates |
| A sub-assembly | Size, materials, mass, problems, bill of materials |

**Mass** is an estimate: every part solid, at its material's density. An assembly's leaves out the parts of
unknown density, such as most bought ones, and says how many they are. Its size is along its own axes, at the
current parameters. Reference geometry counts in neither.

**Show on its own** opens a part without its assembly.

**FEM.** A part with a material shows its recorded verdict, whether it is stale, the latest result's
criteria and pictures, and **Run the check** ([more](fem.md#running-a-check)).

**Download.** A part as STEP, a printed one also as STL (as printed); an assembly or sub-assembly as one STEP
file or as its BOM in CSV. **STEP** includes reference geometry, even if hidden in the view. If the assembly
has both reference geometry and parts to make or buy, **STEP without reference geometry** leaves out walls,
floors and other reference parts. The command for it is
[`cadder export`](getting-started.md#exporting-files), which also writes an STL of a part that isn't printed.

**PNG** in the same menu is a picture of the whole 3D view as it is now, whatever is selected: its camera, hidden
parts, section, edges, **Ghost** and **Isolate**. The marks of the selection, handles and connections are not in it.
It is lit as `cadder render` lights its pictures, so colors are a little brighter than on the screen. In Settings:

| Setting | Default | |
|---|---|---|
| Resolution | 2× | Relative to the screen's; at most 32 megapixels before cropping |
| Crop to the model | On | Leaves a small margin. Off: the whole view, also what is behind the panels |
| Transparent background | Off | Off: the background of the view, light or dark |

For fixed views, use [`cadder render`](getting-started.md#pictures).

**Print plates.** **Lay out print plates** packs the assembly's printed parts on beds and offers the STLs.
The bed, the largest print height and the gap are in Settings (the cog), kept in the browser; the defaults
are the project's. An assembly without printed parts doesn't have this section. The command for it is
[`cadder plates`](bom-and-cut-plans.md#print-plates).

## Changes

The **Changes** tab is the [design diff](diff.md): pick two revisions and compare them. The Browse tree then
marks the changed parts, assemblies and instances.

How the studio is built is in its [design](../design/studio.md).
