"""Level 1 property test for the shared-``.spx/`` pool invariant.

Across generated repository names and pool worktree names, the layout
``init-worktrees`` places puts every worktree of the pool — the main checkout
and each pool worktree — beside the bare repository ``{repo}.git`` it is added
from, which is its git-common-dir, and puts the one ``.spx/`` beside that
repository. In process: no git, no file. The scenario
``spx-resolved-from-each-worktree`` reads the git-common-dir from real worktrees.
"""

from __future__ import annotations

from typing import Any

from outcomeeng_testing.generators.worktree_provisioning import PoolLayoutCase
from outcomeeng_testing.harnesses.worktree_provisioning import for_all_pool_layouts


def test_every_worktree_resolves_the_one_spx_beside_the_common_dir() -> None:
    def resolves_one_spx(case: PoolLayoutCase, layout: Any) -> None:
        common_dir = case.container / f"{case.repo_name}.git"
        worktrees = (layout.main_worktree, *layout.pool_worktrees)

        assert layout.bare_dir == common_dir
        assert layout.spx_dir == common_dir.parent / ".spx"
        assert layout.main_worktree == case.container / case.repo_name
        assert layout.pool_worktrees == tuple(
            case.container / name for name in case.pool_worktree_names
        )
        assert len(set(worktrees)) == len(worktrees)
        for worktree in worktrees:
            assert worktree.parent == common_dir.parent
            assert worktree not in (layout.bare_dir, layout.spx_dir)

    for_all_pool_layouts(resolves_one_spx)
