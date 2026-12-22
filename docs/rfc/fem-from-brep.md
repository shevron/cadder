# RFC: FEM checks from the exact geometry

| | |
|---|---|
| **State** | **ACCEPTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-22 |
| **Decisions** | Would change C12 ([`decisions.md`](../decisions.md)) |
| **Issues** | [#43](https://github.com/shevron/cadder/issues/43) |
| **Split** | Phase 6 of [`geometry-backend.md`](archive/geometry-backend.md), accepted there as decision 4 |

## Problem

A part's FEM model starts from an STL. cadder builds the exact B-rep of the part, tessellates it
coarsely (`CADDER_MESH_ANGLE`, `CADDER_MESH_TOL`), cleans the triangles and gives them to gmsh
([`design/fem.md`](../design/fem.md)). This has three costs:

- **Mesh repair.** Tangent surfaces leave needle triangles that gmsh cannot mesh, hence the STL
  cleaning, the needle collapse and the fTetWild fallback, whose meshes differ from run to run.
- **Faceted curves.** A hole is a polygon, so stresses at its edge depend on the facets.
- **Bonded checks** tie separately meshed parts with CalculiX's `*TIE` (C12), because STLs don't say
  which faces two parts share.

## Proposal

gmsh meshes the B-rep directly through its OpenCASCADE kernel. The spike of the geometry backend
showed that it reads cadder's STEP files (a plate with a bore: 1 080 tetrahedra in 0.03 s).

## Steps

Each has its own tests and a before/after table of verdicts.

1. **Mesh from the B-rep.** Export the analysis geometry as STEP or BREP and mesh it with gmsh's
   OpenCASCADE kernel, with the same size fields and no STL cleaning. The STL path stays behind a
   switch until the verdicts agree.
2. **New baselines.** Run every project's checks on both paths and explain each verdict that moves.
   The owner accepts the new baselines; no load or limit changes to make a part pass (C6).
3. **Bonded checks.** Mesh the members in one gmsh model with shared interface faces (a conforming
   mesh) in place of `*TIE`, and revisit C12.
4. **Clean up.** Remove the cleaning in `cadder.fem.stl`, the fTetWild fallback and the FEM's
   tessellation settings, once nothing uses them.

## Risks

- Verdicts change for every project at once: hence the two paths side by side and step 2.
- Exact geometry can fail to mesh in its own ways (tiny or tangent faces), so gmsh's settings need
  time.
- A geometry hash decides whether a verdict is stale; it is of the cleaned STL today and needs an
  equivalent for the B-rep.
