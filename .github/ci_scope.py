"""Which checks of ``workflows/ci.yml`` a change needs, from the files it touches (CONTRIBUTING.md, "CI").

    python3 .github/ci_scope.py BASE HEAD    # writes ``python=true`` and ``studio=false``, say

The documentation's checks run on every change, so they have no line here. A file that no rule knows
needs every check, and so does a change whose base is unknown. Standard library only: it runs before
anything is installed.
"""

import re
import subprocess
import sys
from collections.abc import Iterable

PYTHON = "python"  #: `make check` and `make test`
STUDIO = "studio"  #: the build of studio's page
EVERYTHING = frozenset({PYTHON, STUDIO})

#: The checks of the files whose path matches, beside the documentation's; the first match counts
RULES: list[tuple[re.Pattern[str], frozenset[str]]] = [
    (re.compile(r"docs/.+\.(md|rst)|[^/]+\.md|(claude|\.claude-plugin)/.+"), frozenset()),
    (re.compile(r"studio-app/.+"), frozenset({STUDIO})),
    # what is left of docs/ is code (conf.py) or read by the tests (the CPSK example)
    (re.compile(r"(src|tests|freecad-addon|docs)/.+"), frozenset({PYTHON})),
]


def checks(paths: Iterable[str]) -> frozenset[str]:
    """The checks that a change of these files needs."""
    needed: set[str] = set()
    for path in paths:
        needed |= next((rule for pattern, rule in RULES if pattern.fullmatch(path)), EVERYTHING)
    return frozenset(needed)


def changed_files(base: str, head: str) -> list[str] | None:
    """The files that differ, a renamed one under both names; None if git can't compare the two."""
    command = ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return None
    return [path for path in result.stdout.split("\0") if path]


def main(base: str, head: str) -> None:
    paths = changed_files(base, head)
    needed = EVERYTHING if paths is None else checks(paths)
    for check in sorted(EVERYTHING):
        print(f"{check}={str(check in needed).lower()}")


if __name__ == "__main__":
    main(*sys.argv[1:])
