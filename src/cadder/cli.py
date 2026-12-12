"""The ``cadder`` command line: checks, exports, reports, FEM and the design diff of a project.

Usage (from the project's repository; the project is ``[tool.cadder] project`` in the nearest
``pyproject.toml``, or ``--project package.module:PROJECT`` before the command)::

    cadder check                 # design checks + key numbers
    cadder stl [NAMES]           # parts → stl/
    cadder render [NAMES]        # parts + assemblies → renders/*.png (PythonSCAD app)
    cadder render --inspect      # all views → renders/inspect/<name>_<view>.png
    cadder csg NAME              # a part or assembly as OpenSCAD CSG (the PythonSCAD preview)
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
    cadder bom [ASSEMBLY]        # bill of materials of the root assembly, sub-assemblies included
    cadder drilling [NAMES]      # drilling templates of the project's boards → drawings/
    cadder all                   # check, stl, drilling, the project's extra outputs, render
    cadder photo COMMAND         # measure parts from photos (docs/photo.md; the photo extra)
    cadder init PATH             # start a new project (needs no project)

A project adds its own commands (``Project.commands``). The CLI is a Typer app.
"""

import contextlib
import functools
import json
import signal
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from cadder.checks import DesignError
from cadder.project import Project, find_spec, load_project
from cadder.render import export_stls, render_pngs, select, shown, target_csg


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


class Refine(StrEnum):
    """When ``fem`` solves a finer second mesh."""

    AUTO = "auto"
    ALWAYS = "always"
    NEVER = "never"


OutDir = Annotated[Path | None, typer.Option(help="Output folder.")]
PythonscadBinary = Annotated[str | None, typer.Option("--pythonscad", help="Path to the PythonSCAD binary.")]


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


def run_fem_batch(project: Project, stale: bool, changed_since: str | None) -> bool:
    """Run the checks that are stale (and/or changed since a revision), one process each, all at once;
    print their summaries. True if every one passes (or is marginal)."""
    from cadder.fem import batch
    from cadder.fem.report import summaries
    from cadder.fem.summary import line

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
        codes = batch.run_all(wanted, sys.argv, logs)
    ok = all(code == 0 for code in codes.values())
    assemblies = [a.name for a in project.assembly_checks().values() if a.members and set(a.members) <= set(wanted)]
    if assemblies:  # judged from their members' fresh results
        from cadder.fem.runner import RunOptions

        options = RunOptions(None, "auto", True, "", False, project.spec, None)
        ok = run_fem(project, assemblies, project.path("fem"), options, record=True) and ok
    rows = summaries(
        wanted, project.material_parts(), project.bonded_checks(), project.path("fem"), project.spec, False, True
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
    import http.server
    import webbrowser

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
    from cadder.diff.run import run_diff
    from cadder.diff.source import format_source

    result = run_diff(project, rev_a, rev_b, out)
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
            import webbrowser

            webbrowser.open(report.as_uri())


def _check_command(ctx: typer.Context) -> None:
    """Run the design checks and print the key numbers."""
    project: Project = ctx.obj
    check(project)


def _stl_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Part names (default: all).")] = None,
    out: OutDir = None,
) -> None:
    """Export parts to STL."""
    project: Project = ctx.obj
    export_stls(project, names, out, log=typer.echo)


def _render_command(
    ctx: typer.Context,
    names: Annotated[list[str] | None, typer.Argument(help="Part or assembly names (default: all).")] = None,
    out: OutDir = None,
    inspect: Annotated[
        bool,
        typer.Option(help="Render all views (iso, rear iso, front, rear, left, right, top) to renders/inspect/."),
    ] = False,
    pythonscad: PythonscadBinary = None,
) -> None:
    """Render parts and assemblies to PNG (needs PythonSCAD)."""
    project: Project = ctx.obj
    render_pngs(project, names, out, pythonscad, inspect, log=typer.echo)


def _csg_command(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Part or assembly name.")],
    out: Annotated[Path | None, typer.Option(help="Write to this file (default: standard output).")] = None,
) -> None:
    """Print a part or assembly as OpenSCAD CSG, for the PythonSCAD app (``preview.py``).

    ``import()`` paths are relative to the output file's folder, or to the current folder.
    """
    project: Project = ctx.obj
    select([name], [*project.parts(), *project.assemblies()])
    if out is None:
        typer.echo(target_csg(project, name, Path.cwd()))
    else:
        out.write_text(target_csg(project, name, out.resolve().parent))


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
            "all at once, held back by the memory pool. Ends with their summaries.",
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
    """FEM check of parts (needs the fem extra and `fem-setup`); exit code 1 unless all pass.
    Ends each part with its summary; the solver log goes to run.log in its results folder."""
    project: Project = ctx.obj
    from cadder.fem.quick import QUICK_DIR
    from cadder.fem.runner import RunOptions

    names = names or []
    batch = stale or changed_since is not None
    if batch and (names or out is not None or no_record):
        raise typer.BadParameter(
            "--stale and --changed-since choose the checks themselves: no names, --out or --no-record"
        )
    if not batch and not names:
        raise typer.BadParameter("name the checks to run, or use --stale or --changed-since REV")
    if batch:
        if not run_fem_batch(project, stale, changed_since):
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
    """Show the FEM state of every part; stale verdicts are flagged."""
    project: Project = ctx.obj
    typer.echo("\n".join(fem_status(project, not no_geometry)))


def fem_summaries(
    project: Project, names: list[str], stale: bool, folder: Path, check_geometry: bool
) -> list[dict[str, object]]:
    """The summaries of the named checks (all the checkable parts and bonded checks if none is
    named); with ``stale``, only those with no result or one that is out of date."""
    from cadder.fem.report import summaries

    parts = project.material_parts()
    bonded = project.bonded_checks()
    known = {*parts, *bonded}
    unknown = [n for n in names if n not in known]
    if unknown:
        raise typer.BadParameter(f"No material or FEM data: {', '.join(unknown)}. Defined: {', '.join(sorted(known))}")
    wanted = names or [n for n, p in parts.items() if p.unchecked_state() is None] + list(bonded)
    official = folder.resolve() == project.path("fem").resolve()
    return summaries(wanted, parts, bonded, folder, project.spec, check_geometry, official, stale)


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
    """One line per check from its recorded result: verdict, fresh or stale, governing criterion,
    what changed since the previous run, what to doubt. Runs nothing."""
    from cadder.fem.summary import line

    project: Project = ctx.obj
    if names and (stale or all_):
        raise typer.BadParameter("name the checks, or use --stale or --all, not both")
    rows = fem_summaries(project, names or [], stale, out or project.path("fem"), not no_geometry)
    typer.echo(json.dumps(rows, indent=2) if as_json else "\n".join(line(r) for r in rows))


def _fem_setup_command(
    force: Annotated[bool, typer.Option(help="Reinstall CalculiX even if it is installed.")] = False,
) -> None:
    """Install CalculiX (conda-forge's build) for the FEM checks and show the tools they use."""
    from cadder.fem.install import install_calculix
    from cadder.tools import fem_tool_lines

    install_calculix(force, log=typer.echo)
    typer.echo("\n".join(fem_tool_lines()))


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
    """Lay out an assembly's printed parts on print beds: one STL per plate and parts.txt."""
    from cadder.layout import pack, parse_bed, printed_parts, write_plates

    project: Project = ctx.obj
    assemblies = project.assemblies()
    if assembly not in assemblies:
        raise typer.BadParameter(f"no assembly {assembly!r}; there are: {', '.join(sorted(assemblies))}")
    try:
        size = parse_bed(bed) if bed else project.print_bed_mm
    except ValueError as error:
        raise typer.BadParameter(str(error)) from None
    layout = pack(printed_parts(assemblies[assembly].model()), size, gap, height or project.print_height_mm)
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
    """List an assembly's parts cut from stock and sheet: <assembly>.csv and .txt."""
    from cadder.cutlist import cut_list, cut_list_text, write_cut_list

    project: Project = ctx.obj
    assemblies = project.assemblies()
    if assembly not in assemblies:
        raise typer.BadParameter(f"no assembly {assembly!r}; there are: {', '.join(sorted(assemblies))}")
    rows = cut_list(assemblies[assembly].model())
    for path in write_cut_list(rows, out or project.path("cutlist"), assembly):
        typer.echo(f"wrote {shown(project, path)}")
    typer.echo(cut_list_text(rows), nl=False)


def _bom_command(
    ctx: typer.Context,
    assembly: Annotated[str | None, typer.Argument(help="The assembly to list; none: the project's root.")] = None,
    fmt: Annotated[
        list[BomFormat] | None, typer.Option("--format", help="Write a file (csv, txt; repeat for both), not print.")
    ] = None,
    out: OutDir = None,
) -> None:
    """List an assembly's parts and how many of each (bill of materials), sub-assemblies included.

    Printed; with --format written to <assembly>.csv or .txt instead.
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
    """Build the project's FreeCAD assemblies (needs FreeCAD 1.x for the build step)."""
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
    from dataclasses import replace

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
    """Write drilling templates of the project's boards (1:1 SVG and A0 PDF, A4 sheets, hole table)."""
    project: Project = ctx.obj
    project.check_design()
    write_drilling(project, names, out)


def _all_command(ctx: typer.Context, pythonscad: PythonscadBinary = None) -> None:
    """Run check, stl, drilling, the project's extra outputs and render."""
    project: Project = ctx.obj
    check(project)
    export_stls(project, log=typer.echo)
    write_drilling(project)
    for step in project.all_steps:
        step()
    render_pngs(project, binary=pythonscad, log=typer.echo)


#: The commands every project has, in the order the help lists them
_COMMANDS: tuple[tuple[str, Callable[..., None]], ...] = (
    ("check", _check_command),
    ("stl", _stl_command),
    ("render", _render_command),
    ("csg", _csg_command),
    ("part", _part_command),
    ("fem", _fem_command),
    ("fem-status", _fem_status_command),
    ("fem-summary", _fem_summary_command),
    ("fem-setup", _fem_setup_command),
    ("diff", _diff_command),
    ("plates", _plates_command),
    ("cutlist", _cutlist_command),
    ("bom", _bom_command),
    ("ipn", _ipn_command),
    ("studio", _studio_command),
    ("freecad", _freecad_command),
    ("drilling", _drilling_command),
    ("all", _all_command),
)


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

    from cadder.photo.cli import app as photo_app  # imports OpenCV only when a command runs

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
        from cadder.scaffold import run_init

        run_init(args[1:])
        return
    spec = None
    if args[:1] == ["--project"] and len(args) > 1:
        spec, args = args[1], args[2:]
    elif args and args[0].startswith("--project="):
        spec, args = args[0].split("=", 1)[1], args[1:]
    if args[:1] == ["fem-setup"]:  # installs a tool for every project: needs none
        app = typer.Typer(add_completion=False)
        app.command()(reports_errors(_fem_setup_command))
        app(args=args[1:], prog_name="cadder fem-setup")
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
