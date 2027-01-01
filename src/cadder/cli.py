# Each command imports what it runs: `cadder --help` and the light commands start without
# OpenCASCADE, and the ones of an extra that is not installed fail alone.
# ruff: noqa: PLC0415
"""The ``cadder`` command line: checks, exports, reports, FEM and the design diff of a project.

Usage (from the project's repository; the project is ``[tool.cadder] project`` in the nearest
``pyproject.toml``, or ``--project package.module:PROJECT`` before the command)::

    cadder check                 # design checks + key numbers
    cadder stl [NAMES]           # parts → stl/
    cadder step [NAMES]          # parts and assemblies → step/*.step
    cadder export [NAMES] --format stl,step  # parts and assemblies in the formats named → export/
    cadder render [NAMES]        # parts + assemblies → renders/*.png
    cadder render --inspect      # all views → renders/inspect/<name>_<view>.png
    cadder render NAME --at X,Y,Z  # close-ups of a spot, cut out and with edges → renders/inspect/
    cadder part --list           # parts with profile, material and FEM state
    cadder part NAME [--json]    # a part's print/FEM properties (--json: for an FEM reviewer)
    cadder fem-status            # FEM state of every part, stale verdicts flagged
    cadder fem-summary [NAMES]   # one line per check from its recorded result (--stale, --json)
    cadder fem NAME...           # FEM check of parts → fem/results/, fem/verdicts.toml (--quick: no verdict)
    cadder fem --stale           # check every stale or missing part at once, memory-pooled (--changed-since REV)
    cadder fem-setup             # install CalculiX for the FEM checks, show the tools in use (needs no project)
    cadder diff [A [B]]          # parts changed between git revisions
    cadder plates ASSEMBLY       # an assembly's printed parts laid out on print beds → plates/
    cadder cutlist ASSEMBLY      # an assembly's cut stock and sheet parts → cutlist/
    cadder cutplan ASSEMBLY      # what stock to buy and how to cut it → cutplan/ (--part, --done: some parts)
    cadder bom [ASSEMBLY]        # bill of materials of the root assembly, sub-assemblies included
    cadder drilling [NAMES]      # drilling templates of the project's boards → drawings/
    cadder docs [SOURCE]         # the booklet (Markdown in booklet/) as HTML and PDF → build/docs/
    cadder all                   # check, stl, drilling, the project's extra outputs, render
    cadder photo COMMAND         # measure parts from photos (docs/guide/photo.md; the photo extra)
    cadder init PATH             # start a new project (needs no project)
    cadder help [TOPIC [SECTION]]  # cadder's guide, by topic and section (needs no project)

A project adds its own commands (``Project.commands``). The CLI is a Typer app.
"""

import contextlib
import functools
import http.server
import json
import math
import signal
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from cadder.checks import DesignError
from cadder.docs.build import FORMATS, build_docs
from cadder.fem.install import install_calculix
from cadder.guide import guide_text, topics_text
from cadder.photo.cli import app as photo_app
from cadder.project import Project, find_spec, load_project
from cadder.render import CLOSE_UP_SIZE, export_stls, render_close_ups, render_pngs, select, shown
from cadder.scaffold import run_init
from cadder.tools import fem_tool_lines
from cadder.types import Vec3

if TYPE_CHECKING:
    from cadder.cutplan import CutRequest


def reports_errors[**P](command: Callable[P, None]) -> Callable[P, None]:
    """Print a build error (bad design, missing tool, failed step) and exit with code 1."""

    @functools.wraps(command)
    def run(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            command(*args, **kwargs)
        except typer.Exit:  # a command's own exit code (Exit is a RuntimeError)
            raise
        except (DesignError, FileNotFoundError, RuntimeError, ValueError) as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(1) from exc

    return run


class BomFormat(StrEnum):
    """The files ``bom`` can write."""

    CSV = "csv"
    TXT = "txt"


class DocsFormat(StrEnum):
    """What ``docs`` can build."""

    HTML = "html"
    PDF = "pdf"


class Refine(StrEnum):
    """When ``fem`` solves a finer second mesh."""

    AUTO = "auto"
    ALWAYS = "always"
    NEVER = "never"


OutDir = Annotated[Path | None, typer.Option(help="Output folder.")]


def check(project: Project) -> None:
    """Run the design checks and print the key numbers."""
    project.check_design()
    if project.report is not None:
        typer.echo(project.report())
    typer.secho("Design checks passed.", fg=typer.colors.GREEN)


@contextlib.contextmanager
def stopped_by_signals() -> Iterator[None]:
    """Treat SIGTERM and SIGHUP (``kill``, a closed terminal) as Ctrl-C while inside: the FEM checks
    then stop their CalculiX runs instead of leaving them running, orphaned, after cadder is gone."""
    if threading.current_thread() is not threading.main_thread():  # only the main thread may set handlers
        yield
        return

    def interrupt(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(signal.Signals(signum).name)

    wanted = [s for s in (signal.SIGTERM, getattr(signal, "SIGHUP", None)) if s is not None]
    before = {s: signal.signal(s, interrupt) for s in wanted}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def run_fem(
    project: Project,
    names: Iterable[str],
    out: Path,
    options: object,
    record: bool,
    verbose: bool = True,
) -> bool:
    """Run the FEM checks of parts and assembly checks; True if every one passes (or is
    marginal)."""
    from cadder.fem.assembly import run_assemblies
    from cadder.fem.runner import RunOptions, run_checks

    assert isinstance(options, RunOptions)
    checks = project.assembly_checks()
    bonded = project.bonded_checks()
    parts = project.material_parts()
    part_names = [n for n in names if n not in checks]
    with stopped_by_signals():
        results = run_checks(
            parts, part_names, out, project.verdicts, options, record=record, bonded=bonded, verbose=verbose
        )
    statuses = [r.status.value for r in results]
    # an assembly is judged from its members' results, so after them
    wanted = [n for n in names if n in checks]
    wanted += [
        a.name for a in checks.values() if a.name not in wanted and part_names and set(a.members) <= set(part_names)
    ]
    if options.quick:  # an assembly is judged from official results
        wanted = []
    statuses += [r.status.value for r in run_assemblies(checks, wanted, parts, out, project.verdicts, record=record)]
    return all(s in ("PASS", "MARGINAL") for s in statuses)


def run_fem_batch(
    project: Project, stale: bool, changed_since: str | None, out: Path | None = None, record: bool = True
) -> bool:
    """Run the checks that are stale (and/or changed since a revision), one process each, all at once;
    print their summaries. True if every one passes (or is marginal). Each check's result goes to
    its own folder ``out/NAME`` (default: the project's FEM results folder); with ``record`` false
    the verdicts file is left alone. Which checks are stale is always judged on the official results."""
    from cadder.fem import batch
    from cadder.fem.report import summaries
    from cadder.fem.summary import line

    official = project.path("fem")
    folder = out or official
    wanted: list[str] = []
    if stale:
        wanted += batch.stale_names(project)
    if changed_since is not None:
        wanted += [n for n in batch.changed_names(project, changed_since) if n not in wanted]
    if not wanted:
        typer.echo("nothing to check: every verdict is current")
        return True
    typer.echo(f"checking {len(wanted)} in parallel, the memory pool gating them: {', '.join(wanted)}")
    logs = Path(tempfile.mkdtemp(prefix="cadder-fem-batch-"))
    with stopped_by_signals():
        codes = batch.run_all(wanted, sys.argv, logs, typer.echo)
    ok = all(code == 0 for code in codes.values())
    assemblies = [a.name for a in project.assembly_checks().values() if a.members and set(a.members) <= set(wanted)]
    if assemblies:  # judged from their members' fresh results
        from cadder.fem.runner import RunOptions

        reference = official if folder.resolve() != official.resolve() else None
        options = RunOptions(None, "auto", True, "", False, project.spec, reference)
        ok = run_fem(project, assemblies, folder, options, record=record) and ok
    rows = summaries(
        wanted, project.material_parts(), project.bonded_checks(), folder, project.spec, False, folder == official
    )
    typer.echo("\n".join(line(row) for row in rows))
    stopped = {row["name"] for row in rows if row.get("no_result") or row["stale"]}
    for name in (n for n, code in codes.items() if code and n in stopped):  # failed without a fresh result
        typer.secho(f"{name} did not finish:\n{batch.log_tail(logs, name)}", fg=typer.colors.RED, err=True)
    typer.echo(f"solver output of each check: {logs}/NAME.log")
    return ok


def fem_status(project: Project, check_geometry: bool) -> list[str]:
    """The FEM state of every part and assembly check."""
    from cadder.fem.assembly import assembly_status_lines
    from cadder.fem.report import status_lines

    parts = project.parts()
    bonded = project.bonded_checks()
    lines = status_lines(list(parts), parts, project.verdicts, check_geometry, project.spec, bonded)
    checks = project.assembly_checks()
    return lines + assembly_status_lines(checks, project.material_parts(), project.verdicts)


def serve(folder: Path, port: int) -> None:
    """Serve a report folder on localhost until interrupted, and open it in the browser."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        typer.echo(f"serving {folder.name} at {url} (Ctrl-C to stop)")
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            typer.echo()


def diff(
    project: Project,
    rev_a: str,
    rev_b: str,
    all_parts: bool,
    as_json: bool,
    open_report: bool,
    serve_port: int | None,
    html: bool,
    out: Path,
) -> None:
    """Show the parts added, removed or changed between two git revisions."""
    from cadder.diff.assembly import format_assemblies
    from cadder.diff.compare import format_report, to_json
    from cadder.diff.report import write_report
    from cadder.diff.run import DiffError, run_diff
    from cadder.diff.source import format_source

    try:
        result = run_diff(project, rev_a, rev_b, out)
    except DiffError as error:
        typer.secho(f"cadder diff: {error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from error
    before, after, changes, assemblies, info = (
        result.before,
        result.after,
        result.parts,
        result.assemblies,
        result.source,
    )
    if as_json:
        typer.echo(to_json(before, after, changes, assemblies))
    else:
        typer.echo(format_report(before, after, changes, all_parts))
        typer.echo()
        typer.echo(format_assemblies(assemblies, all_parts))
        if text := format_source(info):
            typer.echo()
            typer.echo(text)
    if html:
        try:
            report = write_report(before, after, changes, out / "reports", assemblies, info)
        except FileNotFoundError as exc:
            typer.echo(f"\nno HTML report: {exc}", err=True)
            return
        typer.echo(f"\nreport: {report}", err=as_json)
        if serve_port is not None:
            serve(report.parent, serve_port)
        elif open_report:
            webbrowser.open(report.as_uri())


def _check_command(ctx: typer.Context) -> None:
    """Run the design checks and print the project's key numbers."""
    project: Project = ctx.obj
    check(project)


def _stl_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Part names (default: all).")] = None,
    out: OutDir = None,
) -> None:
    """Export the printed parts to STL, into stl/."""
    project: Project = ctx.obj
    export_stls(project, names, out, log=typer.echo)


def _step_command(
    ctx: typer.Context,
    names: Annotated[
        list[str] | None, typer.Argument(help="Part or assembly names (default: the assemblies and the made parts).")
    ] = None,
    out: OutDir = None,
    print_frame: Annotated[
        bool, typer.Option(help="Export parts as they are printed (default: their model frame).")
    ] = False,
    include_reference: Annotated[
        bool, typer.Option("--reference/--no-reference", help="Include reference geometry in assemblies.")
    ] = True,
) -> None:
    """Export parts and assemblies to STEP, into step/.

    The files have exact surfaces, names, face colors and placements, and one shape per distinct part. A name
    that is both a part and an assembly gives NAME.step and NAME_assembly.step. With --no-reference the
    assembly goes into NAME-no-reference.step without walls, floors and other reference geometry.
    """
    from cadder.step import export_steps

    project: Project = ctx.obj
    export_steps(project, names, out, print_frame=print_frame, include_reference=include_reference, log=typer.echo)


def _export_command(
    ctx: typer.Context,
    names: Annotated[
        list[str] | None, typer.Argument(help="Part or assembly names (default: the assemblies and the made parts).")
    ] = None,
    fmt: Annotated[
        str,
        typer.Option(
            "--format",
            help="Formats, separated by commas: stl, step, step-no-reference and bom (last two for assemblies only).",
        ),
    ] = "",
    out: OutDir = None,
) -> None:
    """Export parts and assemblies in one or more formats, into export/.

    Without names, everything is written in those of the formats that fit it: an STL only for printed parts. A
    part given by name is written in any format a part has. These are the files of the studio's Download menu.
    """
    from cadder.formats import export_files

    project: Project = ctx.obj
    keys = [key.strip().lower() for key in fmt.split(",") if key.strip()]
    export_files(project, keys, names, out, log=typer.echo)


def _point(text: str) -> Vec3:
    """The point written as ``X,Y,Z``."""
    try:
        x, y, z = (float(value) for value in text.split(","))
    except ValueError:
        raise typer.BadParameter(f"--at {text!r}: a point is three numbers, X,Y,Z") from None
    if not all(math.isfinite(value) for value in (x, y, z)):
        raise typer.BadParameter(f"--at {text!r}: a point is three numbers, X,Y,Z")
    return x, y, z


def _render_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Part or assembly names (default: all).")] = None,
    out: OutDir = None,
    inspect: Annotated[
        bool,
        typer.Option(help="Render all views (iso, rear iso, front, rear, left, right, top) to renders/inspect/."),
    ] = False,
    at: Annotated[
        list[str] | None,
        typer.Option(
            metavar="X,Y,Z",
            help="Close-ups of the spot round this point of one part or assembly (mm, in its model frame), cut out "
            "and with its edges drawn, in all views to renders/inspect/. Repeat it for more spots.",
        ),
    ] = None,
    size: Annotated[
        float | None, typer.Option(help=f"Side of the cube that --at shows, in mm (default: {CLOSE_UP_SIZE:g}).")
    ] = None,
    transparent: Annotated[bool, typer.Option("--transparent", help="No background.")] = False,
    crop: Annotated[
        bool, typer.Option("--crop", help="Cut the pictures down to what they show, and a small margin.")
    ] = False,
    scale: Annotated[
        float, typer.Option(min=0.1, max=4, help="Size of the pictures: 1 is 1600 x 1200 pixels before --crop.")
    ] = 1,
) -> None:
    """Render parts and assemblies to PNG, into renders/."""
    from cadder.render_vtk import ImageOptions  # loads numpy

    project: Project = ctx.obj
    options = ImageOptions(transparent, crop, scale)
    if at:
        if not names or len(names) != 1:
            raise typer.BadParameter("--at takes a point of one part or assembly: name it")
        if size is not None and not (size > 0 and math.isfinite(size)):
            raise typer.BadParameter("--size must be above 0")
        points = [_point(text) for text in at]
        render_close_ups(project, names[0], points, size or CLOSE_UP_SIZE, out, options, log=typer.echo)
        return
    if size is not None:
        raise typer.BadParameter("--size goes with --at")
    render_pngs(project, names, out, inspect, options, log=typer.echo)


def _part_command(
    ctx: typer.Context,
    name: Annotated[str | None, typer.Argument(help="Part name, or bonded check name.")] = None,
    list_all: Annotated[bool, typer.Option("--list", help="List all parts and bonded checks.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print as JSON.")] = False,
    stl: Annotated[Path | None, typer.Option(help="Write the part (analysis frame) to this STL file.")] = None,
) -> None:
    """Show a part's print profile, material and FEM properties."""
    project: Project = ctx.obj
    from cadder import report

    parts = project.parts()
    bonded = project.bonded_checks()
    if stl is not None and name:
        report.export_part_stl(name, stl, parts)
    elif list_all or not name:
        typer.echo(report.list_parts(parts, bonded))
    else:
        typer.echo(
            report.part_json(name, parts, project.notes, bonded) if as_json else report.part_text(name, parts, bonded)
        )


def _fem_command(
    ctx: typer.Context,
    names: Annotated[
        list[str] | None,
        typer.Argument(
            help="Part names, bonded check names, or assembly check names (judged from the members' "
            "recorded results; checks whose members were all just checked are included)."
        ),
    ] = None,
    stale: Annotated[
        bool,
        typer.Option(
            "--stale",
            help="Check every part and bonded check with no result or an out-of-date one: one process each, "
            "all at once, held back by the memory pool. Ends with their summaries. With --out DIR, each "
            "check's result goes to DIR/NAME (as for one part); with --no-record, no verdict is recorded.",
        ),
    ] = False,
    changed_since: Annotated[
        str | None,
        typer.Option(
            "--changed-since",
            metavar="REV",
            help="Like --stale, for the parts whose geometry changed since git revision REV (and the "
            "bonded checks with such a member); with --stale, both.",
        ),
    ] = None,
    size: Annotated[float | None, typer.Option(help="Element size near loads in mm (default by size).")] = None,
    refine: Annotated[
        Refine,
        typer.Option(help="Solve a finer second mesh: only near a limit, always, or never."),
    ] = Refine.AUTO,
    uniform: Annotated[bool, typer.Option(help="Same element size everywhere.")] = False,
    solver: Annotated[str, typer.Option(help="CalculiX solver (default: SPOOLES).")] = "",
    viz: Annotated[bool, typer.Option(help="Also write pictures and .vtu files.")] = False,
    ccx_timeout: Annotated[
        float | None,
        typer.Option(
            min=0,
            help="CPU seconds (all threads) one CalculiX run may take; 0: no limit. Default: from the mesh "
            "size, and on the fine mesh from how long the coarse mesh's runs took.",
        ),
    ] = None,
    no_record: Annotated[
        bool,
        typer.Option(
            "--no-record",
            help="Diagnostic run: leave the verdicts file alone (use --out to keep results apart).",
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", help="Also print the solver log (it is always in <result>/run.log).")
    ] = False,
    quick: Annotated[
        bool,
        typer.Option(
            "--quick",
            help="Not a verdict: a coarse single mesh (sizes x1.75 unless --size), no pictures, nothing "
            "recorded, results in <results>/_quick. For iterating on a design.",
        ),
    ] = False,
    bypass_quick_run: Annotated[
        bool,
        typer.Option(
            "--bypass-quick-run",
            help="Run the official check although the stored quick run of the same inputs failed "
            "(a failed sanity check or a solver error), which otherwise refuses it.",
        ),
    ] = False,
    out: OutDir = None,
) -> None:
    """FEM check of parts, bonded checks and assembly checks (needs the fem extra and `fem-setup`).

    Exits with 1 unless all pass or are marginal. Ends each part with its summary. The results are in
    fem/results/, with the solver log in run.log of each check's folder; the verdicts are in fem/verdicts.toml.
    """
    project: Project = ctx.obj
    from cadder.fem.quick import QUICK_DIR
    from cadder.fem.runner import RunOptions

    names = names or []
    batch = stale or changed_since is not None
    if batch and names:
        raise typer.BadParameter("--stale and --changed-since choose the checks themselves: no names")
    if not batch and not names:
        raise typer.BadParameter("name the checks to run, or use --stale or --changed-since REV")
    if batch:
        from cadder.diff.run import DiffError

        try:
            passed = run_fem_batch(project, stale, changed_since, out, record=not no_record)
        except DiffError as error:  # --changed-since REV: REV could not be built
            typer.secho(f"cadder fem: {error}", fg=typer.colors.RED, err=True)
            raise typer.Exit(1) from error
        if not passed:
            raise typer.Exit(1)
        return
    if quick and (viz or refine is not Refine.AUTO or bypass_quick_run or no_record):
        raise typer.BadParameter(
            "--quick is a coarse single mesh, recorded nowhere: it takes no --viz, --refine, "
            "--no-record or --bypass-quick-run"
        )
    if quick and (assemblies := [n for n in names if n in project.assembly_checks()]):
        raise typer.BadParameter(
            f"--quick checks parts, not assembly checks (judged from recorded results): {assemblies}"
        )
    official = project.path("fem")
    folder = out or (official / QUICK_DIR if quick else official)
    reference = official if folder.resolve() != official.resolve() else None
    options = RunOptions(
        size,
        "never" if quick else refine.value,
        not uniform,
        solver,
        viz,
        project.spec,
        reference,
        ccx_timeout=ccx_timeout,
        quick=quick,
        bypass_quick_run=bypass_quick_run,
    )
    if not run_fem(project, names, folder, options, record=not (no_record or quick), verbose=verbose):
        raise typer.Exit(1)


def _fem_status_command(
    ctx: typer.Context,
    no_geometry: Annotated[
        bool, typer.Option("--no-geometry", help="Skip the geometry hash (spec changes only).")
    ] = False,
) -> None:
    """Show the FEM state of every part and bonded check; stale verdicts are flagged."""
    project: Project = ctx.obj
    typer.echo("\n".join(fem_status(project, not no_geometry)))


def _fem_summary_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Part or bonded check names (default: all).")] = None,
    stale: Annotated[bool, typer.Option("--stale", help="Only checks with no result or an out-of-date one.")] = False,
    all_: Annotated[bool, typer.Option("--all", help="Every checkable part and bonded check (the default).")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="JSON: one object per check.")] = False,
    no_geometry: Annotated[
        bool, typer.Option("--no-geometry", help="Skip the geometry hash (spec changes only).")
    ] = False,
    out: OutDir = None,
) -> None:
    """Show one line per check from its recorded result. Runs nothing.

    The line has the verdict, whether it is fresh or stale, the governing criterion, what changed since the
    previous run and what to doubt.
    """
    from cadder.fem.report import UnknownCheckError, project_summaries
    from cadder.fem.summary import line

    project: Project = ctx.obj
    if names and (stale or all_):
        raise typer.BadParameter("name the checks, or use --stale or --all, not both")
    try:
        rows = project_summaries(project, names or [], stale, out or project.path("fem"), not no_geometry)
    except UnknownCheckError as error:
        raise typer.BadParameter(str(error)) from None
    typer.echo(json.dumps(rows, indent=2) if as_json else "\n".join(line(r) for r in rows))


def _fem_setup_command(
    force: Annotated[bool, typer.Option(help="Reinstall CalculiX even if it is installed.")] = False,
) -> None:
    """Install CalculiX (conda-forge's build) for the FEM checks and show the tools they use (needs no project)."""
    install_calculix(force, log=typer.echo)
    typer.echo("\n".join(fem_tool_lines()))


def _help_command(
    topic: Annotated[str | None, typer.Argument(help="A topic (default: list them), such as fem.")] = None,
    section: Annotated[
        list[str] | None, typer.Argument(help="A section of it (default: list them), such as supports.")
    ] = None,
    everything: Annotated[bool, typer.Option("--all", help="Print the text of the sections inside it too.")] = False,
) -> None:
    """Print cadder's guide, by topic and section (needs no project).

    Part of a name is enough, in any case. For the options of a command, use `cadder COMMAND --help`; for a
    project's own booklet, `cadder docs`.
    """
    typer.echo(guide_text(topic, " ".join(section or []), everything) if topic else topics_text())


def _diff_command(
    ctx: typer.Context,
    rev_a: Annotated[str, typer.Argument(help="Base revision.")] = "HEAD",
    rev_b: Annotated[str, typer.Argument(help="Revision to compare (default: working tree).")] = "WORKTREE",
    all_parts: Annotated[bool, typer.Option("--all", help="Also list unchanged parts.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the comparison as JSON.")] = False,
    open_report: Annotated[bool, typer.Option("--open", help="Open the HTML report in the browser.")] = False,
    serve_report: Annotated[bool, typer.Option("--serve", help="Serve the report on localhost.")] = False,
    port: Annotated[int, typer.Option(help="Port for --serve.")] = 8765,
    no_html: Annotated[bool, typer.Option("--no-html", help="Skip the HTML report.")] = False,
    out: OutDir = None,
) -> None:
    """Show the parts added, removed or changed between two git revisions."""
    project: Project = ctx.obj
    folder = out or project.path("build") / "diff"
    port_or_none = port if serve_report else None
    diff(
        project,
        rev_a,
        rev_b,
        all_parts,
        as_json,
        open_report,
        port_or_none,
        not no_html,
        folder,
    )


def _plates_command(
    ctx: typer.Context,
    assembly: Annotated[str, typer.Argument(help="The assembly whose printed parts to lay out.")],
    bed: Annotated[str | None, typer.Option(help="Bed size WIDTHxDEPTH in mm (default: the project's).")] = None,
    height: Annotated[float | None, typer.Option(help="Largest print height in mm (default: the project's).")] = None,
    gap: Annotated[float, typer.Option(help="Space between parts (mm).")] = 5,
    out: OutDir = None,
) -> None:
    """Lay out an assembly's printed parts on print beds: one STL per plate and parts.txt.

    Each material and print profile gets plates of its own. The files go into plates/<assembly>/. Exits with 1
    if a part doesn't fit the printer. Writes nothing for an assembly without printed parts.
    """
    from cadder.layout import pack, parse_bed, printed_parts, write_plates

    project: Project = ctx.obj
    assemblies = project.assemblies()
    if assembly not in assemblies:
        raise typer.BadParameter(f"no assembly {assembly!r}; there are: {', '.join(sorted(assemblies))}")
    try:
        size = parse_bed(bed) if bed else project.print_bed_mm
    except ValueError as error:
        raise typer.BadParameter(str(error)) from None
    parts = printed_parts(assemblies[assembly].model())
    if not parts:
        typer.echo(f"{assembly} has no printed parts: nothing to lay out")
        return
    layout = pack(parts, size, gap, height or project.print_height_mm)
    for path in write_plates(layout, out or project.path("plates") / assembly):
        typer.echo(f"wrote {shown(project, path)}")
    typer.echo(layout.parts_list(), nl=False)
    if layout.too_big:
        raise typer.Exit(1)


def _cutlist_command(
    ctx: typer.Context,
    assembly: Annotated[str, typer.Argument(help="The assembly whose cut parts to list.")],
    out: OutDir = None,
) -> None:
    """List an assembly's parts cut from stock and sheet, grouped by stock with each one's total.

    Printed, and written to cutlist/<assembly>.csv and .txt.
    """
    from cadder.cutlist import cut_list, cut_list_text, write_cut_list

    project: Project = ctx.obj
    assemblies = project.assemblies()
    if assembly not in assemblies:
        raise typer.BadParameter(f"no assembly {assembly!r}; there are: {', '.join(sorted(assemblies))}")
    rows = cut_list(assemblies[assembly].model(), project.ledger())
    for path in write_cut_list(rows, out or project.path("cutlist"), assembly):
        typer.echo(f"wrote {shown(project, path)}")
    typer.echo(cut_list_text(rows), nl=False)


def _docs_command(
    ctx: typer.Context,
    source: Annotated[
        Path | None,
        typer.Argument(help="The booklet's Markdown folder (default: [tool.cadder.docs] source, booklet/)."),
    ] = None,
    formats: Annotated[
        list[DocsFormat] | None, typer.Option("--format", help="What to build (default: both).")
    ] = None,
    out: OutDir = None,
    strict: Annotated[bool, typer.Option(help="Fail on a warning.")] = False,
) -> None:
    """Build the project's booklet from Markdown: HTML and PDF (needs the docs extra).

    Writes index.html and <project>.pdf into build/docs/.
    """
    project: Project = ctx.obj
    project.check_design()
    wanted = [chosen.value for chosen in formats] if formats else FORMATS
    source = source.resolve() if source else None
    for path in build_docs(project, source, out.resolve() if out else None, wanted, strict):
        typer.echo(f"wrote {shown(project, path)}")


def _cutplan_command(
    ctx: typer.Context,
    assembly: Annotated[
        str | None, typer.Argument(help="The assembly whose cut parts to plan (optional with --request).")
    ] = None,
    parts: Annotated[
        list[str] | None,
        typer.Option(
            "--part",
            metavar="PART[=COUNT]",
            help="Cut only this part, by IPN or name (repeat for more; no count: all the assembly has).",
        ),
    ] = None,
    done: Annotated[
        list[str] | None,
        typer.Option(
            "--done", metavar="PART[=COUNT]", help="Leave out this part, which is cut already (repeat for more)."
        ),
    ] = None,
    request_file: Annotated[
        str | None,
        typer.Option(
            "--request",
            metavar="FILE",
            help="Read the request from a JSON file (-: stdin); other options override it.",
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(help="Name of the plan and its files (default: ASSEMBLY, or ASSEMBLY-partial for some parts)."),
    ] = None,
    out: OutDir = None,
    paper: Annotated[str, typer.Option(help="Paper of the PDF: a4, a3 or letter (landscape).")] = "a4",
    kerf: Annotated[
        float | None, typer.Option(help="The saw's kerf in mm, for all stock (default: each stock's).")
    ] = None,
    seed: Annotated[
        int | None, typer.Option(help="Seed of the search: the same seed gives the same plan (default: 0).")
    ] = None,
    effort: Annotated[
        int | None, typer.Option(help="Restarts of the search (more: slower, maybe fewer bars; default: 100).")
    ] = None,
    default_bar: Annotated[
        float | None, typer.Option(help="Length (mm) of bars for stock that Project.stock does not list.")
    ] = None,
    default_sheet: Annotated[
        str | None, typer.Option(help="Size (LENGTHxWIDTH, mm) of sheets for stock that Project.stock does not list.")
    ] = None,
    layout: Annotated[
        str | None,
        typer.Option(
            metavar="LAYOUT",
            help="How sheets are cut: free (any cuts through the whole piece), rip-first (rip the whole sheet, "
            "crosscut each strip, trim) or crosscut-first (crosscut the whole sheet, rip each section, trim) "
            "(default: Project.cutting, or free).",
        ),
    ] = None,
    order: Annotated[
        str | None,
        typer.Option(
            metavar="ORDER",
            help="Which cut of a sheet or bar comes first: edge (the pieces come off one by one) or middle-out "
            "(halve it, then each half) (default: Project.cutting, or edge).",
        ),
    ] = None,
    max_cut: Annotated[
        float | None,
        typer.Option(help="The longest cut of a sheet (mm) the saw can make; 0: any (default: Project.cutting)."),
    ] = None,
    stock: Annotated[
        list[str] | None,
        typer.Option(
            "--stock",
            metavar="STOCK=SIZE[*COUNT]",
            help="Stock on hand for this plan, cut first and in the order given: 'Plywood 18 mm=900x800' "
            "(along the grain first), or a bar's length (repeat for more).",
        ),
    ] = None,
    buy: Annotated[
        bool | None, typer.Option(help="Buy what the stock on hand doesn't hold, or list those pieces as not cut.")
    ] = None,
    inventory_file: Annotated[
        Path | None, typer.Option("--inventory", help="Leftover stock to cut first (default: Project.inventory).")
    ] = None,
    update_inventory: Annotated[
        bool,
        typer.Option(
            help="Write the inventory as it is after this plan (less what it uses, plus the offcuts it keeps)."
        ),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the plan as JSON and write nothing.")] = False,
) -> None:
    """Plan how to cut an assembly's parts from stock: what to buy and how to cut it.

    Bars cut to length and rectangles cut from sheet (by cuts through the whole sheet, in an order
    the plan gives). Writes <assembly>.pdf (drawings to print), .txt, .csv (what to buy) and .json into cutplan/.
    --part and --done plan some of the parts, into <assembly>-partial.*.
    The stock a project buys is in Project.stock; leftovers from earlier jobs are in its inventory file,
    which the plan cuts first, by priority; --stock adds more for one plan. With an inventory,
    <assembly>.inventory.toml is the inventory after the plan (--update-inventory writes it over the
    inventory file). Exits with 1 if some part could not be planned.
    """
    from cadder.cutplan import (
        PAPERS,
        RequestError,
        parse_sheet_size,
        plan_dict,
        plan_pdf,
        plan_request,
        plan_text,
        write_cut_plan,
    )
    from cadder.cutplan.inventory import inventory_toml, load_inventory

    project: Project = ctx.obj
    if paper not in PAPERS:
        raise typer.BadParameter(f"paper {paper!r}: one of {', '.join(PAPERS)}")
    inventory_path = inventory_file or project.inventory_path()
    if update_inventory and (as_json or inventory_path is None):
        raise typer.BadParameter(
            "--update-inventory needs an inventory file (--inventory, or Project.inventory), not --json"
        )
    try:
        request = _cut_request(
            request_file,
            parts,
            done,
            stock,
            layout,
            max_cut,
            order,
            buy=buy,
            assembly=assembly,
            name=name,
            kerf_mm=kerf,
            seed=seed,
            effort=effort,
            default_bar_mm=default_bar,
            default_sheet_mm=None if default_sheet is None else parse_sheet_size(default_sheet),
        )
        leftovers = () if inventory_path is None else load_inventory(inventory_path)
    except ValueError as error:
        raise typer.BadParameter(str(error)) from None
    try:
        found = plan_request(project, request, leftovers)
    except RequestError as error:
        raise typer.BadParameter(str(error)) from None
    keeps_inventory = inventory_path is not None
    if as_json:
        typer.echo(json.dumps(plan_dict(found), indent=2, ensure_ascii=False))
    else:
        pdf = plan_pdf(found, paper)
        for path in write_cut_plan(
            found, out or project.path("cutplan"), found.name, pdf, leftovers if keeps_inventory else None
        ):
            typer.echo(f"wrote {shown(project, path)}")
        typer.echo(plan_text(found), nl=False)
    if found.problems:
        if update_inventory:
            typer.echo("inventory not updated: the plan is incomplete")
        raise typer.Exit(1)
    if update_inventory and inventory_path is not None:
        inventory_path.parent.mkdir(parents=True, exist_ok=True)
        inventory_path.write_text(inventory_toml(found.inventory_after(leftovers)))
        typer.echo(f"updated {shown(project, inventory_path)}")


def _cut_request(
    source: str | None,
    parts: list[str] | None,
    done: list[str] | None,
    stock: list[str] | None,
    layout: str | None,
    max_cut: float | None,
    order: str | None,
    **options: Any,
) -> CutRequest:
    """The request of ``cadder cutplan``: the JSON of ``source`` (a file, or ``-``: stdin), if there is
    one, with the options that are given (not ``None``) in place of its own."""
    from cadder.cutplan import CutRequest, CuttingRules, Layout, Order, PartCount, RequestError
    from cadder.cutplan.request import parse_stock

    given = {name: value for name, value in options.items() if value is not None}
    if parts or done:  # a choice of parts replaces the file's
        given["parts"] = tuple(PartCount.parse(text) for text in parts or ())
        given["done"] = tuple(PartCount.parse(text) for text in done or ())
    if stock:  # in the order given, the last of priority 0: before the stock of an inventory that starts at 1
        given["stock"] = tuple(parse_stock(text, index - len(stock)) for index, text in enumerate(stock, 1))
    cutting = CuttingRules(
        None if layout is None else Layout.parse(layout), max_cut, None if order is None else Order.parse(order)
    )
    if source is None:
        if "assembly" not in given:
            raise RequestError("name an assembly, or give a --request")
        return CutRequest(cutting=cutting, **given)
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except OSError as error:
        raise RequestError(f"can't read the request {source}: {error.strerror}") from None
    asked = CutRequest.from_json(text, given.get("assembly"))
    return replace(asked, cutting=cutting.over(asked.cutting), **given)


def _bom_command(
    ctx: typer.Context,
    assembly: Annotated[str | None, typer.Argument(help="The assembly to list; none: the project's root.")] = None,
    fmt: Annotated[
        list[BomFormat] | None, typer.Option("--format", help="Write a file (csv, txt; repeat for both), not print.")
    ] = None,
    out: OutDir = None,
) -> None:
    """List an assembly's parts and how many of each (bill of materials), sub-assemblies included.

    Printed; with --format written to bom/<assembly>.csv or .txt instead.
    """
    from cadder.bom import bom, bom_text, write_bom

    project: Project = ctx.obj
    assemblies = project.assemblies()
    if assembly is not None and assembly not in assemblies:
        raise typer.BadParameter(f"no assembly {assembly!r}; there are: {', '.join(sorted(assemblies))}")
    try:
        found = assemblies[assembly] if assembly else project.top_assembly()
    except LookupError as error:
        raise typer.BadParameter(f"{error}; or name an assembly") from None
    table = bom(found.model(), ledger=project.ledger())
    if not fmt:
        typer.echo(bom_text(table), nl=False)
        return
    for path in write_bom(table, out or project.path("bom"), found.name, [f.value for f in dict.fromkeys(fmt)]):
        typer.echo(f"wrote {shown(project, path)}")


def _ipn_command(
    ctx: typer.Context,
    sync: Annotated[
        bool, typer.Option("--sync", help="Number the new parts and retire the ones that are gone.")
    ] = False,
) -> None:
    """Show the project's IPN ledger (sequential part numbers for its own parts), or update it.

    Needs ``ipn_ledger`` in the project; without it IPNs come from the parts' names.
    """
    project: Project = ctx.obj
    path = project.ledger_path()
    if path is None:
        raise typer.BadParameter("this project keeps no IPN ledger: set ipn_ledger on its Project")
    ledger = project.ledger()
    assert ledger is not None
    if sync:
        new = ledger.synced(project.parts().values())
        added = sorted(set(new.parts) - set(ledger.parts))
        gone = sorted(set(new.retired) - set(ledger.retired))
        new.write(path)
        typer.echo(f"wrote {shown(project, path)}: {len(added)} added, {len(gone)} retired")
        for name in added:
            typer.echo(f"  + {new.parts[name]}  {name}")
        for name in gone:
            typer.echo(f"  - {new.retired[name]}  {name}")
        return
    problems = ledger.problems(project.parts().values())
    typer.echo(ledger.text(), nl=False)
    for problem in problems:
        typer.secho(problem, fg=typer.colors.RED, err=True)
    if problems:
        raise typer.Exit(1)


def _studio_command(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(help="Port on 127.0.0.1.")] = 8766,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open it in the browser.")] = True,
) -> None:
    """Browse the project's assemblies and parts in 3D (cadder studio; needs the studio extra)."""
    project: Project = ctx.obj
    try:
        from cadder.studio.server import run as run_studio
    except ImportError as error:
        raise typer.BadParameter(f"cadder studio needs the studio extra ({error.name} is missing)") from None
    run_studio(project.spec, project.root, project.source_dirs, port, open_browser)


def _freecad_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="FreeCAD assembly names (default: all).")] = None,
    export_only: Annotated[bool, typer.Option("--export-only", help="Write STLs and manifest, skip FreeCAD.")] = False,
    out: OutDir = None,
) -> None:
    """Build the project's FreeCAD assemblies into freecad/<name>.FCStd (needs FreeCAD 1.x for the build step)."""
    project: Project = ctx.obj
    from cadder.freecad.export import build_assembly, export_assembly

    assemblies = project.freecad_assemblies()
    folder = out or project.path("freecad")
    for name in select(names, assemblies):
        manifest = export_assembly(assemblies[name], folder, log=typer.echo)
        if not export_only:
            build_assembly(manifest, log=typer.echo)


def write_drilling(project: Project, names: Iterable[str] | None = None, out: Path | None = None) -> list[Path]:
    """Write the drilling templates of the project's boards (default: all) into ``out`` (default:
    the project's ``drilling`` folder); returns the paths."""
    from cadder.drilling import DrillingSheets

    boards = project.drilled_boards()
    folder = out or project.path("drilling")
    written: list[Path] = []
    for name in select(names, boards):
        board = boards[name]
        if not board.command:
            board = replace(board, command=f"`cadder drilling {name}`")
        for path in DrillingSheets(board).write(folder):
            typer.echo(f"wrote {shown(project, path)}")
            written.append(path)
    return written


def _drilling_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Board names (default: all).")] = None,
    out: OutDir = None,
) -> None:
    """Write drilling templates of the project's boards (Project.drilled_boards), into drawings/.

    A 1:1 template as SVG and as a PDF centered on A0, A4 dimension sheets and a hole table.
    """
    project: Project = ctx.obj
    project.check_design()
    write_drilling(project, names, out)


def _all_command(ctx: typer.Context) -> None:
    """Run check, stl, drilling, the project's extra outputs and render."""
    project: Project = ctx.obj
    check(project)
    export_stls(project, log=typer.echo)
    write_drilling(project)
    for step in project.all_steps:
        step()
    render_pngs(project, log=typer.echo)


#: The commands every project has, in the order the help lists them
_COMMANDS: tuple[tuple[str, Callable[..., None]], ...] = (
    ("check", _check_command),
    ("stl", _stl_command),
    ("step", _step_command),
    ("export", _export_command),
    ("render", _render_command),
    ("part", _part_command),
    ("fem", _fem_command),
    ("fem-status", _fem_status_command),
    ("fem-summary", _fem_summary_command),
    ("fem-setup", _fem_setup_command),
    ("diff", _diff_command),
    ("plates", _plates_command),
    ("cutlist", _cutlist_command),
    ("cutplan", _cutplan_command),
    ("bom", _bom_command),
    ("docs", _docs_command),
    ("ipn", _ipn_command),
    ("studio", _studio_command),
    ("freecad", _freecad_command),
    ("drilling", _drilling_command),
    ("all", _all_command),
    ("help", _help_command),
)


#: The ones of these that need none, and so run without loading it
_WITHOUT_PROJECT: dict[str, Callable[..., None]] = {"fem-setup": _fem_setup_command, "help": _help_command}


def make_app(project: Project, prog_name: str = "cadder") -> typer.Typer:
    """The command-line app for ``project``, with its own commands added."""
    app = typer.Typer(
        name=prog_name,
        help=f"cadder for {project.name}: checks, exports, reports, FEM and the design diff.",
        no_args_is_help=True,
        add_completion=False,
        context_settings={"obj": project},  # how the commands get the project
    )

    for name, command in _COMMANDS:
        app.command(name)(reports_errors(command))

    app.add_typer(photo_app, name="photo")

    if project.commands is not None:
        project.commands(app)
    return app


def run(project: Project, args: list[str] | None = None, prog_name: str = "cadder") -> None:
    """Run the app of ``project`` on ``args`` (default: the command line)."""
    make_app(project, prog_name)(args=args, prog_name=prog_name)


def main() -> None:
    """Entry point of ``cadder`` / ``python -m cadder``: ``[--project SPEC] COMMAND ...``."""
    args = sys.argv[1:]
    if args[:1] == ["init"]:
        run_init(args[1:])
        return
    spec = None
    if args[:1] == ["--project"] and len(args) > 1:
        spec, args = args[1], args[2:]
    elif args and args[0].startswith("--project="):
        spec, args = args[0].split("=", 1)[1], args[1:]
    if args and args[0] in _WITHOUT_PROJECT:
        app = typer.Typer(add_completion=False)
        app.command()(reports_errors(_WITHOUT_PROJECT[args[0]]))
        app(args=args[1:], prog_name=f"cadder {args[0]}")
        return
    spec = spec or find_spec()
    if not spec:
        typer.secho(
            "No project: pass --project package.module:PROJECT or set [tool.cadder] project in pyproject.toml.",
            fg=typer.colors.RED,
            err=True,
        )
        raise SystemExit(2)
    run(load_project(spec), args)
