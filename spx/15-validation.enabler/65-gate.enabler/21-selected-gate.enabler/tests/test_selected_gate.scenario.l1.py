"""Scenario evidence for level selection and result reuse."""

from __future__ import annotations

import copy

from outcomeeng.validation._steps import (
    EXECUTION_LEVEL_L1,
    EXECUTION_LEVEL_L2,
    test_file_level as level_of,
)
from outcomeeng.validation.selected_gate import (
    ROOT_README_PATH,
    build_selected_gate_plan,
    render_plan,
)
from outcomeeng_testing.harnesses.l3_collection import plan_pytest_targets
from outcomeeng_testing.harnesses.level_selection import (
    OTHER_HEAD,
    RECORDED_AT,
    level_tree,
    memory_store,
    record_run,
    reuse_of,
    sample_repository,
    store_lookup,
)

NODE_A = "spx/21-a.enabler"
NODE_B = "spx/32-b.enabler"


def test_one_node_repair_runs_every_l1_file_and_that_nodes_l2_file() -> None:
    tree = level_tree((NODE_A, NODE_B))
    test_files = tuple(
        path
        for path in tree.paths
        if level_of(path) in (EXECUTION_LEVEL_L1, EXECUTION_LEVEL_L2)
    )
    repaired = tree.at(NODE_A, EXECUTION_LEVEL_L2)

    plan = build_selected_gate_plan(
        (repaired,), test_files=test_files, reuse=reuse_of(())
    )

    assert plan_pytest_targets(plan) == {
        tree.at(NODE_A, EXECUTION_LEVEL_L1),
        tree.at(NODE_B, EXECUTION_LEVEL_L1),
        repaired,
    }
    assert tree.at(NODE_B, EXECUTION_LEVEL_L2) not in plan_pytest_targets(plan)


def test_an_unchanged_rerun_reuses_the_passing_record_and_names_it() -> None:
    test_file = level_tree((NODE_A,)).at(NODE_A, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    store = memory_store()
    store.write(record_run(repository, test_file, head=OTHER_HEAD))

    plan = build_selected_gate_plan(
        (ROOT_README_PATH,),
        test_files=(test_file,),
        reuse=store_lookup(store, repository),
    )

    assert test_file not in plan_pytest_targets(plan)
    assert [(item.test_file, item.head, item.recorded_at) for item in plan.reused] == [
        (test_file, OTHER_HEAD, RECORDED_AT)
    ]
    assert any(
        test_file in line and OTHER_HEAD in line and RECORDED_AT in line
        for line in render_plan(plan).splitlines()
    )


def test_a_record_one_worktree_wrote_serves_another_worktree_of_the_pool() -> None:
    test_file = level_tree((NODE_A,)).at(NODE_A, EXECUTION_LEVEL_L1)
    writing_worktree = sample_repository(test_file)
    reading_worktree = copy.deepcopy(writing_worktree)
    pool_store = memory_store()
    pool_store.write(record_run(writing_worktree, test_file))

    plan = build_selected_gate_plan(
        (ROOT_README_PATH,),
        test_files=(test_file,),
        reuse=store_lookup(pool_store, reading_worktree),
    )

    assert [item.test_file for item in plan.reused] == [test_file]
    assert test_file not in plan_pytest_targets(plan)
