"""Mesh construction shared by the geometry, diff, testing and FEM code."""

import manifold3d

# Version 3 reports invalid meshes through status(), version 4 raises at construction.
_MESH_ERRORS = (manifold3d.ManifoldError,) if hasattr(manifold3d, "ManifoldError") else ()


def from_mesh(
    mesh: manifold3d.Mesh | manifold3d.Mesh64, message: str, error_type: type[Exception] = ValueError
) -> manifold3d.Manifold:
    """Build a solid or report an invalid mesh in the caller's terms."""
    try:
        solid = manifold3d.Manifold(mesh)
    except _MESH_ERRORS as error:
        raise error_type(f"{message} ({error})") from error
    if solid.status() != manifold3d.Error.NoError:
        raise error_type(f"{message} ({solid.status().name})")
    return solid
