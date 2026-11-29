"""The result store's directory and the Git facts every record holds.

The store is one directory under the path ``git rev-parse --git-common-dir``
prints, outside ``.spx/``, so every worktree of a pool shares it. The path
set is the listing of ``git ls-files --cached --others --exclude-standard``.
Each fact comes through an injected Git runner.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from outcomeeng.validation._git import GitRunner
from outcomeeng.validation.result_reuse import STORE_DIRECTORY_NAME

GIT_COMMON_DIR_ARGV: Final = (
    "git",
    "rev-parse",
    "--path-format=absolute",
    "--git-common-dir",
)
GIT_HEAD_ARGV: Final = ("git", "rev-parse", "HEAD")
GIT_PATH_SET_ARGV: Final = (
    "git",
    "ls-files",
    "-z",
    "--cached",
    "--others",
    "--exclude-standard",
)


@dataclass(frozen=True)
class RepositoryFacts:
    """The Git facts a record holds or a reuse decision compares."""

    store_directory: Path
    head: str
    path_set_listing: str


def repository_facts(repo: Path, *, runner: GitRunner) -> RepositoryFacts | None:
    """Return the store directory, head, and path set, or None outside Git."""

    common = runner(GIT_COMMON_DIR_ARGV, repo)
    head = runner(GIT_HEAD_ARGV, repo)
    listing = runner(GIT_PATH_SET_ARGV, repo)
    if common.returncode != 0 or head.returncode != 0 or listing.returncode != 0:
        return None
    return RepositoryFacts(
        store_directory=Path(common.stdout.strip()) / STORE_DIRECTORY_NAME,
        head=head.stdout.strip(),
        path_set_listing=listing.stdout,
    )


@dataclass(frozen=True)
class DirectoryStoreFiles:
    """The store's file operations over one directory, created on first write."""

    root: Path

    def names(self) -> Iterator[str]:
        if not self.root.is_dir():
            return
        for entry in os.scandir(self.root):
            if entry.is_file():
                yield entry.name

    def read_text(self, name: str) -> str | None:
        try:
            return (self.root / name).read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            return None

    def write_text(self, name: str, text: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_text(text, encoding="utf-8")

    def replace(self, source: str, target: str) -> None:
        os.replace(self.root / source, self.root / target)
