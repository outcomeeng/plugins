"""Standalone command runner, payload file helper, and git execution primitive."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol


class RuntimeCommandError(RuntimeError):
    """Raised when an external command exits non-zero or returns unusable output."""


class CommandRunner(Protocol):
    """Protocol for executing external commands without shell interpolation."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin_path: Path | None = None,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]: ...


def default_runner(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin_path: Path | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Execute one external command with an argument list and never a shell."""
    if stdin_path is not None:
        with stdin_path.open("r", encoding="utf-8") as handle:
            return subprocess.run(
                list(args),
                cwd=cwd,
                stdin=handle,
                check=check,
                capture_output=True,
                text=True,
            )
    return subprocess.run(
        list(args),
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
    )


def write_payload_file(
    scratch_dir: Path,
    filename: str,
    payload: str | Mapping[str, Any],
) -> Path:
    """Write text or JSON payload to a file inside a scratch directory."""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    target = scratch_dir / filename
    if isinstance(payload, str):
        target.write_text(payload, encoding="utf-8")
    else:
        target.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
    return target


def exec_command(
    args: Sequence[str],
    *,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
    stdin_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Invoke an external command through the supplied runner."""
    return runner(args, cwd=cwd, stdin_path=stdin_path, check=False)


def git_run(
    args: Sequence[str],
    *,
    repo: Path,
    runner: CommandRunner = default_runner,
) -> str:
    """Execute a git subcommand against a repository and return standard output."""
    proc = exec_command(["git", *args], runner=runner, cwd=repo)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeCommandError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout
