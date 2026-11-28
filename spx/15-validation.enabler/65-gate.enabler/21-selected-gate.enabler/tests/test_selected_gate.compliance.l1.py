"""Compliance evidence for selected gate execution."""

from __future__ import annotations

from pathlib import PurePosixPath

import pytest

from outcomeeng.validation import (
    PYTEST_ARGV,
    VALIDATION_STEPS,
    Recipe,
)
from outcomeeng.validation._git import GitCommandResult
from outcomeeng.validation._steps import EXECUTION_LEVEL_L1, EXECUTION_LEVEL_L2
from outcomeeng.validation.infrastructure_index import (
    InfrastructureIndex,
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
    CHECK_PYTEST_ARGV,
    RESULT_PLUGIN_MODULE,
    ROOT_README_PATH,
    INTERPRETER_VERSION_ARGV,
    InfrastructureIndexRequired,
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
    SELECTED_GATE_PYTHON_TEST_PATH,
)
from outcomeeng_testing.harnesses.gate import (
    RecordingGitRunner,
    selected_gate_reach_index,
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
    l3_fixture_paths,
    plan_pytest_arguments,
    plan_pytest_targets,
    pytest_argvs,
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


def test_a_changeset_of_l3_files_selects_no_pytest_target() -> None:
    files = tuple(sorted(l3_fixture_paths()))

    local = build_selected_gate_plan(files)
    full = build_full_gate_plan(files)

    assert files
    assert plan_pytest_arguments(local) == ()
    for plan in (local, full):
        assert not l3_fixture_paths() & plan_pytest_targets(plan)


def test_widening_to_the_full_suite_removes_no_other_step() -> None:
    plan = build_selected_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))

    assert plan.full_gate
    assert tuple(step.argv for step in plan.steps) == _full_surface_steps()


# The profile options the `check-local-profile` and `check-full-profile`
# Assertions name, spelled as pytest receives them.
LOCAL_PROFILE_OPTION = "--hypothesis-profile=local"
FULL_PROFILE_OPTION = "--hypothesis-profile=full"


def _profile_options(argv: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        argument for argument in argv if argument.startswith("--hypothesis-profile")
    )


def _planned_pytest_argvs(plan: SelectedGatePlan) -> tuple[tuple[str, ...], ...]:
    return pytest_argvs(step.argv for step in plan.steps)


def test_a_first_party_module_without_an_index_is_rejected_by_name() -> None:
    changed = (
        "outcomeeng_testing/harnesses/sample.py",
        "outcomeeng/sample/subject.py",
        "outcomeeng_evals/sample.py",
    )

    with pytest.raises(InfrastructureIndexRequired) as caught:
        build_selected_gate_plan(changed)

    # `outcomeeng_evals/**` lies in the full-gate surface, so the index never
    # decides it.
    assert caught.value.paths == tuple(sorted(changed[:2]))
    assert all(path in str(caught.value) for path in changed[:2])


def test_every_planned_pytest_step_of_check_loads_the_local_profile() -> None:
    plans = (
        build_selected_gate_plan((SELECTED_GATE_PYTHON_TEST_PATH,)),
        build_selected_gate_plan((SELECTED_GATE_FULL_GATE_PATH,)),
    )

    argvs = tuple(argv for plan in plans for argv in _planned_pytest_argvs(plan))

    assert plans[1].full_gate is True
    assert len(argvs) == len(plans)
    assert all(_profile_options(argv) == (LOCAL_PROFILE_OPTION,) for argv in argvs)


def test_every_planned_pytest_step_of_check_full_loads_the_full_profile() -> None:
    argvs = _planned_pytest_argvs(
        build_full_gate_plan((SELECTED_GATE_PYTHON_TEST_PATH,))
    )

    assert argvs
    assert all(_profile_options(argv) == (FULL_PROFILE_OPTION,) for argv in argvs)


def test_check_full_plans_no_result_record_plugin() -> None:
    # The result-record plugin is the one reader and writer of a record in a
    # pytest run, and only a `check` pytest step loads it.
    check = build_selected_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))
    full = build_full_gate_plan((SELECTED_GATE_FULL_GATE_PATH,))

    assert all(RESULT_PLUGIN_MODULE in argv for argv in _planned_pytest_argvs(check))
    assert _planned_pytest_argvs(full)
    assert all(RESULT_PLUGIN_MODULE not in step.argv for step in full.steps)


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
