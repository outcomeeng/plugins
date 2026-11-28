"""Observations of the L3 tests through real pytest collection.

The harness writes a violating whole-payload fixture, test files at every
execution level, into a temporary repository and reports which files real
pytest collects for the argument tail of a pytest argv the production recipes
compose. It also reports the argvs a recipe dispatch spawns against that repository and the
command the `justfile` recipe body resolves to for the words a caller passes, and
projects a selected-gate plan onto the pytest arguments its steps carry. The
linked tests own every predicate over those observations.

Exception case: Stage 5, Interaction protocols — the dispatch observation runs
the production entry point through the gate harness's recording spawner, which
exposes the spawned argvs without launching the L3 tests themselves.
"""

from __future__ import annotations

import io
import os
import shlex
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from outcomeeng.validation import L3_LEVEL, PREFLIGHT_STEPS, PYTEST_ARGV, TEST_STEPS
from outcomeeng.validation import VALIDATION_ENTRY_COMMAND
from outcomeeng.validation.__main__ import main as validation_main
from outcomeeng.validation._steps import (
    HYPOTHESIS_PROFILE_OPTION,
    PYTEST_NODE_ID_SEPARATOR,
)
from outcomeeng.validation.selected_gate import RESULT_PLUGIN_ARGV, SelectedGatePlan
from outcomeeng_testing.generators.gate import GeneratedTestFile, l3_fixture_files
from outcomeeng_testing.harnesses.gate import RecordingSpawner
from outcomeeng_testing.harnesses.real_agent_selection import REPOSITORY_ROOT

PYTEST_MODULE_TOKEN: Final = "pytest"
# The collection runs outside the repository, so the repository root is put on the
# import path for the exclusion plugin the argument tail names.
PYTHONPATH_VARIABLE: Final = "PYTHONPATH"
COLLECTION_TIMEOUT_SECONDS: Final = 120
JUST_TIMEOUT_SECONDS: Final = 30
FIXTURE_TEST_SOURCE: Final = "def test_case() -> None:\n    pass\n"
FIXTURE_PYTEST_CONFIG_NAME: Final = "pytest.ini"
FIXTURE_PYTEST_CONFIG: Final = "[pytest]\n"
COLLECTION_ARGV: Final = (
    sys.executable,
    "-m",
    PYTEST_MODULE_TOKEN,
    "--collect-only",
    "-q",
    "-p",
    "no:cacheprovider",
    "--import-mode=importlib",
    # The repository registers its Hypothesis profiles through `addopts`; the
    # fixture's own configuration does not, so the collection loads the module.
    "-p",
    "outcomeeng_testing.hypothesis_profiles",
    "-c",
    FIXTURE_PYTEST_CONFIG_NAME,
)
JUST_DRY_RUN_ARGV: Final = ("just", "--dry-run", "--justfile")
FULL_GATE_RECIPE_FIXTURES: Final = (
    REPOSITORY_ROOT / "outcomeeng_testing" / "fixtures" / "full_gate_recipe"
)
# `just --dry-run` prints each command line of the recipe to stderr.
SPAWN_BUDGET: Final = len(PREFLIGHT_STEPS) + len(TEST_STEPS)


def pytest_argument_tail(argv: Sequence[str]) -> tuple[str, ...]:
    """Return the arguments that follow the pytest module in a spawned argv."""

    return tuple(argv[argv.index(PYTEST_MODULE_TOKEN) + 1 :])


def pytest_argvs(argvs: Iterable[Sequence[str]]) -> tuple[tuple[str, ...], ...]:
    """Return the argvs that spawn pytest, in the order given."""

    return tuple(
        tuple(argv) for argv in argvs if tuple(argv[: len(PYTEST_ARGV)]) == PYTEST_ARGV
    )


def plan_pytest_arguments(plan: SelectedGatePlan) -> tuple[tuple[str, ...], ...]:
    """Return the pytest targets of each planned pytest step, in plan order.

    The Hypothesis profile option and the result-record plugin every planned
    `check` pytest step carries are no target.
    """

    return tuple(
        tuple(
            argument
            for argument in _without_result_plugin(argv[len(PYTEST_ARGV) :])
            if not argument.startswith(HYPOTHESIS_PROFILE_OPTION)
        )
        for argv in pytest_argvs(step.argv for step in plan.steps)
    )


def _without_result_plugin(arguments: Sequence[str]) -> tuple[str, ...]:
    kept = list(arguments)
    width = len(RESULT_PLUGIN_ARGV)
    for start in range(len(kept) - width, -1, -1):
        if tuple(kept[start : start + width]) == RESULT_PLUGIN_ARGV:
            del kept[start : start + width]
    return tuple(kept)


def plan_pytest_targets(plan: SelectedGatePlan) -> frozenset[str]:
    """Return every pytest argument the plan's pytest steps carry."""

    return frozenset(
        argument for arguments in plan_pytest_arguments(plan) for argument in arguments
    )


def l3_fixture_paths() -> frozenset[str]:
    """Return the fixture paths the generator composed at the L3 level."""

    return frozenset(
        test_file.path
        for test_file in l3_fixture_files()
        if test_file.level == L3_LEVEL
    )


def default_suite_fixture_paths() -> frozenset[str]:
    """Return the fixture paths the generator composed at every other level."""

    return frozenset(
        test_file.path
        for test_file in l3_fixture_files()
        if test_file.level != L3_LEVEL
    )


def write_fixture(root: Path, files: Sequence[GeneratedTestFile]) -> None:
    """Write ``files`` as passing test files beneath ``root``."""

    for test_file in files:
        target = root / test_file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(FIXTURE_TEST_SOURCE, encoding="utf-8")


@dataclass(frozen=True)
class FixtureCollection:
    """The test files one real pytest collection reports over the fixture."""

    exit_code: int
    collected_files: frozenset[str]
    output: str


def fixture_collection(
    files: Sequence[GeneratedTestFile], pytest_arguments: Sequence[str]
) -> FixtureCollection:
    """Collect ``pytest_arguments`` over a fixture of ``files`` with real pytest.

    Arguments are relative to the fixture root, which carries its own empty
    pytest configuration so the collection depends on the arguments alone.
    """

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_fixture(root, files)
        (root / FIXTURE_PYTEST_CONFIG_NAME).write_text(
            FIXTURE_PYTEST_CONFIG, encoding="utf-8"
        )
        completed = subprocess.run(
            (*COLLECTION_ARGV, *pytest_arguments),
            cwd=root,
            env={**os.environ, PYTHONPATH_VARIABLE: str(REPOSITORY_ROOT)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=COLLECTION_TIMEOUT_SECONDS,
            check=False,
        )
    return FixtureCollection(
        exit_code=completed.returncode,
        collected_files=frozenset(
            line.strip().split(PYTEST_NODE_ID_SEPARATOR, maxsplit=1)[0]
            for line in completed.stdout.splitlines()
            if PYTEST_NODE_ID_SEPARATOR in line
        ),
        output=completed.stdout + completed.stderr,
    )


def fixture_collected_files(pytest_argv: Sequence[str]) -> frozenset[str]:
    """Return the fixture files real pytest collects for a pytest argv's arguments."""

    return fixture_collection(
        l3_fixture_files(), pytest_argument_tail(pytest_argv)
    ).collected_files


def plan_collected_files(plan: SelectedGatePlan) -> tuple[frozenset[str], ...]:
    """Return the fixture files real pytest collects for each planned pytest step."""

    return tuple(
        fixture_collected_files(argv)
        for argv in pytest_argvs(step.argv for step in plan.steps)
    )


def recipe_dispatch_spawns(
    argv: Sequence[str], files: Sequence[GeneratedTestFile]
) -> tuple[tuple[str, ...], ...]:
    """Return the argvs the entry point spawns for ``argv`` against ``files``."""

    spawner = RecordingSpawner(exit_codes=[os.EX_OK] * SPAWN_BUDGET)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_fixture(root, files)
        validation_main(list(argv), spawner=spawner, sink=io.StringIO(), repo=root)
    return tuple(spawner.spawn_calls)


@dataclass(frozen=True)
class DispatchCollection:
    """The pytest argv a recipe dispatch spawns and what real pytest collects for it."""

    pytest_argv: tuple[str, ...]
    collection: FixtureCollection


def dispatch_collection(
    argv: Sequence[str],
    fixture: Sequence[GeneratedTestFile],
    repository: Sequence[GeneratedTestFile] | None = None,
) -> DispatchCollection:
    """Return the single pytest argv the entry point spawns for ``argv`` and its collection.

    The dispatch runs against ``repository`` (``fixture`` when omitted); real
    pytest then collects the spawned argument tail over ``fixture``.
    """

    spawns = recipe_dispatch_spawns(argv, fixture if repository is None else repository)
    (pytest_argv,) = pytest_argvs(spawns)
    return DispatchCollection(
        pytest_argv=pytest_argv,
        collection=fixture_collection(fixture, pytest_argument_tail(pytest_argv)),
    )


def full_gate_skipping_recipe_fixture_path() -> Path:
    """Return the inert `justfile` whose `check-full` recipe skips the full gate."""

    return FULL_GATE_RECIPE_FIXTURES / "check_full_dispatches_the_test_recipe.just"


def justfile_recipe_command(
    recipe: str, *arguments: str, justfile: Path | None = None
) -> tuple[str, ...]:
    """Return the command line a `justfile` resolves ``recipe`` to.

    ``arguments`` are the words a caller passes to the recipe. ``justfile``
    defaults to the repository's own; a fixture path reads that payload instead.
    """

    source = REPOSITORY_ROOT / "justfile" if justfile is None else justfile
    completed = subprocess.run(
        (*JUST_DRY_RUN_ARGV, str(source), recipe, *arguments),
        cwd=REPOSITORY_ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=JUST_TIMEOUT_SECONDS,
        check=False,
    )
    lines = [line for line in completed.stderr.splitlines() if line.strip()]
    if completed.returncode != 0 or len(lines) != 1:
        raise RuntimeError(
            f"just --dry-run {recipe} exited {completed.returncode}: {completed.stderr}"
        )
    return tuple(shlex.split(lines[0]))


@dataclass(frozen=True)
class RecipeDispatch:
    """A resolved recipe line split after its first validation-entry-length words.

    `entry` holds the words in the position of the command that starts the
    validation entry point; `recipe_words` holds the words after them.
    """

    entry: tuple[str, ...]
    recipe_words: tuple[str, ...]


def justfile_recipe_dispatch(
    recipe: str, *arguments: str, justfile: Path | None = None
) -> RecipeDispatch:
    """Return the command a `justfile` resolves ``recipe`` to, split after the entry position."""

    command = justfile_recipe_command(recipe, *arguments, justfile=justfile)
    split = len(VALIDATION_ENTRY_COMMAND)
    return RecipeDispatch(entry=command[:split], recipe_words=command[split:])
