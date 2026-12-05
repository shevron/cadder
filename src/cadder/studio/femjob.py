"""An official FEM check of a part started from the studio: ``cadder fem NAME --viz`` in a
subprocess of its own (a check takes from seconds to a minute; the build worker keeps serving
the page meanwhile). It writes the results and the verdict as the command does.
"""

import os
import subprocess
import sys
import threading
from pathlib import Path

#: How many lines of the command's output a job keeps
KEPT_LINES = 200


def fem_command(spec: str, name: str) -> list[str]:
    """The command that checks the part ``name`` of the project ``spec``, with pictures."""
    return [sys.executable, "-m", "cadder", "--project", spec, "fem", name, "--viz"]


class FemJob:
    """One check, running or finished: ``state`` is running or finished, ``code`` the command's
    exit code once finished (0: every criterion passes, 1: a part fails or the check could not be
    run; ``output`` says which)."""

    def __init__(self, spec: str, name: str, root: Path, source_dirs: tuple[str, ...]) -> None:
        self.part = name
        self.state = "running"
        self.step = "starting"
        self.code: int | None = None
        self.output: list[str] = []
        paths = [str(root / folder) for folder in source_dirs if (root / folder).is_dir()]
        if os.environ.get("PYTHONPATH"):
            paths.append(os.environ["PYTHONPATH"])
        self._process = subprocess.Popen(
            fem_command(spec, name),
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**os.environ, "PYTHONPATH": os.pathsep.join(paths), "PYTHONUNBUFFERED": "1"},  # progress as it comes
        )
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            text = line.rstrip()
            if not text:
                continue
            self.output = [*self.output[-(KEPT_LINES - 1) :], text]
            self.step = text.strip()
        self.code = self._process.wait()
        self.state = "finished"

    def status(self) -> dict[str, object]:
        """What the page polls."""
        return {"part": self.part, "state": self.state, "step": self.step, "code": self.code, "output": self.output}

    def stop(self) -> None:
        """Abandon it (the server stops)."""
        if self._process.poll() is None:
            self._process.terminate()
