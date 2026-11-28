"""Mapping evidence for selected local gate planning."""

from __future__ import annotations

import pytest

from outcomeeng.validation import (
    CHECK_RECIPES,
    EVAL_LINKS_ARGV,
    PYTEST_ARGV,
    VALIDATION_STEPS,
)
from outcomeeng.validation.infrastructure_index import PRODUCT_TREE_ROOT
from outcomeeng.validation.selected_gate import (
    PATH_CATEGORY_PATTERNS,
    PathCategory,
    SelectedGatePlan,
    build_full_gate_plan,
    build_selected_gate_plan,
)
from outcomeeng_testing.generators.gate import path_from_pattern


def _argvs(plan: SelectedGatePlan) -> tuple[tuple[str, ...], ...]:
    return tuple(item.step.argv for item in plan.selected_steps)


def _validation_steps(
    plan: SelectedGatePlan,
) -> tuple[tuple[tuple[str, ...], str], ...]:
    return tuple(
        (item.step.argv, item.reason)
        for item in plan.selected_steps
        if item.step.argv[: len(PYTEST_ARGV)] != PYTEST_ARGV
    )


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
