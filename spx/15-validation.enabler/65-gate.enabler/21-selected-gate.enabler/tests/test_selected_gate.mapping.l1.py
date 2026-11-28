"""Mapping evidence for selected local gate planning."""

from __future__ import annotations

import pytest

from outcomeeng.validation import (
    CHECK_RECIPES,
    EVAL_LINKS_ARGV,
    PREFLIGHT_STEPS,
    PYTEST_ARGV,
    VALIDATION_STEPS,
)
from outcomeeng.validation.infrastructure_index import PRODUCT_TREE_ROOT
from outcomeeng.validation.selected_gate import (
    CHECK_PYTEST_ARGV,
    PATH_CATEGORY_PATTERNS,
    PYTHON_REASON,
    InfrastructureIndexRequired,
    PathCategory,
    SelectedGatePlan,
    build_full_gate_plan,
    build_selected_gate_plan,
    is_indexed_module,
)
from outcomeeng_testing.generators.gate import (
    SELECTED_GATE_PYTHON_SOURCE_PATH,
    SELECTED_GATE_PYTHON_TEST_PATH,
    category_patterns,
    declared_lane_steps,
    path_from_pattern,
)
from outcomeeng_testing.harnesses.gate import (
    SELECTED_GATE_RENAMED_TARGET_ARG,
    SELECTED_GATE_WHITESPACE_PATH,
    category_pattern_path_matches,
    collected_paths_observation,
    resolved_base_observation,
    run_check_observation,
    selected_gate_branch_discovery_argv,
    selected_gate_changed_path_domain,
    selected_gate_reach_index,
)
from outcomeeng_testing.harnesses.l3_collection import (
    default_suite_fixture_paths,
    plan_collected_files,
)
from outcomeeng_testing.harnesses.real_agent_selection import (
    run_full_check_observation,
)


def _argvs(plan: SelectedGatePlan) -> tuple[tuple[str, ...], ...]:
    return tuple(item.step.argv for item in plan.selected_steps)


def _pathspec_categories(path: str) -> frozenset[PathCategory]:
    # Git's pathspec matcher, not the selector's own classification, decides
    # which category patterns select the path.
    matched = category_pattern_path_matches()[path]
    return frozenset(
        category
        for category, patterns in PATH_CATEGORY_PATTERNS.items()
        if matched.intersection(patterns)
    )


def _lane_steps(
    categories: frozenset[PathCategory],
) -> frozenset[tuple[tuple[str, ...], str]]:
    # Each spec-declared lane of a category the path lies in contributes every
    # step it names, carrying that lane's reason.
    declared = declared_lane_steps()
    return frozenset(
        step for category in categories & declared.keys() for step in declared[category]
    )


def _validation_steps(
    plan: SelectedGatePlan,
) -> tuple[tuple[tuple[str, ...], str], ...]:
    return tuple(
        (item.step.argv, item.reason)
        for item in plan.selected_steps
        if item.step.argv[: len(PYTEST_ARGV)] != PYTEST_ARGV
    )


def _source_order(argvs: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
    return tuple(step.argv for step in VALIDATION_STEPS if step.argv in argvs)


def _lane_decided(path: str) -> bool:
    # Full-gate paths select the complete recipe set; every other path selects
    # by its lanes.
    return PathCategory.FULL_GATE not in _pathspec_categories(path)


@pytest.mark.parametrize("pattern", category_patterns())
def test_every_category_path_selects_the_lanes_of_every_category_it_lies_in(
    pattern: str,
) -> None:
    path = path_from_pattern(pattern)
    categories = _pathspec_categories(path)

    if PathCategory.FULL_GATE in categories:
        assert build_selected_gate_plan((path,)).full_gate is True
        return
    if is_indexed_module(path):
        with pytest.raises(InfrastructureIndexRequired):
            build_selected_gate_plan((path,))
    plan = build_selected_gate_plan(
        (path,), test_infrastructure=selected_gate_reach_index()
    )
    steps = _validation_steps(plan)
    argvs = tuple(argv for argv, _ in steps)

    assert plan.full_gate is False
    assert len(set(steps)) == len(steps)
    assert frozenset(steps) == _lane_steps(categories)
    assert argvs == _source_order(argvs)


def test_paths_of_every_lane_merge_their_lanes_in_validation_step_order() -> None:
    paths = tuple(
        path
        for path in map(path_from_pattern, category_patterns())
        if _lane_decided(path)
    )

    plan = build_selected_gate_plan(
        paths, test_infrastructure=selected_gate_reach_index()
    )
    steps = _validation_steps(plan)
    argvs = tuple(argv for argv, _ in steps)

    assert plan.full_gate is False
    assert len(set(steps)) == len(steps)
    assert frozenset(steps) == frozenset().union(
        *(_lane_steps(_pathspec_categories(path)) for path in paths)
    )
    assert argvs == _source_order(argvs)


@pytest.mark.parametrize("pattern", PATH_CATEGORY_PATTERNS[PathCategory.EVIDENCE_LINK])
def test_every_evidence_link_path_category_selects_link_validation(
    pattern: str,
) -> None:
    path = path_from_pattern(pattern)
    inside = build_selected_gate_plan((path,))
    outside = build_selected_gate_plan((path.removeprefix(f"{PRODUCT_TREE_ROOT}/"),))

    assert EVAL_LINKS_ARGV in _argvs(inside)
    assert EVAL_LINKS_ARGV not in _argvs(outside)


@pytest.mark.parametrize("path", PATH_CATEGORY_PATTERNS[PathCategory.FULL_GATE])
def test_full_gate_paths_select_every_validation_step(path: str) -> None:
    plan = build_selected_gate_plan((path_from_pattern(path),))

    assert plan.full_gate is True
    assert _validation_steps(plan) == tuple(
        (step.argv, plan.selected_steps[0].reason) for step in VALIDATION_STEPS
    )


def test_changed_paths_collect_from_all_four_git_surfaces() -> None:
    branch_path, staged_path, unstaged_path, untracked_path = (
        selected_gate_changed_path_domain()
    )

    observation = collected_paths_observation(
        branch_path=branch_path,
        staged_path=staged_path,
        unstaged_path=unstaged_path,
        untracked_path=untracked_path,
    )

    assert observation.collected == tuple(sorted(observation.inputs))
    assert observation.runner_repos == (observation.repo,) * observation.command_count


def test_whitespace_paths_survive_collection() -> None:
    observation = collected_paths_observation(
        branch_path=SELECTED_GATE_WHITESPACE_PATH,
        staged_path=SELECTED_GATE_WHITESPACE_PATH,
        unstaged_path=SELECTED_GATE_WHITESPACE_PATH,
        untracked_path=SELECTED_GATE_WHITESPACE_PATH,
    )

    assert observation.collected == (SELECTED_GATE_WHITESPACE_PATH,)


def test_an_injected_base_ref_resolver_drives_branch_discovery() -> None:
    observation = resolved_base_observation()

    assert observation.collected == (observation.branch_path,)
    assert observation.resolver_repos == (observation.repo,)
    assert observation.first_runner_call == selected_gate_branch_discovery_argv(
        base_ref=observation.base_ref
    )


def test_a_rename_collects_both_sides() -> None:
    observation = collected_paths_observation(
        branch_old_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_path=SELECTED_GATE_RENAMED_TARGET_ARG,
        branch_status="R100",
    )

    assert observation.collected == tuple(
        sorted((SELECTED_GATE_PYTHON_TEST_PATH, SELECTED_GATE_RENAMED_TARGET_ARG))
    )


def test_a_renamed_test_source_never_reaches_pytest() -> None:
    run = run_check_observation(
        branch_old_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_path=SELECTED_GATE_RENAMED_TARGET_ARG,
        branch_status="R100",
    )

    assert run.exit_code == 0
    assert all(PYTEST_ARGV != call[: len(PYTEST_ARGV)] for call in run.spawn_calls)
    assert PYTHON_REASON in run.output


def test_a_deleted_then_modified_test_still_runs_when_present() -> None:
    run = run_check_observation(
        branch_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_status="D",
        staged_path=SELECTED_GATE_PYTHON_TEST_PATH,
        staged_status="M",
        create_repo_file=SELECTED_GATE_PYTHON_TEST_PATH,
    )

    assert run.exit_code == 0
    assert run.spawn_calls[-1] == (*CHECK_PYTEST_ARGV, SELECTED_GATE_PYTHON_TEST_PATH)


def test_a_copy_collects_both_sides() -> None:
    observation = collected_paths_observation(
        branch_old_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_path=SELECTED_GATE_RENAMED_TARGET_ARG,
        branch_status="C100",
    )

    assert observation.collected == tuple(
        sorted((SELECTED_GATE_PYTHON_TEST_PATH, SELECTED_GATE_RENAMED_TARGET_ARG))
    )


def test_a_copied_test_selects_pytest_for_the_surviving_source() -> None:
    run = run_check_observation(
        branch_old_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_path=SELECTED_GATE_RENAMED_TARGET_ARG,
        branch_status="C100",
    )

    assert run.exit_code == 0
    assert (*CHECK_PYTEST_ARGV, SELECTED_GATE_PYTHON_TEST_PATH) in run.spawn_calls


def test_the_full_gate_wrapper_collects_every_default_test_and_no_l3_test() -> None:
    plan = build_full_gate_plan(())

    assert plan.full_gate is True
    assert plan_collected_files(plan) == (default_suite_fixture_paths(),)


@pytest.mark.parametrize("category", tuple(PathCategory), ids=str)
def test_the_full_gate_wrapper_runs_the_complete_recipe_set_for_every_category(
    category: PathCategory,
) -> None:
    for pattern in PATH_CATEGORY_PATTERNS[category]:
        plan = build_full_gate_plan((path_from_pattern(pattern),))

        assert plan.full_gate is True
        assert tuple(step.argv for step in plan.steps) == tuple(
            step.argv for recipe in CHECK_RECIPES for step in recipe.steps
        )


def test_an_empty_changeset_runs_the_complete_recipe_set_in_the_full_gate() -> None:
    plan = build_full_gate_plan(())

    assert plan.full_gate is True
    assert tuple(step.argv for step in plan.steps) == tuple(
        step.argv for recipe in CHECK_RECIPES for step in recipe.steps
    )


def test_explicit_full_execution_spawns_the_planned_recipe_set() -> None:
    run = run_full_check_observation(branch_path=SELECTED_GATE_PYTHON_SOURCE_PATH)

    assert run.exit_code == 0
    assert run.spawn_calls == tuple(
        step.argv
        for recipe in CHECK_RECIPES
        for step in (*PREFLIGHT_STEPS, *recipe.steps)
    )
