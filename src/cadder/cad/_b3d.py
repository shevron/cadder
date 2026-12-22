# The one lazy import of build123d, for the backend modules.
# ruff: noqa: TID251
"""build123d, imported when geometry is first built, not when :mod:`cadder.cad` is.

``import build123d`` costs about 0.8 s (it pulls scipy.optimize and ezdxf), which every command pays
that loads a project, though many (``part --list``, ``bom``, ``fem-status``, ...) never build a solid.
:data:`b3d` stands for the module: the first attribute read imports it.
"""

import importlib
import warnings
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import build123d as b3d
else:

    class _LazyBuild123d:
        def __getattr__(self, name: str) -> Any:
            with warnings.catch_warnings():
                # build123d imports lib3mf, whose ctypes structures use ``_pack_``: Python 3.14 warns once
                # per structure, hiding real warnings. Only that warning, only while build123d is imported.
                warnings.filterwarnings(
                    "ignore", message=".*'_pack_'.*", category=DeprecationWarning, module=r"lib3mf(\.|$)"
                )
                module = importlib.import_module("build123d")
            return getattr(module, name)

    b3d = _LazyBuild123d()

__all__ = ["b3d"]
