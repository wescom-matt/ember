"""The `ember` command as it is started on the P1: from the home folder, which holds a folder named ember."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ember import __version__

ROOT = Path(__file__).resolve().parent.parent


def _home(tmp_path: Path) -> Path:
    """A home folder with Ember in ~/ember, laid out as on the P1."""
    place = tmp_path / "ember"
    (place / ".venv" / "bin").mkdir(parents=True)
    (place / "ember").symlink_to(ROOT / "ember")
    python = place / ".venv" / "bin" / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    return tmp_path


def _run(home: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    return subprocess.run(["/bin/bash", str(ROOT / "bin" / "ember"), *args], cwd=cwd, env=env,  # noqa: S603
                          capture_output=True, text=True, timeout=60, check=False)


def test_it_starts_from_the_home_folder(tmp_path: Path) -> None:
    home = _home(tmp_path)
    done = _run(home, home, "version")
    assert done.returncode == 0, done.stderr
    assert __version__ in done.stdout


def test_a_folder_it_is_started_from_cannot_stand_in_for_its_code(tmp_path: Path) -> None:
    home = _home(tmp_path)
    other = tmp_path / "stick"
    (other / "ember").mkdir(parents=True)
    (other / "ember" / "__init__.py").write_text("raise SystemExit('the wrong code')\n")
    done = _run(home, other, "library", "--help")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "add-folder" in done.stdout
