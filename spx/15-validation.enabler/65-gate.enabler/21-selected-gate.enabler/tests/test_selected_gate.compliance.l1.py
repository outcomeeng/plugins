"""Compliance evidence for selected gate execution."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import PurePosixPath

import pytest

from outcomeeng.validation import (
    CHECK_RECIPES,
    L3_SKIP_ARGV,
    PREFLIGHT_STEPS,
    PYTEST_ARGV,
    RECIPE_CHECK,
    RECIPE_HEADER_PREFIX,
    RECIPE_TEST,
    RECIPE_VALIDATION,
    SUMMARY_PATH_LABEL,
    VALIDATION_STEPS,
    Recipe,
    recipe_header,
)
from outcomeeng.validation._git import GitCommandResult
from outcomeeng.validation._steps import EXECUTION_LEVEL_L1, EXECUTION_LEVEL_L2
from outcomeeng.validation.infrastructure_index import (
    InfrastructureIndex,
    InfrastructureReach,
    index_first_party,
)
from outcomeeng.validation.result_reuse import (
    STORE_DIRECTORY_NAME,
    InputTracker,
    TraceFrame,
    content_hash,
    imported_module_names,
    path_set_hash,
    record_key_prefix,
    recorded_environment,
)
from outcomeeng.validation.result_store import (
    GIT_COMMON_DIR_ARGV,
    GIT_HEAD_ARGV,
    GIT_PATH_SET_ARGV,
    repository_facts,
)
from outcomeeng.validation.selected_gate import (
    CHANGESET_BASE_LABEL,
    CHECK_PYTEST_ARGV,
    FIRST_PARENT_BASE_REF,
    FULL_GATE_REASON,
    GIT_DISCOVERY_ERROR_PREFIX,
    GIT_DISCOVERY_FAILURE_EXIT_CODE,
    GIT_DISCOVERY_STDERR_LABEL,
    GIT_DISCOVERY_STDOUT_LABEL,
    L1_TESTS_REASON,
    L3_SKIPPED_REASON,
    PATH_CATEGORY_PATTERNS,
    RESULT_PLUGIN_MODULE,
    ROOT_README_PATH,
    INTERPRETER_VERSION_ARGV,
    GitDiscoveryError,
    InfrastructureIndexRequired,
    PathCategory,
    ReuseLookup,
    SelectedGatePlan,
    build_full_gate_plan,
    build_selected_gate_plan,
    governed_by_decision_record,
    node_directory,
    parse_pytest_interpreter,
    render_plan,
)
from outcomeeng_testing.generators.gate import (
    SELECTED_GATE_FULL_GATE_PATH,
    SELECTED_GATE_PYTHON_SOURCE_PATH,
    SELECTED_GATE_PYTHON_TEST_PATH,
    l3_fixture_files,
    path_from_pattern,
)
from outcomeeng_testing.harnesses.gate import (
    GIT_DISCOVERY_FAILURE_STDERR,
    GIT_DISCOVERY_FAILURE_STDOUT,
    HIGH_VOLUME_CHILD_OUTPUT,
    RunObservation,
    collect_selected_gate_paths,
    failing_discovery_runner,
    missing_origin_observation,
    run_check_observation,
    selected_gate_branch_discovery_argv,
    unrelated_validation_source_path,
)
from outcomeeng_testing.harnesses.gate import (
    RecordingGitRunner,
    selected_gate_reach_index,
)
from outcomeeng_testing.harnesses.infrastructure_index import (
    l3_reach_layout,
    reach_layout,
    synthetic_repository,
)
from outcomeeng_testing.harnesses.level_selection import (
    HEAD,
    INTERPRETER_PREFIX,
    INTERPRETER_VERSION,
    LATER_RECORDED_AT,
    NODE_ALPHA,
    NODE_ALPHA_CHILD,
    NODE_BETA,
    OTHER_HEAD,
    RECORDED_AT,
    SAMPLE_READS,
    MemoryStoreFiles,
    absolute,
    import_index,
    level_tree,
    memory_store,
    module_path,
    record_run,
    reuse_of,
    sample_frame,
    sample_repository,
    store_lookup,
)
from outcomeeng_testing.harnesses.l3_collection import (
    default_suite_fixture_paths,
    fixture_collected_files,
    fixture_collection,
    l3_fixture_paths,
    plan_collected_files,
    plan_pytest_arguments,
    plan_pytest_targets,
    pytest_argvs,
)
from outcomeeng_testing.harnesses.real_agent_selection import (
    direct_test_observation,
    first_parent_full_check_observation,
    run_full_check_observation,
)


def _full_surface_steps(
    recipes: tuple[Recipe, ...] | None = None,
) -> tuple[tuple[str, ...], ...]:
    # A full-surface `check` runs every validation step and one pytest step
    # over the whole suite that loads the result-record plugin; `check-full`
    # runs its recipes as declared.
    if recipes is None:
        return (*(step.argv for step in VALIDATION_STEPS), CHECK_PYTEST_ARGV)
    return tuple(step.argv for recipe in recipes for step in recipe.steps)


def test_an_empty_changeset_selects_no_steps() -> None:
    plan = build_selected_gate_plan(())

    assert plan.steps == ()
    assert plan.full_gate is False


# Assertion design record: selected steps print before the recipes run
# - Assertion: ALWAYS: the selected gate prints the selected steps and reasons
#   before running them through the signal-safe recipe orchestrator,
#   preserving bounded output and structured summaries (universal rule).
# - Production subject: the plan the selected check writes to its live sink
#   before the first recipe header, observed through the run's output.
# - Case provenance: the Python source path from the gate generator; its
#   planned steps are the complete selected set, and its lint and type steps
#   share one reason, so a line shared by several steps is a reachable defect.
# - Oracle owner: the assertion's sentence, read as one plan line per selected
#   step carrying that step's label as a whole word and its reason; the
#   expected pairs come from the planner's selected set, never from
#   render_plan, and label words are runs of the selected labels' characters.
# - Rejected mutations: the plan line drops its label, the plan omits a
#   selected step, or the plan prints one line for every step sharing a reason.
# - Failure observation: a selected step that no plan line or several plan
#   lines name, or fewer distinct naming lines than selected steps.
def test_the_plan_prints_before_the_recipes_run() -> None:
    run = run_check_observation(branch_path=SELECTED_GATE_PYTHON_SOURCE_PATH)

    selected = build_selected_gate_plan((SELECTED_GATE_PYTHON_SOURCE_PATH,))
    plan_lines = run.output[: run.output.index(recipe_header(RECIPE_CHECK))]
    label_characters = "".join(
        sorted({char for item in selected.selected_steps for char in item.step.label})
    )
    label_word = re.compile(f"[{re.escape(label_characters)}]+")
    naming_lines = [
        [
            index
            for index, line in enumerate(plan_lines.splitlines())
            if item.step.label in label_word.findall(line) and item.reason in line
        ]
        for item in selected.selected_steps
    ]
    assert run.exit_code == 0
    assert selected.selected_steps
    assert all(len(lines) == 1 for lines in naming_lines), naming_lines
    assert len({lines[0] for lines in naming_lines}) == len(selected.selected_steps)
    assert SUMMARY_PATH_LABEL in run.output


def test_child_output_never_streams_to_the_live_sink() -> None:
    run = run_check_observation(
        branch_path=SELECTED_GATE_PYTHON_SOURCE_PATH,
        child_output=HIGH_VOLUME_CHILD_OUTPUT,
    )

    assert run.exit_code == 0
    assert HIGH_VOLUME_CHILD_OUTPUT not in run.output
    assert len(run.output.splitlines()) < len(HIGH_VOLUME_CHILD_OUTPUT.splitlines())


def test_a_full_gate_path_runs_the_complete_wrapper() -> None:
    run = run_check_observation(branch_path=SELECTED_GATE_FULL_GATE_PATH)

    assert run.exit_code == 0
    assert run.spawn_calls == (
        *(step.argv for step in PREFLIGHT_STEPS),
        *(step.argv for step in VALIDATION_STEPS),
        *(step.argv for step in PREFLIGHT_STEPS),
        CHECK_PYTEST_ARGV,
    )
    assert FULL_GATE_REASON in run.output
    assert recipe_header(RECIPE_VALIDATION) in run.output
    assert recipe_header(RECIPE_TEST) in run.output


def test_a_deleted_test_path_selects_no_pytest_run() -> None:
    run = run_check_observation(
        branch_path=SELECTED_GATE_PYTHON_TEST_PATH,
        branch_status="D",
    )

    assert run.exit_code == 0
    assert all(PYTEST_ARGV != call[: len(PYTEST_ARGV)] for call in run.spawn_calls)
    assert L1_TESTS_REASON not in run.output


def test_git_discovery_failure_stops_before_any_spawn() -> None:
    run = run_check_observation(
        branch_path=GIT_DISCOVERY_FAILURE_STDOUT,
        branch_returncode=GIT_DISCOVERY_FAILURE_EXIT_CODE,
        branch_stderr=GIT_DISCOVERY_FAILURE_STDERR,
    )

    assert run.exit_code == GIT_DISCOVERY_FAILURE_EXIT_CODE
    assert run.spawn_calls == ()
    assert run.runner_calls == (selected_gate_branch_discovery_argv(),)
    assert GIT_DISCOVERY_ERROR_PREFIX in run.output
    assert GIT_DISCOVERY_STDOUT_LABEL in run.output
    assert GIT_DISCOVERY_STDERR_LABEL in run.output
    assert GIT_DISCOVERY_FAILURE_STDOUT in run.output
    assert GIT_DISCOVERY_FAILURE_STDERR in run.output


def test_a_repo_without_origin_reports_the_unset_head() -> None:
    observation = missing_origin_observation()

    assert observation.run.exit_code == GIT_DISCOVERY_FAILURE_EXIT_CODE
    assert observation.run.spawn_calls == ()
    assert GIT_DISCOVERY_ERROR_PREFIX in observation.run.output
    assert observation.helper_failure in observation.run.output


def test_collection_propagates_git_failure_as_a_typed_error() -> None:
    runner = failing_discovery_runner()

    with pytest.raises(GitDiscoveryError) as caught:
        with synthetic_repository() as repo:
            collect_selected_gate_paths(repo.root, runner=runner)

    assert GIT_DISCOVERY_ERROR_PREFIX in str(caught.value)
    assert GIT_DISCOVERY_FAILURE_STDERR in str(caught.value)
    assert runner.calls == [selected_gate_branch_discovery_argv()]


def test_infrastructure_path_without_an_index_is_rejected_by_name() -> None:
    with synthetic_repository() as repo:
        layout = reach_layout(InfrastructureReach.NODE_LOCAL, repo)

    with pytest.raises(InfrastructureIndexRequired) as caught:
        build_selected_gate_plan((layout.changed_path,))

    assert caught.value.paths == (layout.changed_path,)
    assert layout.changed_path in str(caught.value)


def test_a_changeset_of_l3_files_selects_no_pytest_target() -> None:
    files = tuple(sorted(l3_fixture_paths()))

    local = build_selected_gate_plan(files)
    full = build_full_gate_plan(files)

    assert files
    assert plan_pytest_arguments(local) == ()
    for plan in (local, full):
        assert not l3_fixture_paths() & plan_pytest_targets(plan)


@pytest.mark.parametrize("category", tuple(PathCategory), ids=str)
def test_no_changed_path_category_selects_an_l3_test(
    category: PathCategory,
) -> None:
    for pattern in PATH_CATEGORY_PATTERNS[category]:
        path = path_from_pattern(pattern)
        changed = (path, *sorted(l3_fixture_paths()))
        with synthetic_repository() as repo:
            local = build_selected_gate_plan(
                changed, test_infrastructure=index_first_party(repo.root)
            )
        full = build_full_gate_plan(changed)

        for plan, recipes in ((local, None), (full, CHECK_RECIPES)):
            assert not l3_fixture_paths() & plan_pytest_targets(plan), path
            assert all(
                step.argv[: len(PYTEST_ARGV)] == PYTEST_ARGV
                for step in plan.steps
                if "pytest" in step.argv
            ), path
            if plan.full_gate:
                assert tuple(step.argv for step in plan.steps) == _full_surface_steps(
                    recipes
                )


def test_a_node_local_reach_of_an_l3_test_selects_no_l3_target() -> None:
    with synthetic_repository() as repo:
        layout = l3_reach_layout(repo)
    reached = layout.index.reach(layout.changed_path)
    _, l3_path = layout.tests

    plan = build_selected_gate_plan(
        (layout.changed_path,), test_infrastructure=layout.index
    )

    assert reached.kind is InfrastructureReach.NODE_LOCAL
    assert l3_path in reached.tests
    assert plan.full_gate is False
    assert l3_path not in plan_pytest_targets(plan)
    assert all(
        step.argv[: len(PYTEST_ARGV)] == PYTEST_ARGV
        for step in plan.steps
        if "pytest" in step.argv
    )


def test_a_full_gate_path_selects_the_full_surface_without_the_l3_tests() -> None:
    plan = build_selected_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))

    assert plan.full_gate is True
    assert plan_collected_files(plan) == (default_suite_fixture_paths(),)
    assert all(
        step.argv[: len(PYTEST_ARGV)] == PYTEST_ARGV
        for step in plan.steps
        if "pytest" in step.argv
    )


def test_widening_to_the_full_suite_removes_no_other_step() -> None:
    plan = build_selected_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))

    assert plan.full_gate
    assert tuple(step.argv for step in plan.steps) == _full_surface_steps()


def test_the_exclusion_leaves_l3_files_out_of_a_collected_directory() -> None:
    directory = PurePosixPath(sorted(l3_fixture_paths())[0]).parent.as_posix()
    in_directory = frozenset(
        test_file.path
        for test_file in l3_fixture_files()
        if PurePosixPath(test_file.path).parent.as_posix() == directory
    )

    excluded = fixture_collection(l3_fixture_files(), (*L3_SKIP_ARGV, directory))
    unfiltered = fixture_collection(l3_fixture_files(), (directory,))

    assert excluded.exit_code == 0, excluded.output
    assert unfiltered.exit_code == 0, unfiltered.output
    assert unfiltered.collected_files == in_directory
    assert excluded.collected_files
    assert excluded.collected_files == in_directory - l3_fixture_paths()


@pytest.mark.parametrize(
    "branch_path",
    (
        SELECTED_GATE_PYTHON_SOURCE_PATH,
        SELECTED_GATE_FULL_GATE_PATH,
        unrelated_validation_source_path(),
    ),
    ids=str,
)
@pytest.mark.parametrize(
    "run_observation", (run_check_observation, run_full_check_observation)
)
def test_every_gate_execution_names_the_exclusion_before_any_step_runs(
    run_observation: Callable[..., RunObservation],
    branch_path: str,
) -> None:
    run = run_observation(branch_path=branch_path)

    assert run.exit_code == 0
    assert run.output.index(L3_SKIPPED_REASON) < run.output.index(RECIPE_HEADER_PREFIX)


@pytest.mark.parametrize(
    "run_observation", (run_check_observation, run_full_check_observation)
)
def test_a_full_gate_execution_spawns_only_exclusion_carrying_pytest_runs(
    run_observation: Callable[..., RunObservation],
) -> None:
    run = run_observation(branch_path=unrelated_validation_source_path())

    pytest_calls = pytest_argvs(run.spawn_calls)
    assert run.exit_code == 0
    assert pytest_calls
    assert all(
        fixture_collected_files(call) == default_suite_fixture_paths()
        for call in pytest_calls
    )
    assert tuple(call for call in run.spawn_calls if call not in pytest_calls) == tuple(
        step.argv
        for recipe in CHECK_RECIPES
        for step in (*PREFLIGHT_STEPS, *recipe.steps)
        if step.argv[: len(PYTEST_ARGV)] != PYTEST_ARGV
    )


def test_direct_execution_runs_a_named_l3_test_whatever_the_changeset() -> None:
    # Both gate wrappers exclude the L3 tests whatever the changeset is;
    # direct execution naming an L3 file still runs it.
    named = tuple(l3_fixture_paths())
    gate_runs = (
        run_check_observation(branch_path=unrelated_validation_source_path()),
        run_full_check_observation(branch_path=unrelated_validation_source_path()),
    )
    direct = direct_test_observation(named)

    for run in gate_runs:
        assert pytest_argvs(run.spawn_calls)
        assert all(
            fixture_collected_files(call) == default_suite_fixture_paths()
            for call in pytest_argvs(run.spawn_calls)
        )

    assert direct.exit_code == 0
    (direct_pytest_call,) = pytest_argvs(direct.spawn_calls)
    assert set(direct_pytest_call[len(PYTEST_ARGV) :]) == set(named)
    assert fixture_collected_files(direct_pytest_call) == l3_fixture_paths()


def test_ci_full_verification_without_a_default_branch_selects_by_the_first_parent() -> (
    None
):
    # CI's merge-commit checkout carries no remote default branch, so the full
    # gate discovers the changeset against the first parent and still excludes
    # the L3 tests.
    run = first_parent_full_check_observation(
        branch_path=unrelated_validation_source_path()
    )

    assert run.exit_code == 0
    assert run.runner_calls[0] == selected_gate_branch_discovery_argv(
        base_ref=FIRST_PARENT_BASE_REF
    )
    pytest_calls = pytest_argvs(run.spawn_calls)
    assert pytest_calls
    assert all(
        fixture_collected_files(call) == default_suite_fixture_paths()
        for call in pytest_calls
    )
    plan_end = run.output.index(RECIPE_HEADER_PREFIX)
    assert run.output.index(L3_SKIPPED_REASON) < plan_end
    assert (
        run.output.index(f"{CHANGESET_BASE_LABEL}: {FIRST_PARENT_BASE_REF}") < plan_end
    )


# The profile options the `check-local-profile` and `check-full-profile`
# Assertions name, spelled as pytest receives them.
LOCAL_PROFILE_OPTION = "--hypothesis-profile=local"
FULL_PROFILE_OPTION = "--hypothesis-profile=full"


def _profile_options(argv: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        argument for argument in argv if argument.startswith("--hypothesis-profile")
    )


def test_every_pytest_step_of_check_loads_the_local_profile() -> None:
    targeted = build_selected_gate_plan((SELECTED_GATE_PYTHON_TEST_PATH,))
    full_surface = run_check_observation(branch_path=SELECTED_GATE_FULL_GATE_PATH)

    targeted_steps = pytest_argvs(step.argv for step in targeted.steps)
    full_surface_steps = pytest_argvs(full_surface.spawn_calls)

    assert full_surface.exit_code == 0
    assert targeted_steps
    assert full_surface_steps
    assert all(
        _profile_options(argv) == (LOCAL_PROFILE_OPTION,)
        for argv in (*targeted_steps, *full_surface_steps)
    )


def test_every_pytest_step_of_check_full_loads_the_full_profile() -> None:
    plan = build_full_gate_plan((SELECTED_GATE_PYTHON_TEST_PATH,))
    run = run_full_check_observation(branch_path=unrelated_validation_source_path())

    planned = pytest_argvs(step.argv for step in plan.steps)
    spawned = pytest_argvs(run.spawn_calls)

    assert run.exit_code == 0
    assert planned
    assert spawned
    assert all(
        _profile_options(argv) == (FULL_PROFILE_OPTION,)
        for argv in (*planned, *spawned)
    )


# Level selection. The tree holds Nodes alpha, its child, and beta, each with
# one l1, one l2, and one l3 file; each case names its own changed paths.
TREE = level_tree()
EVERY_L1 = TREE.level(EXECUTION_LEVEL_L1)
EVERY_L2 = TREE.level(EXECUTION_LEVEL_L2)
ALPHA_L2 = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L2)
CHILD_L2 = TREE.at(NODE_ALPHA_CHILD, EXECUTION_LEVEL_L2)
BETA_L2 = TREE.at(NODE_BETA, EXECUTION_LEVEL_L2)
SKILL_SCRIPT_PATH = "src/plugins/sample/skills/sample/scripts/sample.py"
SUBJECT_MODULE = "outcomeeng.sample.subject"
HELPER_MODULE = "outcomeeng_testing.harnesses.sample"


def _tree_plan(
    changed: tuple[str, ...],
    *,
    reuse: ReuseLookup | None = None,
    test_infrastructure: InfrastructureIndex | None = None,
) -> SelectedGatePlan:
    return build_selected_gate_plan(
        changed,
        test_files=TREE.paths,
        test_infrastructure=test_infrastructure or selected_gate_reach_index(),
        reuse=reuse or reuse_of(()),
    )


@pytest.mark.parametrize(
    "changed",
    (
        (f"{NODE_BETA}/beta.md",),
        (ROOT_README_PATH,),
        (SKILL_SCRIPT_PATH,),
        (SELECTED_GATE_FULL_GATE_PATH,),
        (TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L2),),
    ),
    ids=str,
)
def test_every_changeset_targets_every_l1_file_it_does_not_reuse(
    changed: tuple[str, ...],
) -> None:
    reused = sorted(EVERY_L1)[:1]

    fresh = _tree_plan(changed)
    reusing = _tree_plan(changed, reuse=reuse_of(reused))

    if fresh.full_gate:
        assert plan_pytest_targets(fresh) == frozenset()
        assert {f"--ignore={path}" for path in reused} <= plan_pytest_targets(reusing)
    else:
        assert EVERY_L1 <= plan_pytest_targets(fresh)
        assert plan_pytest_targets(reusing) & EVERY_L1 == EVERY_L1 - set(reused)


def test_an_empty_changeset_targets_no_l1_file() -> None:
    assert plan_pytest_targets(_tree_plan(())) == frozenset()


def test_the_l2_files_of_touched_nodes_run_and_no_other_l2_file() -> None:
    plan = _tree_plan((f"{NODE_BETA}/beta.md",))
    reusing = _tree_plan((f"{NODE_BETA}/beta.md",), reuse=reuse_of((BETA_L2,)))

    assert plan_pytest_targets(plan) & EVERY_L2 == {BETA_L2}
    assert plan_pytest_targets(reusing) & EVERY_L2 == frozenset()
    assert [touch.test_file for touch in plan.l2_touches] == [BETA_L2]


def test_a_spx_path_touches_its_deepest_node_and_each_descendant() -> None:
    in_alpha = _tree_plan((f"{NODE_ALPHA}/ISSUES.md",))
    in_child_tests = _tree_plan((TREE.at(NODE_ALPHA_CHILD, EXECUTION_LEVEL_L1),))
    at_root = _tree_plan(("spx/plugins.product.md",))

    assert (
        node_directory(f"{NODE_ALPHA_CHILD}/tests/data/case.json") == NODE_ALPHA_CHILD
    )
    assert node_directory("spx/plugins.product.md") == "spx"
    assert plan_pytest_targets(in_alpha) & EVERY_L2 == {ALPHA_L2, CHILD_L2}
    assert plan_pytest_targets(in_child_tests) & EVERY_L2 == {CHILD_L2}
    assert plan_pytest_targets(at_root) & EVERY_L2 == EVERY_L2


def test_a_decision_record_touches_each_node_it_governs() -> None:
    record = "spx/25-sample.adr.md"
    governed = f"{NODE_BETA}/41-deep.enabler"

    assert governed_by_decision_record(record, NODE_BETA)
    assert governed_by_decision_record(record, governed)
    assert not governed_by_decision_record(record, NODE_ALPHA)
    assert not governed_by_decision_record(f"{NODE_ALPHA}/ISSUES.md", NODE_BETA)
    assert not governed_by_decision_record(
        f"{NODE_ALPHA}/40-inner.pdr.md", NODE_ALPHA_CHILD
    )
    assert governed_by_decision_record(
        f"{NODE_ALPHA}/20-inner.pdr.md", NODE_ALPHA_CHILD
    )


def test_a_first_party_module_touches_the_nodes_whose_tests_import_it() -> None:
    index = import_index(
        test_imports={TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1): (HELPER_MODULE,)},
        module_imports={HELPER_MODULE: (SUBJECT_MODULE,)},
    )
    unreached = "outcomeeng.sample.unreached"
    index_with_unreached = import_index(
        test_imports={TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1): (HELPER_MODULE,)},
        module_imports={HELPER_MODULE: (SUBJECT_MODULE,), unreached: ()},
    )

    direct = _tree_plan((module_path(HELPER_MODULE),), test_infrastructure=index)
    transitive = _tree_plan((module_path(SUBJECT_MODULE),), test_infrastructure=index)
    untouched = _tree_plan(
        (module_path(unreached),), test_infrastructure=index_with_unreached
    )

    for plan in (direct, transitive):
        assert plan_pytest_targets(plan) & EVERY_L2 == {ALPHA_L2}
    assert plan_pytest_targets(untouched) & EVERY_L2 == frozenset()


@pytest.mark.parametrize(
    "changed",
    (
        SKILL_SCRIPT_PATH,
        "src/plugins/sample/skills/sample/SKILL.md",
        "src/templates/sample.md",
        "dist/claude/sample/skills/sample/SKILL.md",
        ROOT_README_PATH,
        "outcomeeng_testing/fixtures/sample.json",
        "uv.lock",
        "outcomeeng/validation/sample.py",
    ),
    ids=str,
)
def test_every_other_path_touches_every_node_that_holds_an_l2_file(
    changed: str,
) -> None:
    plan = _tree_plan((changed,))

    if plan.full_gate:
        assert {touch.test_file for touch in plan.l2_touches} == EVERY_L2
    else:
        assert plan_pytest_targets(plan) & EVERY_L2 == EVERY_L2


def test_a_run_records_its_outcome_and_every_named_input() -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    frame = sample_frame()
    frame.reads.update(
        {
            absolute("outcomeeng/__pycache__/cached.cpython-314.pyc"),
            f"{INTERPRETER_PREFIX}/lib/os.py",
            absolute("spx"),
        }
    )

    record = record_run(repository, test_file, frame=frame)

    assert record.outcome == "passed"
    assert set(record.inputs.files) == {
        *SAMPLE_READS,
        "outcomeeng/cached.py",
        test_file,
        "uv.lock",
        "pyproject.toml",
        "conftest.py",
        "spx/conftest.py",
        f"{NODE_ALPHA}/conftest.py",
        f"{NODE_ALPHA}/tests/conftest.py",
    }
    assert record.inputs.files["uv.lock"] == content_hash(b"version = 1\n")
    assert record.inputs.files["conftest.py"] == content_hash(None)
    assert record.inputs.interpreter == INTERPRETER_VERSION
    assert record.inputs.path_set == path_set_hash(repository.listing)
    assert dict(record.inputs.environment) == repository.environment
    assert record.blockers == ()


def test_the_gate_reads_the_version_and_environment_of_the_pytest_interpreter() -> None:
    # The record holds what the pytest process sees, so the gate compares the
    # report of the interpreter the pytest step runs under, never its own.
    report = (
        '{"version": "3.14.2 (main)", '
        '"environ": {"PATH": "/repo/.venv/bin:/usr/bin", "SPX_SAMPLE": "1"}}'
    )

    parsed = parse_pytest_interpreter(report)

    launcher = PYTEST_ARGV[: PYTEST_ARGV.index("-m")]
    assert INTERPRETER_VERSION_ARGV[: len(launcher)] == launcher
    assert parsed is not None
    assert parsed.version == "3.14.2 (main)"
    assert recorded_environment(parsed.environ)["PATH"] == "/repo/.venv/bin:/usr/bin"
    assert parse_pytest_interpreter("3.14.2") is None


def test_a_cached_import_adds_the_footprint_of_its_first_import() -> None:
    tracker = InputTracker()
    first, second = TraceFrame(), TraceFrame()
    tracker.push(first)
    footprint = tracker.begin_import(SUBJECT_MODULE)
    tracker.on_event("open", (absolute(module_path(SUBJECT_MODULE)), "rb", 0))
    tracker.end_import(SUBJECT_MODULE, footprint)
    tracker.pop(first)

    tracker.push(second)
    tracker.attribute_import(imported_module_names(SUBJECT_MODULE, ()))
    tracker.on_event("open", (absolute("spx/data.json"), "w", 0))
    tracker.pop(second)

    assert absolute(module_path(SUBJECT_MODULE)) in first.reads
    assert second.reads == {absolute(module_path(SUBJECT_MODULE))}
    assert recorded_environment({"OUTCOMEENG_X": "1", "OTHER": "2"}) == {
        "HOME": None,
        "OUTCOMEENG_X": "1",
        "PATH": None,
        "TMPDIR": None,
    }


def test_a_passing_record_whose_inputs_read_the_same_is_reused_and_named() -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    store = memory_store()
    store.write(record_run(repository, test_file, head=OTHER_HEAD))

    plan = _tree_plan((ROOT_README_PATH,), reuse=store_lookup(store, repository))
    rendered = render_plan(plan)
    repository.files["outcomeeng/subject.py"] += b"VALUE = 2\n"
    changed = _tree_plan((ROOT_README_PATH,), reuse=store_lookup(store, repository))

    assert test_file not in plan_pytest_targets(plan)
    assert [item.test_file for item in plan.reused] == [test_file]
    assert any(
        test_file in line and OTHER_HEAD in line and RECORDED_AT in line
        for line in rendered.splitlines()
    )
    assert test_file in plan_pytest_targets(changed)


@pytest.mark.parametrize(
    "event", ("subprocess.Popen", "os.exec", "os.posix_spawn", "os.spawn", "os.system")
)
def test_a_run_that_starts_a_process_is_never_reused(event: str) -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    tracker = InputTracker()
    frame = sample_frame()
    tracker.push(frame)
    tracker.on_event(event, ("git",))
    tracker.pop(frame)
    store = memory_store()
    store.write(record_run(repository, test_file, frame=frame))

    assert frame.processes == {event}
    assert store_lookup(store, repository)(test_file) is None


@pytest.mark.parametrize(
    ("read", "reused"),
    (
        ("/elsewhere/data.json", False),
        (absolute(".hypothesis/constants/sample"), False),
        (f"{INTERPRETER_PREFIX}/lib/json/__init__.py", True),
        (absolute("outcomeeng/__pycache__/subject.cpython-314.pyc"), True),
        ("/elsewhere/__pycache__/other.cpython-314.pyc", True),
    ),
)
def test_a_run_that_reads_an_ignored_or_outside_file_is_never_reused(
    read: str, reused: bool
) -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    repository.files[".hypothesis/constants/sample"] = b"cache"
    repository.ignored.add(".hypothesis/constants/sample")
    frame = sample_frame()
    frame.reads.add(read)
    store = memory_store()
    store.write(record_run(repository, test_file, frame=frame))

    assert (store_lookup(store, repository)(test_file) is not None) is reused


@pytest.mark.parametrize("outcome", ("failed", "skipped", "interrupted"))
def test_a_result_other_than_passed_is_never_reused(outcome: str) -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    store = memory_store()
    store.write(record_run(repository, test_file))
    store.write(
        record_run(
            repository, test_file, outcome=outcome, recorded_at=LATER_RECORDED_AT
        )
    )

    assert store_lookup(store, repository)(test_file) is None


def test_check_full_reads_and_writes_no_result_record() -> None:
    # The result-record plugin is the one writer of a record, and only a
    # `check` pytest step loads it; `check-full` plans and spawns none.
    plan = build_full_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))
    run = run_full_check_observation(branch_path=unrelated_validation_source_path())

    assert run.exit_code == 0
    assert pytest_argvs(run.spawn_calls)
    assert all(
        RESULT_PLUGIN_MODULE not in argv
        for argv in (*(step.argv for step in plan.steps), *run.spawn_calls)
    )


def test_the_store_lives_under_the_git_common_directory_outside_spx() -> None:
    common = "/pool/plugins.git"
    runner = RecordingGitRunner(
        outputs={
            GIT_COMMON_DIR_ARGV: GitCommandResult(returncode=0, stdout=f"{common}\n"),
            GIT_HEAD_ARGV: GitCommandResult(returncode=0, stdout=f"{HEAD}\n"),
            GIT_PATH_SET_ARGV: GitCommandResult(returncode=0, stdout="a\0b\0"),
        }
    )

    facts = repository_facts(PurePosixPath("/pool/worktrees/one"), runner=runner)  # type: ignore[arg-type]

    assert facts is not None
    assert facts.store_directory.as_posix() == f"{common}/{STORE_DIRECTORY_NAME}"
    assert ".spx" not in facts.store_directory.parts
    assert facts.head == HEAD


def test_each_record_is_renamed_into_place_under_its_content_key() -> None:
    test_file = TREE.at(NODE_ALPHA, EXECUTION_LEVEL_L1)
    repository = sample_repository(test_file)
    files = MemoryStoreFiles()
    store = memory_store(files)
    first = record_run(repository, test_file)
    repository.files["outcomeeng/subject.py"] += b"VALUE = 2\n"
    second = record_run(repository, test_file)

    first_name = store.write(first)
    second_name = store.write(second)

    assert files.operations[0][0] == "write"
    assert files.operations[1] == ("replace", files.operations[0][1], first_name)
    assert files.operations[0][1] != first_name
    assert first_name.startswith(record_key_prefix(test_file))
    assert first_name != second_name
    assert set(files.contents) == {first_name, second_name}
