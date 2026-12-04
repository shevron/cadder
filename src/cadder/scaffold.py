"""``cadder init``: a new project from the templates in ``templates/project``.

Template files end in ``.tmpl``; ``__PACKAGE__`` in a path or text becomes the package name, a
leading ``dot-`` in a name becomes ``.``, and ``__CADDER_SOURCE__``, ``__MYPY_PATH__`` and
``__CADDER_DOCS__`` say where cadder comes from: a checkout beside the project (editable) or
its GitHub repository.
"""

import keyword
import os
from pathlib import Path
from typing import Annotated

import typer

TEMPLATES = Path(__file__).parent / "templates" / "project"
GITHUB = "https://github.com/shevron/cadder"


def _target_name(relative: Path, package: str) -> Path:
    parts = [part.replace("__PACKAGE__", package) for part in relative.parts]
    parts = ["." + part.removeprefix("dot-") if part.startswith("dot-") else part for part in parts]
    return Path(*parts).with_name(parts[-1].removesuffix(".tmpl"))


def _sources(project_dir: Path, cadder_path: Path | None) -> dict[str, str]:
    if cadder_path is None:
        return {
            "__CADDER_SOURCE__": f'cadder = {{ git = "{GITHUB}" }}',
            "__MYPY_PATH__": '"src"',
            "__CADDER_DOCS__": GITHUB,
        }
    relative = Path(os.path.relpath(cadder_path.resolve(), project_dir.resolve())).as_posix()
    return {
        "__CADDER_SOURCE__": f'cadder = {{ path = "{relative}", editable = true }}',
        "__MYPY_PATH__": f'"src", "{relative}/stubs"',
        "__CADDER_DOCS__": f"`{relative}/`, {GITHUB}",
    }


def create_project(project_dir: Path, package: str, cadder_path: Path | None = None) -> list[Path]:
    """Write a new project into ``project_dir`` (missing or empty) and return the files written.

    ``cadder_path`` is a cadder checkout to install editable; without it the project depends on
    cadder's GitHub repository.
    """
    if not package.isidentifier() or keyword.iskeyword(package) or package != package.lower():
        raise ValueError(f"{package!r} is not a valid lower-case Python package name")
    if project_dir.exists() and any(project_dir.iterdir()):
        raise FileExistsError(f"{project_dir} is not empty")
    values = {"__PACKAGE__": package, **_sources(project_dir, cadder_path)}
    written = []
    for template in sorted(TEMPLATES.rglob("*.tmpl")):
        text = template.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace(key, value)
        target = project_dir / _target_name(template.relative_to(TEMPLATES), package)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written.append(target)
    return written


def init_command(
    path: Annotated[Path, typer.Argument(help="Folder of the new project (missing or empty).")],
    name: Annotated[str | None, typer.Option(help="Python package name (default: the folder's name).")] = None,
    cadder_path: Annotated[
        Path | None, typer.Option(help="A cadder checkout to install editable (default: cadder from GitHub).")
    ] = None,
) -> None:
    """Start a new cadder project: package, example part and assembly, tests, Makefile, docs."""
    package = name or path.resolve().name.replace("-", "_").lower()
    try:
        written = create_project(path, package, cadder_path)
    except (ValueError, FileExistsError) as error:
        typer.secho(str(error), fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from None
    typer.echo(f"Created {package} in {path} ({len(written)} files). Next: cd {path} && git init && make develop")


def run_init(args: list[str]) -> None:
    """Run ``cadder init`` (it needs no project)."""
    app = typer.Typer(add_completion=False)
    app.command()(init_command)
    app(args=args, prog_name="cadder init")
