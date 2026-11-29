"""Generators for the pool layout of the init-worktrees provisioning flow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hypothesis import strategies as st

MAX_POOL_SIZE: Final = 4
# A name the generator draws holds no dot, so it never reads as the bare
# repository `{repo}.git` or as `.spx`.
NAME_PATTERN: Final = r"[a-z][a-z0-9-]{0,7}"
CONTAINER_PARENT: Final = Path("/workspace")


@dataclass(frozen=True)
class PoolLayoutCase:
    """A container, its repository name, and the pool worktree names asked for."""

    container: Path
    repo_name: str
    pool_worktree_names: tuple[str, ...]


@st.composite
def pool_layout_cases(draw: st.DrawFn) -> PoolLayoutCase:
    """Draw a repository name and pool worktree names that do not collide with it.

    A pool worktree never takes the repository name, which the main checkout
    holds, so every drawn pool names distinct siblings in its container.
    """
    repo_name = draw(st.from_regex(NAME_PATTERN, fullmatch=True))
    names = draw(
        st.lists(
            st.from_regex(NAME_PATTERN, fullmatch=True).filter(
                lambda name: name != repo_name
            ),
            max_size=MAX_POOL_SIZE,
            unique=True,
        )
    )
    return PoolLayoutCase(
        container=CONTAINER_PARENT / repo_name,
        repo_name=repo_name,
        pool_worktree_names=tuple(names),
    )
