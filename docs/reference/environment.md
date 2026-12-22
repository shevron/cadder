# Environment variables

| Variable | Default | Sets |
|---|---|---|
| `CADDER_MESH_TOL` | `0.01` | How far the facets of a mesh may be from the surface, in mm |
| `CADDER_MESH_ANGLE` | `0.2` | The angle between neighboring facets, in radians. The FEM export sets its own (about 20 facets per circle) |
| `CADDER_CCX` | what `cadder fem-setup` installed, then `ccx` on `PATH`, then FreeCAD's | The CalculiX binary for the FEM checks |
| `CADDER_FEM_MEMORY_GB` | 60 % of the machine's memory | The memory that the FEM solves of all processes may take together, in GB |
| `CADDER_POOL_DIR` | `~/.cache/cadder/pool` | Where that memory pool keeps its state |
| `CADDER_TOOLS_DIR` | `~/.cache/cadder/tools` | Where `cadder fem-setup` installs CalculiX |
| `CADDER_FREECAD_BIN_DIR` | `/Applications/FreeCAD.app/Contents/Resources/bin` | FreeCAD's `bin` folder: `freecadcmd`, and the fallback `ccx`, `gmsh` and Python with VTK |

How the mesh settings work is in the [design of the geometry](../design/geometry.md#tolerances); the FEM
ones are explained in [Running a check](../guide/fem.md#running-a-check).

cadder sets `CADDER_FREECAD_MANIFEST` itself, to tell the script that FreeCAD runs what to build.
`CADDER_STUDIO_URL` is for developing the studio's page: the server that `npm run dev` sends its API requests
to (default `http://127.0.0.1:8766`).
