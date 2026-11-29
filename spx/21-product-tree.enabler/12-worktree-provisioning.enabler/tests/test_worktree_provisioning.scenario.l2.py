"""Level 2 scenario: every worktree of a provisioned pool resolves the one ``.spx/``.

Real git in a temporary directory: ``init-worktrees`` provisions a pool with the
worktrees ``alpha`` and ``beta``, and git resolves the git-common-dir from the
main checkout and from each pool worktree.
"""

from __future__ import annotations

from outcomeeng_testing.harnesses.worktree_provisioning import (
    git_common_dir,
    load_init_worktrees_module,
    provisioning_env,
)

REPO_NAME = "repo"
POOL_WORKTREE_NAMES = ("alpha", "beta")


def test_spx_resolved_from_each_worktree() -> None:
    provision = load_init_worktrees_module().provision
    with provisioning_env(repo_name=REPO_NAME) as env:
        container = env.container()
        result = provision(
            container=container,
            origin_url=str(env.origin),
            pool_worktree_names=POOL_WORKTREE_NAMES,
        )

        assert [worktree.name for worktree in result.pool_worktrees] == list(
            POOL_WORKTREE_NAMES
        )
        bare_dir = (container / f"{REPO_NAME}.git").resolve()
        spx_dirs = {
            path.resolve()
            for path in container.rglob(".spx")
            if path.is_dir()
        }
        for worktree in (result.main_worktree, *result.pool_worktrees):
            common_dir = git_common_dir(worktree).resolve()
            assert common_dir == bare_dir
            assert spx_dirs == {common_dir.parent / ".spx"}
