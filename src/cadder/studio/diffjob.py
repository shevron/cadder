"""The Changes tab's design diff, run in a subprocess of its own (it builds two revisions, which
takes a while; the build worker keeps serving the page meanwhile).

The subprocess loads the project, runs :func:`cadder.diff.run.run_diff`, writes the report data
(:meth:`DiffResult.report_data`, with meshes) to a JSON file and tells the server each step.
"""

import json
import multiprocessing
import threading
import traceback
from multiprocessing.connection import Connection
from pathlib import Path

from cadder.diff.run import DiffError, run_diff
from cadder.project import load_project


def _run(spec: str, rev_a: str, rev_b: str, out_dir: str, result_file: str, conn: Connection) -> None:
    """The subprocess: send ``("step", text)`` as it goes, then ``("done", None)`` or
    ``("error", text)``: the message of a :class:`~cadder.diff.run.DiffError` (a revision that
    cannot be built: it says why), the traceback of anything else."""
    try:
        project = load_project(spec)
        result = run_diff(project, rev_a, rev_b, Path(out_dir), step=lambda text: conn.send(("step", text)))
        conn.send(("step", "measuring the added and removed material"))
        Path(result_file).write_text(json.dumps(result.report_data(), separators=(",", ":")))
        conn.send(("done", None))
    except DiffError as error:
        conn.send(("error", str(error)))
    except BaseException:
        conn.send(("error", traceback.format_exc()))
    finally:
        conn.close()


class DiffJob:
    """One diff, running or finished: ``state`` is running, done or error."""

    def __init__(self, spec: str, rev_a: str, rev_b: str, out_dir: Path) -> None:
        self.a, self.b = rev_a, rev_b
        self.state = "running"
        self.step = "starting"
        self.error: str | None = None
        out_dir.mkdir(parents=True, exist_ok=True)
        self.result_file = out_dir / "studio.json"
        self.result_file.unlink(missing_ok=True)
        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        self._process = context.Process(
            target=_run, args=(spec, rev_a, rev_b, str(out_dir), str(self.result_file), send), daemon=True
        )
        self._process.start()
        send.close()
        threading.Thread(target=self._listen, args=(receive,), daemon=True).start()

    def _listen(self, conn: Connection) -> None:
        try:
            while True:
                kind, value = conn.recv()
                if kind == "step":
                    self.step = value
                elif kind == "done":
                    self.state = "done"
                    return
                else:
                    self.state, self.error = "error", value
                    return
        except EOFError:
            if self.state == "running":
                self.state, self.error = "error", "the diff process stopped"
        finally:
            conn.close()
            self._process.join(timeout=1)

    def status(self) -> dict[str, object]:
        """What the page polls."""
        return {"a": self.a, "b": self.b, "state": self.state, "step": self.step, "error": self.error}

    def stop(self) -> None:
        """Abandon it (a new diff replaces it, or the server stops)."""
        if self._process.is_alive():
            self._process.terminate()
