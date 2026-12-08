"""Standalone command runner, git, and bounded GitHub GraphQL primitives."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

DEFAULT_MAX_PAGES = 20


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
    """Execute one external command with an argument list and never shell=True."""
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


def invoke_command(
    args: Sequence[str],
    *,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
    stdin_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an external command through the supplied runner."""
    return runner(args, cwd=cwd, stdin_path=stdin_path, check=False)


def git_run(
    args: Sequence[str],
    *,
    repo: Path,
    runner: CommandRunner = default_runner,
) -> str:
    """Run a git subcommand against a repository and return standard output."""
    proc = invoke_command(["git", *args], runner=runner, cwd=repo)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeCommandError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


@dataclass(frozen=True)
class GraphQLPage:
    """One extracted page from a paginated GraphQL response."""

    items: tuple[dict[str, Any], ...]
    has_next_page: bool
    end_cursor: str | None


@dataclass(frozen=True)
class GraphQLPageResult:
    """Aggregated result of a page-bounded GraphQL read."""

    items: tuple[dict[str, Any], ...]
    pages_read: int
    partial: bool
    end_cursor: str | None


PageExtractor = Callable[[Mapping[str, Any]], GraphQLPage]


def _graphql_request(
    payload: Mapping[str, Any],
    *,
    scratch_dir: Path,
    page_number: int,
    runner: CommandRunner,
    cwd: Path | None,
) -> dict[str, Any]:
    payload_file = write_payload_file(
        scratch_dir,
        f"graphql-page-{page_number}.json",
        payload,
    )
    proc = invoke_command(
        ["gh", "api", "graphql", "--input", str(payload_file)],
        runner=runner,
        cwd=cwd,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeCommandError(f"gh api graphql failed: {detail}")
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeCommandError(
            f"gh api graphql returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise RuntimeCommandError("gh api graphql returned a non-object JSON payload")
    if parsed.get("errors"):
        raise RuntimeCommandError(f"gh api graphql reported errors: {parsed['errors']}")
    return parsed


def graphql_paginate(
    document: str,
    *,
    extract_page: PageExtractor,
    variables: Mapping[str, Any] | None = None,
    cursor_variable: str = "cursor",
    max_pages: int = DEFAULT_MAX_PAGES,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
) -> GraphQLPageResult:
    """Read a paginated GitHub GraphQL listing up to max_pages and mark partial reads."""
    if max_pages < 1:
        raise ValueError("max_pages must be at least 1")

    collected: list[dict[str, Any]] = []
    pages_read = 0
    cursor: str | None = None
    has_next_page = False

    def _run_in(work_dir: Path) -> GraphQLPageResult:
        nonlocal pages_read, cursor, has_next_page
        while pages_read < max_pages:
            page_vars: dict[str, Any] = dict(variables or {})
            if cursor is not None:
                page_vars[cursor_variable] = cursor
            pages_read += 1
            response = _graphql_request(
                {"query": document, "variables": page_vars},
                scratch_dir=work_dir,
                page_number=pages_read,
                runner=runner,
                cwd=cwd,
            )
            page = extract_page(response)
            collected.extend(page.items)
            has_next_page = page.has_next_page
            cursor = page.end_cursor
            if not has_next_page:
                return GraphQLPageResult(
                    items=tuple(collected),
                    pages_read=pages_read,
                    partial=False,
                    end_cursor=cursor,
                )
            if cursor is None:
                return GraphQLPageResult(
                    items=tuple(collected),
                    pages_read=pages_read,
                    partial=True,
                    end_cursor=None,
                )
        return GraphQLPageResult(
            items=tuple(collected),
            pages_read=pages_read,
            partial=has_next_page,
            end_cursor=cursor,
        )

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="gh-graphql-") as tmp:
        return _run_in(Path(tmp))
