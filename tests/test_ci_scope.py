"""The checks CI runs for a change (``.github/ci_scope.py``)."""

import subprocess
from pathlib import Path

import ci_scope
import pytest


@pytest.mark.parametrize(
    ("paths", "needed"),
    [
        (["docs/rfc/README.md", "docs/reference/api/cad.rst", "README.md", "claude/agents/fem-analyst.md"], set()),
        (["studio-app/src/main.ts", "studio-app/package-lock.json", "studio-app/design/components.md"], {"studio"}),
        (["src/cadder/cli.py"], {"python"}),
        (["src/cadder/templates/project/README.md.tmpl"], {"python"}),
        (["freecad-addon/CPSK/README.md"], {"python"}),
        (["docs/conf.py"], {"python"}),
        (["docs/cpsk/examples/plate-with-hole.cpsk"], {"python"}),
        (["docs/guide/studio.md", "src/cadder/cli.py", "studio-app/src/main.ts"], {"python", "studio"}),
        (["docs/guide/studio.md", "uv.lock"], {"python", "studio"}),
        ([".github/workflows/ci.yml"], {"python", "studio"}),
        (["a-new-folder/notes.md"], {"python", "studio"}),
    ],
)
def test_checks_follow_the_files(paths: list[str], needed: set[str]) -> None:
    assert ci_scope.checks(paths) == needed


def test_moved_file_counts_under_its_old_name_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def git(*args: str) -> None:
        identity = ["-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "notes.md").write_text("The same text, so git sees a rename\n")
    git("add", ".")
    git("commit", "-m", "before")
    git("mv", "src/notes.md", "docs/notes.md")
    git("commit", "-m", "after")
    monkeypatch.chdir(tmp_path)

    ci_scope.main("HEAD^", "HEAD")
    assert capsys.readouterr().out == "python=true\nstudio=false\n"


def test_unknown_base_needs_every_check(capsys: pytest.CaptureFixture[str]) -> None:
    ci_scope.main("0" * 40, "HEAD")  # what GitHub gives as the base of a new branch
    assert capsys.readouterr().out == "python=true\nstudio=true\n"
