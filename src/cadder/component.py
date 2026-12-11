"""Components: what a project is made of, as cadder sees it.

A :class:`Component` has a name, a description and handles: where other components connect to
it (:mod:`cadder.handles`). Parts (:class:`cadder.part.Part`, hardware included) and assemblies
(:class:`cadder.assembly.Assembly`) are components; geometry stays behind them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from cadder.handles import Handle
from cadder.types import Matrix

#: A handle, or a group of them (a pattern: ``axle_top`` → ``axle_top[0]``, ``axle_top[1]``...).
HandleSet = Handle | tuple[Handle, ...]


@dataclass(frozen=True, kw_only=True)
class Component:
    """Something with a name and handles: a part or an assembly.

    The handles are data the component is built with, but follow from its geometry, so they
    don't take part in equality: equal parts are one cache key whatever their handles."""

    name: str
    description: str
    #: where other components connect, in the component's own frame; a group is a tuple
    handles: Mapping[str, HandleSet] = field(default_factory=dict, compare=False)

    def handle(self, name: str, index: int | None = None) -> Handle:
        """The handle ``name``, or element ``index`` of the group ``name``."""
        try:
            found = self.handles[name]
        except KeyError:
            known = ", ".join(sorted(self.handles)) or "none"
            raise KeyError(f"{self.name} has no handle {name!r} (handles: {known})") from None
        if isinstance(found, Handle):
            if index is not None:
                raise KeyError(f"{self.name}'s handle {name!r} is not a group")
            return found
        if index is None:
            raise KeyError(f"{self.name}'s handle {name!r} is a group of {len(found)}: give an index")
        return found[index]

    def handle_group(self, name: str) -> tuple[Handle, ...]:
        """The handles of the group ``name`` (a single handle: a group of one)."""
        found = self.handles[name]
        return (found,) if isinstance(found, Handle) else found

    def all_handles(self) -> dict[str, Handle]:
        """Every handle by its full name (a group's elements as ``name[i]``)."""
        flat: dict[str, Handle] = {}
        for name, found in self.handles.items():
            if isinstance(found, Handle):
                flat[name] = found
            else:
                flat.update({f"{name}[{i}]": item for i, item in enumerate(found)})
        return flat


def transform_handles(handles: Mapping[str, HandleSet], transform: Matrix) -> dict[str, HandleSet]:
    """``handles`` carried along by the 4×4 ``transform``."""
    return {
        name: found.transformed(transform)
        if isinstance(found, Handle)
        else tuple(item.transformed(transform) for item in found)
        for name, found in handles.items()
    }
