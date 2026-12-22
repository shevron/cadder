"""Write ``reference/cli.md`` from the command line itself (``make cli-reference``).

The text is the commands' own help. The file is committed, so that it can be read on GitHub;
``tests/test_documentation.py`` checks that it is current.
"""

import inspect
import re
from pathlib import Path
from typing import Any

import typer
from typer.main import get_command

from cadder.cli import make_app
from cadder.project import Project
from cadder.scaffold import init_command

REFERENCE = Path(__file__).resolve().parent / "reference" / "cli.md"

#: The guide of a command
GUIDES = {
    "init": "getting-started",
    "fem": "fem",
    "fem-setup": "fem",
    "fem-status": "fem",
    "fem-summary": "fem",
    "diff": "diff",
    "plates": "bom-and-cut-plans",
    "cutlist": "bom-and-cut-plans",
    "cutplan": "bom-and-cut-plans",
    "bom": "bom-and-cut-plans",
    "ipn": "bom-and-cut-plans",
    "drilling": "bom-and-cut-plans",
    "docs": "booklet",
    "studio": "studio",
    "freecad": "freecad",
    "photo": "photo",
}

HEADER = """\
<!-- Written by `make cli-reference` from the help of the commands: change it there. -->

# Command line

`cadder COMMAND` in a project's repository, or `cadder --project package.module:PROJECT COMMAND` from
elsewhere. Without `--project` it uses `[tool.cadder] project` in the nearest `pyproject.toml`.
`cadder COMMAND --help` shows what is on this page.

A project can add commands of its own (`Project.commands`). Output folders are the defaults; a project can
change them (`Project.outputs`), and most commands take `--out`.
"""


def _escaped(text: str) -> str:
    """Help text as Markdown: its angle brackets and stars are no markup."""
    return re.sub(r"([<>*|])", r"\\\1", text)


def _paragraphs(help_text: str) -> list[str]:
    return [" ".join(paragraph.split()) for paragraph in inspect.cleandoc(help_text).split("\n\n")]


def _default(parameter: Any) -> str:
    """The default worth showing: not none, an empty one or a switch that is off."""
    default = getattr(parameter, "default", None)
    if default is None or default is False or default in ("", [], ()) or callable(default):
        return ""
    if default is True:
        return "on"
    return f"`{getattr(default, 'value', default)}`"


def _command(name: str, command: Any, context: Any) -> list[str]:
    """The section of one command: usage, help, and a table of its arguments and options."""
    level = "#" * (1 + len(name.split()))
    usage = " ".join(["cadder", name, *command.collect_usage_pieces(context)])
    lines = [f"{level} `{name}`", "", "```text", usage, "```", ""]
    for paragraph in _paragraphs(command.help or ""):
        lines += [_escaped(paragraph), ""]
    if name in GUIDES:
        lines += [f"Guide: [`{GUIDES[name]}.md`](../guide/{GUIDES[name]}.md).", ""]
    rows = []
    for parameter in command.params:
        if parameter.param_type_name == "argument":
            label = f"`{parameter.display_name_raw}{'...' if parameter.nargs != 1 else ''}`"
        else:
            flags = "`, `".join([*parameter.opts, *parameter.secondary_opts])
            value = parameter.metavar or parameter.display_type(context)
            label = f"`{flags}`" if parameter.is_flag else f"`{flags} {value}`"
        rows.append(f"| {label.replace('|', r'\|')} | {_escaped(parameter.help or '')} | {_default(parameter)} |")
    if rows:
        lines += ["| Argument or option | What it does | Default |", "|---|---|---|", *rows, ""]
    return lines


def reference() -> str:
    """The text of the page."""
    app = make_app(Project(name="project", spec="", root=Path(), parts=dict))  # no project's own commands
    app.command("init")(init_command)
    group = get_command(app)
    summary = ["| Command | What it does |", "|---|---|"]
    sections: list[str] = []
    for name, command in group.commands.items():
        context = typer.Context(command, info_name=name)
        first = _paragraphs(command.help or "")[0]
        summary.append(f"| [`{name}`](#{name}) | {_escaped(first)} |")
        sections += _command(name, command, context)
        for child, subcommand in getattr(command, "commands", {}).items():
            sections += _command(f"{name} {child}", subcommand, typer.Context(subcommand, info_name=child))
    return "\n".join([HEADER, *summary, "", *sections]).rstrip() + "\n"


if __name__ == "__main__":
    REFERENCE.write_text(reference(), encoding="utf-8")
