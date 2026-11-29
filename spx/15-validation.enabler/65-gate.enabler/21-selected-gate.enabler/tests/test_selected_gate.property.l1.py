"""Property evidence for selected gate determinism, level selection, and reuse."""

from __future__ import annotations

from outcomeeng.validation import L3_LEVEL
from outcomeeng.validation.infrastructure_index import PRODUCT_TREE_ROOT
from outcomeeng.validation.selected_gate import ROOT_README_PATH as README_PATH
from outcomeeng.validation.selected_gate import build_selected_gate_plan
from outcomeeng_testing.generators.gate import GeneratedTestFile
from outcomeeng_testing.generators.level_selection import (
    GENERATED_TEST_FILE,
    InputChange,
)
from outcomeeng_testing.harnesses.gate import (
    SELECTED_GATE_PROPERTY_REPLAY_PATH,
    SELECTED_GATE_PROPERTY_SEED,
    captured_property_failure_notes,
    l3_tests_property,
    selected_gate_property,
    selected_gate_reach_index,
)
from outcomeeng_testing.harnesses.l3_collection import (
    plan_pytest_arguments,
    plan_pytest_targets,
)
from outcomeeng_testing.harnesses.level_selection import (
    apply_change,
    input_invalidation_property,
    level_plan_property,
    memory_store,
    record_run,
    sample_repository,
    store_lookup,
)
from outcomeeng_testing.harnesses.property_evidence import (
    REPLAY_NOTE_PREFIX,
    SEED_NOTE_PREFIX,
)


@selected_gate_property
def _selection_is_order_and_duplication_insensitive(paths: list[str]) -> None:
    index = selected_gate_reach_index()

    forward = build_selected_gate_plan(tuple(paths), test_infrastructure=index)
    reverse = build_selected_gate_plan(
        tuple(reversed(paths * 2)), test_infrastructure=index
    )

    assert forward == reverse


def test_selection_is_deterministic_for_path_order_and_duplicates() -> None:
    _selection_is_order_and_duplication_insensitive()


@l3_tests_property
def _planned_pytest_targets_lie_outside_the_l3_tests(
    test_files: list[GeneratedTestFile],
) -> None:
    paths = tuple(f"{PRODUCT_TREE_ROOT}/{test_file.path}" for test_file in test_files)
    expected = {
        path
        for path, test_file in zip(paths, test_files, strict=True)
        if test_file.level != L3_LEVEL
    }

    plan = build_selected_gate_plan(paths)

    assert [set(arguments) for arguments in plan_pytest_arguments(plan)] == (
        [expected] if expected else []
    )


def test_planned_pytest_targets_lie_outside_the_l3_tests() -> None:
    _planned_pytest_targets_lie_outside_the_l3_tests()


def test_property_failure_reports_seed_and_replay_path() -> None:
    @selected_gate_property
    def always_fails(paths: list[str]) -> None:
        assert not paths

    notes = captured_property_failure_notes(always_fails)

    assert f"{SEED_NOTE_PREFIX}{SELECTED_GATE_PROPERTY_SEED}" in notes
    assert f"{REPLAY_NOTE_PREFIX}{SELECTED_GATE_PROPERTY_REPLAY_PATH}" in notes


# Assertion design record: level-plan
# - Assertion: for any test tree of l1, l2, and l3 files across generated
#   Nodes, with no result record, and any set of touched Nodes, the planned
#   pytest step targets every l1 file and exactly the l2 files of the touched
#   Nodes, and no l3 file.
# - Production subject: `build_selected_gate_plan` over the generated tree as
#   its test inventory, each touched Node touched by a changed spec path.
# - Case provenance: flat Nodes with distinct Indices and test files drawn
#   at every level; touched Nodes drawn from the same Nodes.
# - Oracle owner: the Assertion's sentence, read off the generated file
#   names' level segment and Node directory, never from the planner.
# - Rejected mutations: an l1 file left out, an untouched Node's l2 file
#   targeted, or an l3 file targeted.
@level_plan_property
def _the_plan_targets_every_l1_file_and_the_l2_files_of_touched_nodes(
    test_files: tuple[str, ...], touched_nodes: frozenset[str]
) -> None:
    changed = tuple(f"{node}/spec.md" for node in sorted(touched_nodes))
    expected = {
        path
        for path in test_files
        if ".l1." in path
        or (".l2." in path and path.split("/tests/")[0] in touched_nodes)
    }

    plan = build_selected_gate_plan(changed, test_files=test_files)

    assert set(plan_pytest_targets(plan)) == (expected if changed else set())


def test_the_plan_targets_every_l1_file_and_the_l2_files_of_touched_nodes() -> None:
    _the_plan_targets_every_l1_file_and_the_l2_files_of_touched_nodes()


# Assertion design record: input-invalidation
# - Assertion: for any recorded passing run and any change of one input the
#   record holds, the selected gate runs the file again.
# - Production subject: `build_record` over an in-memory repository, the
#   store's reuse decision, and the plan that decision feeds.
# - Case provenance: one change of every input kind the Assertion names: a
#   read file, `uv.lock`, `pyproject.toml`, the test file, an added
#   `conftest.py` on its path, the interpreter version, an added, deleted, or
#   renamed path, and a named environment variable.
# - Oracle owner: the Assertion's sentence; the unchanged repository's reuse
#   of the same record shows the change alone ends it.
# - Rejected mutations: a reuse decision that ignores the changed input kind.
@input_invalidation_property
def _a_changed_input_runs_the_file_again(change: InputChange) -> None:
    repository = sample_repository(GENERATED_TEST_FILE)
    store = memory_store()
    store.write(record_run(repository, GENERATED_TEST_FILE))
    before = build_selected_gate_plan(
        (README_PATH,),
        test_files=(GENERATED_TEST_FILE,),
        reuse=store_lookup(store, repository),
    )

    apply_change(repository, change)
    after = build_selected_gate_plan(
        (README_PATH,),
        test_files=(GENERATED_TEST_FILE,),
        reuse=store_lookup(store, repository),
    )

    assert GENERATED_TEST_FILE not in plan_pytest_targets(before)
    assert GENERATED_TEST_FILE in plan_pytest_targets(after)


def test_a_changed_input_runs_the_file_again() -> None:
    _a_changed_input_runs_the_file_again()
