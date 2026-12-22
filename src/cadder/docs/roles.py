"""cadder's roles: ``{param}``, ``{handle}``, ``{cadder:count}`` and ``{part}``."""

from collections.abc import Callable

from docutils import nodes
from sphinx.util.docutils import SphinxRole

from cadder.docs.directives import session
from cadder.docs.model import matching
from cadder.docs.tables import letter_badge
from cadder.docs.values import count, handle_position, parameter, size, volume


class _ValueRole(SphinxRole):
    """A role that reads the model: what it can't find there is a warning, and stays as typed."""

    def __init__(self, read: Callable[[SphinxRole], nodes.Node]) -> None:
        self.read = read

    def run(self) -> tuple[list[nodes.Node], list[nodes.system_message]]:
        try:
            return [self.read(self)], []
        except (KeyError, ValueError) as error:
            message = self.inliner.reporter.warning(str(error.args[0]), line=self.lineno)
            return [nodes.literal(text=self.text)], [message]


def _parameter(role: SphinxRole) -> nodes.Node:
    return nodes.Text(parameter(session(role.env).project, role.env.config.cadder_docs, role.text))


def _handle(role: SphinxRole) -> nodes.Node:
    return nodes.Text(handle_position(session(role.env), role.text))


def _count(role: SphinxRole) -> nodes.Node:
    return nodes.Text(count(session(role.env), role.text))


def _size(role: SphinxRole) -> nodes.Node:
    return nodes.Text(size(session(role.env), role.text))


def _volume(role: SphinxRole) -> nodes.Node:
    return nodes.Text(volume(session(role.env), role.text))


def _part(role: SphinxRole) -> nodes.Node:
    """The letter itself, or the letter of the parts that a pattern (in the module) names."""
    found = role.env.temp_data.get("cadder_letters")
    if found is None:
        raise ValueError("{part} belongs inside a {cadder:module}")
    base, lettered = found
    if role.text in lettered.values():
        return letter_badge(role.text)
    model = session(role.env).assembly()
    paths = [placed.path for placed in matching(model, [f"{base}/{role.text}"])]
    named = sorted({lettered[path] for path in paths if path in lettered})
    if len(named) != 1:
        raise ValueError(f"{{part}}`{role.text}` names parts {', '.join(named) or 'without a letter'}: name one kind")
    return letter_badge(named[0])


def parameter_role() -> SphinxRole:
    return _ValueRole(_parameter)


def handle_role() -> SphinxRole:
    return _ValueRole(_handle)


def count_role() -> SphinxRole:
    return _ValueRole(_count)


def part_role() -> SphinxRole:
    return _ValueRole(_part)


def size_role() -> SphinxRole:
    return _ValueRole(_size)


def volume_role() -> SphinxRole:
    return _ValueRole(_volume)
