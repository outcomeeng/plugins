"""Changed-path selection for the local validation gate."""

from __future__ import annotations

import fnmatch
import json
import importlib.util
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Final, Protocol, TextIO, cast

from outcomeeng.validation._engine import run_check, run_recipe
from outcomeeng.validation._git import GitCommandResult, GitRunner, run_git_command
from outcomeeng.validation._model import ProcessSpawner, Recipe, Step
from outcomeeng.validation._spawner import run_captured
from outcomeeng.validation._steps import (
    ACTIONLINT_ARGV,
    CHECK_RECIPES,
    EXECUTION_LEVEL_L2,
    LOCAL_PYTEST_ARGV,
    LOCAL_TEST_RECIPE,
    EVAL_LINKS_ARGV,
    EVAL_PROMPTS_ARGV,
    FMT_CHECK_ARGV,
    INSTRUCTION_BLOCK_ARGV,
    MYPY_ARGV,
    L3_LEVEL,
    PREFLIGHT_STEPS,
    PYRIGHT_ARGV,
    PYTEST_ARGV,
    RECIPE_CHECK,
    RUFF_CHECK_ARGV,
    RUFF_FORMAT_ARGV,
    SHELLCHECK_ARGV,
    SPX_MARKDOWN_ARGV,
    TEST_RECIPE,
    VALIDATION_RECIPE,
    VALIDATION_STEPS,
    is_l3_test,
    test_file_level,
)
from outcomeeng.validation.infrastructure_index import (
    FIRST_PARTY_PACKAGES,
    PRODUCT_TREE_ROOT,
    PYTHON_SUFFIX,
    TEST_INFRASTRUCTURE_PACKAGE,
    InfrastructureIndex,
    InfrastructureReach,
    executed_test_paths,
    first_party_package,
    index_first_party,
    node_for_test_path,
)
from outcomeeng.validation.result_reuse import (
    CurrentInputs,
    ResultStore,
    Reuse,
    content_hash,
    path_set_hash,
    record_key_prefix,
    recorded_environment,
    reusable_record,
)
from outcomeeng.validation.result_store import DirectoryStoreFiles, repository_facts

RECIPE_CHECK_FULL: Final = "check-full"
DEFAULT_BASE_REF: Final = "origin/main"
CHANGESET_SCOPE_SCRIPT: Final = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "plugins"
    / "product-tree"
    / "skills"
    / "scope-changeset"
    / "scripts"
    / "changeset_scope.py"
)
SELECTED_CHECK_PLAN_HEADER: Final = "━━━ Selected check plan ━━━"
NO_CHANGED_PATHS_REASON: Final = "no changed paths"
GIT_DISCOVERY_FAILURE_EXIT_CODE: Final = 1
GIT_DISCOVERY_ERROR_PREFIX: Final = "error: selected gate git discovery failed"
GIT_DISCOVERY_STDOUT_LABEL: Final = "git stdout"
GIT_DISCOVERY_STDERR_LABEL: Final = "git stderr"
FULL_GATE_REASON: Final = "full gate surface changed"
PYTHON_REASON: Final = "python source or test path changed"
MARKDOWN_REASON: Final = "markdown or spec path changed"
WORKFLOW_REASON: Final = "workflow or shell surface changed"
SKILL_REASON: Final = "plugin skill, shared fragment, or generated runtime changed"
INSTRUCTION_BLOCK_REASON: Final = "managed instruction-block source changed"
EVAL_REASON: Final = "eval definition or producer changed"
EVIDENCE_LINK_REASON: Final = "product-tree evidence link surface changed"
L1_TESTS_REASON: Final = "every l1 test file"
TOUCHED_L2_REASON: Final = "l2 test files of touched Nodes"
FULL_CHECK_REASON: Final = "explicit full gate"
# The pytest plugin every `check` pytest step loads to record each test
# file's run; `check-full` loads none, so it reads and writes no record.
RESULT_PLUGIN_MODULE: Final = "outcomeeng.validation.result_plugin"
RESULT_PLUGIN_ARGV: Final = ("-p", RESULT_PLUGIN_MODULE)
CHECK_PYTEST_ARGV: Final = (*LOCAL_PYTEST_ARGV, *RESULT_PLUGIN_ARGV)
PYTEST_IGNORE_OPTION: Final = "--ignore"
REUSED_LABEL: Final = "reused"
TOUCHED_L2_LABEL: Final = "l2"
# The interpreter that runs the pytest step reports the version and the
# environment a record holds; the gate itself may run under another
# interpreter, and the command that starts pytest changes the environment.
INTERPRETER_VERSION_ARGV: Final = (
    *PYTEST_ARGV[: PYTEST_ARGV.index("-m")],
    "-c",
    "import json, os, sys; "
    "sys.stdout.write(json.dumps({'version': sys.version, 'environ': dict(os.environ)}))",
)
INTERPRETER_VERSION_TIMEOUT_SECONDS: Final = 60
# A Node directory carries an Index, a slug, and a kind suffix; the 3.x kinds
# `.enabler` and `.outcome` count as output Nodes while the tree migrates.
NODE_KINDS: Final = (
    "product",
    "substrate",
    "capability",
    "domain",
    "interface",
    "surface",
    "variant",
    "enabler",
    "outcome",
)
NODE_DIRECTORY_PATTERN: Final = re.compile(
    rf"^\d+(?:\.\d+)?-[^/]+\.(?:{'|'.join(NODE_KINDS)})$"
)
DECISION_RECORD_PATTERN: Final = re.compile(r"^(\d+(?:\.\d+)?)-[^/]+\.(?:adr|pdr)\.md$")
INDEX_PATTERN: Final = re.compile(r"^(\d+(?:\.\d+)?)-")
# The L3 tests are every test whose file name carries the `l3` execution
# level. The pytest argv every plan carries skips them in each directory it
# collects, and the plan names that skip before any step runs.
L3_SKIPPED_REASON: Final = (
    f"L3 tests skipped in directory collection: {L3_LEVEL} tests run through "
    "`just test-l3`, and a directly "
    "named file still runs"
)
# The full gate runs in CI from a merge-commit checkout that carries no
# `origin/HEAD`; its first parent is the base tip there and the previous commit
# on a default-branch push. The plan names the base it used, so a run that fell
# back to the first parent says so before any step runs.
FIRST_PARENT_BASE_REF: Final = "HEAD^"
CHANGESET_BASE_LABEL: Final = "changeset base"
FIRST_PARENT_BASE_NOTE: Final = "first parent; no remote default branch is configured"
PLAN_LINE_INDENT: Final = "  "
# One pytest step can carry paths selected for different reasons; its label
# names every reason that contributed a path.
REASON_SEPARATOR: Final = "; "
ROOT_README_PATH: Final = "README.md"
SPX_CONFIG_PATH: Final = "spx.config.yaml"
# Exact-match selection targets, named so a consumer imports the value rather
# than recopying the path.
CHECK_WORKFLOW_PATH: Final = ".github/workflows/check.yml"
PYPROJECT_PATH: Final = "pyproject.toml"
INSTRUCTION_BLOCK_SOURCE_PATH: Final = "src/plugins/product-tree/skills/update-instruction-block/templates/instruction-block.md"
SKILL_STEP_LABELS: Final = (
    "build-skills",
    "dist-diff",
    "manifests",
    "skills",
    "skill-injection",
    "reference-portability",
    "runtime-token",
    "scratch-paths",
    "grant-locality",
    "hook-safety",
    "foundation-manifest",
    "docs-check",
)

FULL_GATE_PATTERNS: Final = (
    CHECK_WORKFLOW_PATH,
    PYPROJECT_PATH,
    "uv.lock",
    "justfile",
    "Justfile",
    "outcomeeng/catalog/**",
    "outcomeeng/distribution/**",
    "outcomeeng/validation/**",
    "outcomeeng_evals/**",
)
# A test-infrastructure change reaches only the tests that import it, so its
# gate steps come from the static import index rather than a path pattern.
TEST_INFRASTRUCTURE_PATTERNS: Final = (f"{TEST_INFRASTRUCTURE_PACKAGE}/**",)
PYTHON_FORMAT_LINT_PATTERNS: Final = (
    "outcomeeng/**",
    "outcomeeng_testing/**",
    "outcomeeng_evals/**",
    "src/plugins/**/*.py",
    "src/templates/**/*.py",
    "spx/**/tests/test_*.py",
)
PYTHON_TYPECHECK_PATTERNS: Final = (
    "outcomeeng/**",
    "outcomeeng_testing/**",
    "outcomeeng_evals/**",
    "spx/**/tests/test_*.py",
)
PYTHON_ASSERTION_TEST_PATTERNS: Final = ("spx/**/tests/test_*.py",)
MARKDOWN_PATTERNS: Final = (
    ROOT_README_PATH,
    SPX_CONFIG_PATH,
    "*.md",
    "spx/**",
    "src/plugins/**/*.md",
)
WORKFLOW_PATTERNS: Final = (
    ".github/workflows/**",
    "**/*.sh",
)
SKILL_PATTERNS: Final = (
    "src/plugins/**",
    "src/_shared/**",
    "src/templates/**",
    "dist/claude/**",
    "dist/codex/**",
    ".claude-plugin/**",
    ".agents/plugins/**",
)
# A producer-coupled prompt is derived from a producer the eval names under
# `src/plugins/`. The producer set is per-eval, not statically known here, so
# the whole authored plugin tree is the pattern: selecting the prompt check for
# an unrelated plugin edit costs one fast command, while missing a real producer
# edit would ship a stale prompt.
EVAL_PROMPT_PATTERNS: Final = (
    "spx/**/evals/**",
    "src/plugins/**",
)
# A `[test]` or `[eval]` link lives only in spec markdown, and its target is a
# file under the same node, so any changed product-tree path can dangle one.
EVIDENCE_LINK_PATTERNS: Final = ("spx/**",)
INSTRUCTION_BLOCK_PATTERNS: Final = (
    "AGENTS.md",
    "CLAUDE.md",
    INSTRUCTION_BLOCK_SOURCE_PATH,
    "src/plugins/product-tree/skills/update-instruction-block/**",
    "dist/claude/product-tree/skills/update-instruction-block/templates/instruction-block.md",
    "dist/codex/product-tree/skills/update-instruction-block/templates/instruction-block.md",
    "outcomeeng/distribution/instruction_block.py",
)


class PathCategory(StrEnum):
    """Every changed-path category the selector classifies a path into."""

    FULL_GATE = "full-gate"
    TEST_INFRASTRUCTURE = "test-infrastructure"
    PYTHON_FORMAT_LINT = "python-format-lint"
    PYTHON_TYPECHECK = "python-typecheck"
    PYTHON_ASSERTION_TEST = "python-assertion-test"
    MARKDOWN = "markdown"
    WORKFLOW = "workflow"
    SKILL = "skill"
    INSTRUCTION_BLOCK = "instruction-block"
    EVAL_PROMPT = "eval-prompt"
    EVIDENCE_LINK = "evidence-link"


# The planner classifies every changed path through this registry alone, so a
# category exists for selection exactly when it has an entry here.
PATH_CATEGORY_PATTERNS: Final[Mapping[PathCategory, tuple[str, ...]]] = (
    MappingProxyType(
        {
            PathCategory.FULL_GATE: FULL_GATE_PATTERNS,
            PathCategory.TEST_INFRASTRUCTURE: TEST_INFRASTRUCTURE_PATTERNS,
            PathCategory.PYTHON_FORMAT_LINT: PYTHON_FORMAT_LINT_PATTERNS,
            PathCategory.PYTHON_TYPECHECK: PYTHON_TYPECHECK_PATTERNS,
            PathCategory.PYTHON_ASSERTION_TEST: PYTHON_ASSERTION_TEST_PATTERNS,
            PathCategory.MARKDOWN: MARKDOWN_PATTERNS,
            PathCategory.WORKFLOW: WORKFLOW_PATTERNS,
            PathCategory.SKILL: SKILL_PATTERNS,
            PathCategory.INSTRUCTION_BLOCK: INSTRUCTION_BLOCK_PATTERNS,
            PathCategory.EVAL_PROMPT: EVAL_PROMPT_PATTERNS,
            PathCategory.EVIDENCE_LINK: EVIDENCE_LINK_PATTERNS,
        }
    )
)


@dataclass(frozen=True)
class ValidationLane:
    """The validation steps one path category selects and the reason it gives."""

    argvs: tuple[tuple[str, ...], ...]
    reason: str


SKILL_LANE_ARGVS: Final = tuple(
    step.argv for step in VALIDATION_STEPS if step.label in SKILL_STEP_LABELS
)
# The validation steps each lane-bearing category selects. The full-gate,
# test-infrastructure, and assertion-test categories select no validation lane
# of their own: they decide the full surface or the pytest step instead.
VALIDATION_LANES: Final[Mapping[PathCategory, ValidationLane]] = MappingProxyType(
    {
        PathCategory.MARKDOWN: ValidationLane(
            argvs=(FMT_CHECK_ARGV, SPX_MARKDOWN_ARGV), reason=MARKDOWN_REASON
        ),
        PathCategory.WORKFLOW: ValidationLane(
            argvs=(ACTIONLINT_ARGV, SHELLCHECK_ARGV),
            reason=WORKFLOW_REASON,
        ),
        PathCategory.PYTHON_FORMAT_LINT: ValidationLane(
            argvs=(RUFF_FORMAT_ARGV, RUFF_CHECK_ARGV), reason=PYTHON_REASON
        ),
        PathCategory.PYTHON_TYPECHECK: ValidationLane(
            argvs=(MYPY_ARGV, PYRIGHT_ARGV), reason=PYTHON_REASON
        ),
        PathCategory.SKILL: ValidationLane(argvs=SKILL_LANE_ARGVS, reason=SKILL_REASON),
        PathCategory.INSTRUCTION_BLOCK: ValidationLane(
            argvs=(INSTRUCTION_BLOCK_ARGV,), reason=INSTRUCTION_BLOCK_REASON
        ),
        PathCategory.EVAL_PROMPT: ValidationLane(
            argvs=(EVAL_PROMPTS_ARGV,), reason=EVAL_REASON
        ),
        PathCategory.EVIDENCE_LINK: ValidationLane(
            argvs=(EVAL_LINKS_ARGV,), reason=EVIDENCE_LINK_REASON
        ),
    }
)

GIT_DIFF_BRANCH_ARGV_PREFIX: Final = (
    "git",
    "diff",
    "--name-status",
    "--diff-filter=ACDMRT",
)
GIT_DIFF_STAGED_ARGV: Final = (
    "git",
    "diff",
    "--cached",
    "--name-status",
    "--diff-filter=ACDMRT",
)
GIT_DIFF_UNSTAGED_ARGV: Final = (
    "git",
    "diff",
    "--name-status",
    "--diff-filter=ACDMRT",
)
GIT_LS_UNTRACKED_ARGV: Final = ("git", "ls-files", "--others", "--exclude-standard")
DELETED_GIT_STATUS_PREFIX: Final = "D"
RENAMED_GIT_STATUS_PREFIX: Final = "R"
COPIED_GIT_STATUS_PREFIX: Final = "C"


@dataclass(frozen=True)
class SelectedGateStep:
    """One selected gate step and the reason it is present."""

    step: Step
    reason: str


@dataclass(frozen=True)
class L2Touch:
    """One `l2` test file the plan runs, its Node, and the changed path that touched it."""

    test_file: str
    node: str
    changed_path: str


@dataclass(frozen=True)
class SelectedGatePlan:
    """A concrete local gate plan."""

    changed_paths: tuple[str, ...]
    selected_steps: tuple[SelectedGateStep, ...]
    full_gate: bool
    reused: tuple[Reuse, ...] = ()
    l2_touches: tuple[L2Touch, ...] = ()

    @property
    def steps(self) -> tuple[Step, ...]:
        return tuple(item.step for item in self.selected_steps)


class ReuseLookup(Protocol):
    """Return the reuse of a test file's recorded result, or None when it runs."""

    def __call__(self, test_file: str, /) -> Reuse | None: ...


def _no_reuse(test_file: str, /) -> Reuse | None:
    return None


@dataclass(frozen=True)
class ChangedPath:
    """One changed path with its git status preserved."""

    path: str
    status: str


class GitDiscoveryError(RuntimeError):
    """A git path-discovery command failed before the gate could select steps."""

    def __init__(self, command: Sequence[str], result: GitCommandResult) -> None:
        self.command: tuple[str, ...] = tuple(command)
        self.returncode = result.returncode
        self.stdout = result.stdout
        self.stderr = result.stderr
        super().__init__(self.message)

    @property
    def command_text(self) -> str:
        return " ".join(self.command)

    @property
    def message(self) -> str:
        base_message = (
            f"{GIT_DISCOVERY_ERROR_PREFIX}: {self.command_text} "
            f"exited {self.returncode}"
        )
        diagnostic = self.diagnostic_text
        if not diagnostic:
            return base_message
        return f"{base_message}: {diagnostic}"

    @property
    def diagnostic_text(self) -> str:
        return "\n".join(
            output for output in (self.stdout.strip(), self.stderr.strip()) if output
        )


class BaseRefDiscoveryError(RuntimeError):
    """The selected gate cannot resolve the remote default branch."""


class InfrastructureIndexRequired(ValueError):
    """A first-party module changed but no static import index was supplied."""

    def __init__(self, paths: Sequence[str]) -> None:
        self.paths: tuple[str, ...] = tuple(paths)
        super().__init__(
            "first-party module paths need a static import index: "
            + ", ".join(self.paths)
        )


class ChangesetScopeModule(Protocol):
    """Typed subset of the canonical changeset-scope helper."""

    BaseRefNotConfiguredError: type[RuntimeError]

    def detect_base_ref(self, repo: Path) -> str: ...

    def remote_tracking_ref(self, base_ref: str) -> str: ...


class BaseRefResolver(Protocol):
    """Resolve the remote-tracking base ref for selected-gate path discovery."""

    def __call__(self, repo: Path, /) -> str: ...


def collect_changed_paths(
    repo: Path,
    *,
    base_ref: str | None = None,
    base_ref_resolver: BaseRefResolver | None = None,
    runner: GitRunner = run_git_command,
) -> tuple[str, ...]:
    """Return branch, staged, unstaged, and untracked paths for local gate selection."""

    entries = collect_changed_path_entries(
        repo,
        base_ref=base_ref,
        base_ref_resolver=base_ref_resolver,
        runner=runner,
    )
    return tuple(sorted({entry.path for entry in entries}))


def deleted_paths_after_status_resolution(
    entries: Sequence[ChangedPath],
    *,
    repo: Path | None = None,
) -> tuple[str, ...]:
    """Return paths with any deletion status in the gathered entry set."""

    statuses_by_path: dict[str, set[str]] = {}
    for entry in entries:
        statuses_by_path.setdefault(entry.path, set()).add(entry.status)
    return tuple(
        sorted(
            path
            for path, statuses in statuses_by_path.items()
            if any(status.startswith(DELETED_GIT_STATUS_PREFIX) for status in statuses)
            and (repo is None or not (repo / path).exists())
        )
    )


def collect_changed_path_entries(
    repo: Path,
    *,
    base_ref: str | None = None,
    base_ref_resolver: BaseRefResolver | None = None,
    runner: GitRunner = run_git_command,
) -> tuple[ChangedPath, ...]:
    """Return branch, staged, unstaged, and untracked paths with git status."""

    resolver = base_ref_resolver or resolve_default_base_ref
    resolved_base_ref = base_ref if base_ref is not None else resolver(repo)
    commands = (
        (*GIT_DIFF_BRANCH_ARGV_PREFIX, f"{resolved_base_ref}...HEAD"),
        GIT_DIFF_STAGED_ARGV,
        GIT_DIFF_UNSTAGED_ARGV,
        GIT_LS_UNTRACKED_ARGV,
    )
    entries: set[ChangedPath] = set()
    for command in commands:
        completed = runner(command, repo)
        if completed.returncode != 0:
            raise GitDiscoveryError(command, completed)
        entries.update(_changed_path_entries_from_output(command, completed.stdout))
    return tuple(sorted(entries, key=lambda entry: (entry.path, entry.status)))


def build_selected_gate_plan(
    changed_paths: tuple[str, ...],
    *,
    deleted_paths: tuple[str, ...] = (),
    test_infrastructure: InfrastructureIndex | None = None,
    test_files: Sequence[str] = (),
    reuse: ReuseLookup = _no_reuse,
) -> SelectedGatePlan:
    """Build the selected local gate plan for changed paths.

    ``test_files`` lists the executed test files of the Product Tree; a
    changed test file that still exists counts among them. The pytest step
    targets every `l1` file and the `l2` files of each touched Node, less
    each file whose recorded result ``reuse`` reuses. ``test_infrastructure``
    is required whenever a changed module of a first-party package lies
    outside the full-gate surface; its reach decides which Nodes it touches.
    """

    normalized = tuple(sorted(set(changed_paths)))
    if not normalized:
        return SelectedGatePlan(changed_paths=(), selected_steps=(), full_gate=False)

    deleted_path_set = set(deleted_paths)
    inventory = tuple(
        sorted(
            {
                path
                for path in (
                    *test_files,
                    *(p for p in normalized if _is_python_assertion_test(p)),
                )
                if path not in deleted_path_set and not is_l3_test(path)
            }
        )
    )
    # A test file whose name carries no level runs with the `l1` files, so no
    # executed test escapes the local gate by its name.
    l1_files = tuple(
        path for path in inventory if test_file_level(path) != EXECUTION_LEVEL_L2
    )
    l2_files = tuple(
        path for path in inventory if test_file_level(path) == EXECUTION_LEVEL_L2
    )
    touches = touched_l2_files(
        normalized, l2_files=l2_files, test_infrastructure=test_infrastructure
    )

    categories = changed_path_categories(normalized)
    if PathCategory.FULL_GATE in categories:
        return _full_surface_plan(
            normalized,
            reason=FULL_GATE_REASON,
            test_files=inventory,
            touches=touches,
            reuse=reuse,
        )

    reasons: dict[tuple[str, ...], str] = {}
    for category, lane in VALIDATION_LANES.items():
        if category in categories:
            for argv in lane.argvs:
                reasons[argv] = lane.reason
    selected_argvs = set(reasons)

    selected_steps = [
        SelectedGateStep(step=step, reason=reasons[step.argv])
        for step in VALIDATION_STEPS
        if step.argv in selected_argvs
    ]
    reused, l1_targets = _partition_reused(l1_files, reuse)
    reused_l2, l2_targets = _partition_reused(
        tuple(touch.test_file for touch in touches), reuse
    )
    test_paths = tuple(sorted({*l1_targets, *l2_targets}))
    if test_paths:
        test_reasons = (
            *((L1_TESTS_REASON,) if l1_targets else ()),
            *((TOUCHED_L2_REASON,) if l2_targets else ()),
        )
        selected_steps.append(
            SelectedGateStep(
                step=Step(
                    label=TEST_RECIPE.steps[0].label,
                    argv=(*CHECK_PYTEST_ARGV, *test_paths),
                ),
                reason=REASON_SEPARATOR.join(test_reasons),
            )
        )
    return SelectedGatePlan(
        changed_paths=normalized,
        selected_steps=tuple(selected_steps),
        full_gate=False,
        reused=tuple(sorted((*reused, *reused_l2), key=lambda item: item.test_file)),
        l2_touches=tuple(touch for touch in touches if touch.test_file in l2_targets),
    )


def _partition_reused(
    test_files: Sequence[str], reuse: ReuseLookup
) -> tuple[tuple[Reuse, ...], tuple[str, ...]]:
    reused: list[Reuse] = []
    targets: list[str] = []
    for test_file in test_files:
        found = reuse(test_file)
        if found is None:
            targets.append(test_file)
        else:
            reused.append(found)
    return tuple(reused), tuple(targets)


def node_directory(path: str) -> str:
    """Return the deepest Node directory holding ``path``, or `spx` for the root.

    ``path`` lies under `spx/`; a directory whose name carries an Index, a
    slug, and a Node kind is a Node directory.
    """

    parts = PurePosixPath(path).parts
    deepest = 1
    for position in range(1, len(parts) - 1):
        if NODE_DIRECTORY_PATTERN.match(parts[position]):
            deepest = position + 1
        else:
            break
    return "/".join(parts[:deepest])


def _within(node: str, directory: str) -> bool:
    return directory == "" or node == directory or node.startswith(f"{directory}/")


def _sibling_index(name: str) -> float | None:
    match = INDEX_PATTERN.match(name)
    return float(match.group(1)) if match else None


def governed_by_decision_record(path: str, node: str) -> bool:
    """Return whether the Decision Record at ``path`` governs ``node``.

    A Decision Record governs each sibling Node at a higher Index in its
    Index space, with every descendant of those siblings.
    """

    record = PurePosixPath(path)
    match = DECISION_RECORD_PATTERN.match(record.name)
    if match is None:
        return False
    directory = record.parent.as_posix()
    if not node.startswith(f"{directory}/"):
        return False
    sibling = node[len(directory) + 1 :].split("/", 1)[0]
    if not NODE_DIRECTORY_PATTERN.match(sibling):
        return False
    sibling_index = _sibling_index(sibling)
    return sibling_index is not None and sibling_index > float(match.group(1))


def touched_l2_files(
    changed_paths: Sequence[str],
    *,
    l2_files: Sequence[str],
    test_infrastructure: InfrastructureIndex | None,
) -> tuple[L2Touch, ...]:
    """Return each `l2` file a changed path touches, with that path.

    A changed path under `spx/` touches the deepest Node holding it and each
    descendant; a changed Decision Record touches each Node it governs. A
    changed module of a first-party package outside the full-gate surface
    touches each Node whose executed tests, or whose `conftest.py`, import
    it by the static import index. Every other changed path touches every
    Node that holds an `l2` file.
    """

    module_paths = tuple(path for path in changed_paths if is_indexed_module(path))
    if module_paths and test_infrastructure is None:
        raise InfrastructureIndexRequired(module_paths)
    touched: dict[str, str] = {}

    def touch(test_file: str, changed_path: str) -> None:
        touched.setdefault(test_file, changed_path)

    for changed_path in changed_paths:
        if changed_path.startswith(f"{PRODUCT_TREE_ROOT}/"):
            holder = node_directory(changed_path)
            for test_file in l2_files:
                node = node_for_test_path(test_file)
                if _within(node, holder) or governed_by_decision_record(
                    changed_path, node
                ):
                    touch(test_file, changed_path)
            continue
        if changed_path in module_paths and test_infrastructure is not None:
            report = test_infrastructure.reach(changed_path)
            if report.kind is not InfrastructureReach.UNTRACEABLE:
                for test_file in l2_files:
                    node = node_for_test_path(test_file)
                    if node in report.nodes or any(
                        _within(test_file, directory)
                        for directory in report.conftest_directories
                    ):
                        touch(test_file, changed_path)
                continue
        for test_file in l2_files:
            touch(test_file, changed_path)
    return tuple(
        L2Touch(
            test_file=test_file,
            node=node_for_test_path(test_file),
            changed_path=touched[test_file],
        )
        for test_file in l2_files
        if test_file in touched
    )


def is_indexed_module(path: str) -> bool:
    """Return whether ``path`` is a first-party module the import index decides."""

    return (
        path.endswith(PYTHON_SUFFIX)
        and first_party_package(path, packages=FIRST_PARTY_PACKAGES) is not None
        and not _matches_any((path,), PATH_CATEGORY_PATTERNS[PathCategory.FULL_GATE])
    )


def build_full_gate_plan(changed_paths: tuple[str, ...]) -> SelectedGatePlan:
    """Build the explicit full gate plan for changed paths.

    The plan carries the complete validation-plus-test recipe set; its pytest
    steps exclude the L3 tests whatever the changed paths are.
    """

    normalized = tuple(sorted(set(changed_paths)))
    return SelectedGatePlan(
        changed_paths=normalized,
        selected_steps=tuple(
            SelectedGateStep(step=step, reason=FULL_CHECK_REASON)
            for recipe in CHECK_RECIPES
            for step in recipe.steps
        ),
        full_gate=True,
    )


def changed_path_categories(paths: Sequence[str]) -> frozenset[PathCategory]:
    """Return every category in which at least one of ``paths`` lies."""

    candidates = tuple(paths)
    return frozenset(
        category
        for category, patterns in PATH_CATEGORY_PATTERNS.items()
        if _matches_any(candidates, patterns)
    )


def _full_surface_plan(
    changed_paths: tuple[str, ...],
    *,
    reason: str,
    test_files: Sequence[str],
    touches: Sequence[L2Touch],
    reuse: ReuseLookup,
) -> SelectedGatePlan:
    """Plan every validation step and a pytest step over the whole suite.

    The pytest step collects every test directory, which runs every `l1`
    file and the `l2` files every Node holds, and ignores each file whose
    recorded result ``reuse`` reuses.
    """

    reused, _ = _partition_reused(test_files, reuse)
    ignored = tuple(
        f"{PYTEST_IGNORE_OPTION}={item.test_file}"
        for item in sorted(reused, key=lambda item: item.test_file)
    )
    reused_files = {item.test_file for item in reused}
    pytest_step = Step(
        label=TEST_RECIPE.steps[0].label, argv=(*CHECK_PYTEST_ARGV, *ignored)
    )
    return SelectedGatePlan(
        changed_paths=changed_paths,
        selected_steps=(
            *(SelectedGateStep(step=step, reason=reason) for step in VALIDATION_STEPS),
            SelectedGateStep(step=pytest_step, reason=reason),
        ),
        full_gate=True,
        reused=tuple(sorted(reused, key=lambda item: item.test_file)),
        l2_touches=tuple(
            touch for touch in touches if touch.test_file not in reused_files
        ),
    )


def full_surface_recipes(plan: SelectedGatePlan) -> tuple[Recipe, ...]:
    """Return the validation and test recipes a full-surface `check` plan runs."""

    test_steps = tuple(
        step for step in plan.steps if step.argv[: len(PYTEST_ARGV)] == PYTEST_ARGV
    )
    return (
        VALIDATION_RECIPE,
        Recipe(
            name=LOCAL_TEST_RECIPE.name,
            verification_type=LOCAL_TEST_RECIPE.verification_type,
            purpose=LOCAL_TEST_RECIPE.purpose,
            preflight_steps=LOCAL_TEST_RECIPE.preflight_steps,
            steps=test_steps,
        ),
    )


def run_selected_check(
    *,
    spawner: ProcessSpawner,
    sink: TextIO,
    repo: Path,
    base_ref: str | None = None,
    runner: GitRunner = run_git_command,
    reuse_lookup: Callable[[Path], ReuseLookup] | None = None,
) -> int:
    """Run the selected local check through the recipe orchestrator.

    ``reuse_lookup`` builds the reuse decision of each test file from the
    repository; it defaults to the result store of the worktree pool.
    """

    try:
        changed_path_entries = collect_changed_path_entries(
            repo,
            base_ref=base_ref,
            runner=runner,
        )
    except GitDiscoveryError as exc:
        _write_git_discovery_error(sink, exc)
        return GIT_DISCOVERY_FAILURE_EXIT_CODE
    except BaseRefDiscoveryError as exc:
        sink.write(f"{GIT_DISCOVERY_ERROR_PREFIX}: {exc}\n")
        sink.flush()
        return GIT_DISCOVERY_FAILURE_EXIT_CODE
    changed_paths = tuple(entry.path for entry in changed_path_entries)
    plan = build_selected_gate_plan(
        changed_paths,
        deleted_paths=deleted_paths_after_status_resolution(
            changed_path_entries,
            repo=repo,
        ),
        test_infrastructure=(
            index_first_party(repo)
            if any(is_indexed_module(path) for path in changed_paths)
            else None
        ),
        test_files=executed_test_paths(repo) if changed_paths else (),
        reuse=(
            (reuse_lookup or store_reuse_lookup)(repo) if changed_paths else _no_reuse
        ),
    )
    _write_plan(sink, plan)
    if plan.full_gate:
        return run_check(spawner=spawner, sink=sink, recipes=full_surface_recipes(plan))
    return run_recipe(
        spawner=spawner,
        sink=sink,
        recipe=Recipe(
            name=RECIPE_CHECK,
            verification_type=None,
            purpose=None,
            preflight_steps=PREFLIGHT_STEPS,
            steps=plan.steps,
        ),
    )


def run_full_check(
    *,
    spawner: ProcessSpawner,
    sink: TextIO,
    repo: Path,
    base_ref: str | None = None,
    runner: GitRunner = run_git_command,
) -> int:
    """Run the explicit full gate, which excludes the L3 tests."""

    resolved_base_ref = (
        base_ref if base_ref is not None else resolve_full_gate_base_ref(repo)
    )
    try:
        changed_paths = collect_changed_paths(
            repo,
            base_ref=resolved_base_ref,
            runner=runner,
        )
    except GitDiscoveryError as exc:
        _write_git_discovery_error(sink, exc)
        return GIT_DISCOVERY_FAILURE_EXIT_CODE
    plan = build_full_gate_plan(changed_paths)
    _write_plan(sink, plan, changeset_base=resolved_base_ref)
    return run_check(spawner=spawner, sink=sink, recipes=CHECK_RECIPES)


def store_reuse_lookup(
    repo: Path,
    *,
    runner: GitRunner = run_git_command,
    interpreter_facts: Callable[[Path], PytestInterpreter | None] | None = None,
) -> ReuseLookup:
    """Return the reuse decision over the worktree pool's result store.

    Outside Git, or when the pytest interpreter reports no version and
    environment, nothing is reused.
    """

    facts = repository_facts(repo, runner=runner)
    if facts is None:
        return _no_reuse
    interpreter = (interpreter_facts or pytest_interpreter)(repo)
    if interpreter is None:
        return _no_reuse
    names = tuple(DirectoryStoreFiles(facts.store_directory).names())
    store = ResultStore(
        files=_ListedStoreFiles(DirectoryStoreFiles(facts.store_directory), names),
        temporary_name=lambda: "",
    )
    hashes: dict[str, str] = {}

    def file_hash(path: str) -> str:
        if path not in hashes:
            try:
                content: bytes | None = (repo / path).read_bytes()
            except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
                content = None
            hashes[path] = content_hash(content)
        return hashes[path]

    current = CurrentInputs(
        interpreter=interpreter.version,
        path_set=path_set_hash(facts.path_set_listing),
        environment=recorded_environment(interpreter.environ),
        file_hash=file_hash,
    )

    def lookup(test_file: str, /) -> Reuse | None:
        prefix = record_key_prefix(test_file)
        if not any(name.startswith(prefix) for name in names):
            return None
        return reusable_record(store.records(test_file), current)

    return lookup


@dataclass(frozen=True)
class _ListedStoreFiles:
    """Store files whose listing was taken once for one plan."""

    files: DirectoryStoreFiles
    listed: tuple[str, ...]

    def names(self) -> tuple[str, ...]:
        return self.listed

    def read_text(self, name: str) -> str | None:
        return self.files.read_text(name)

    def write_text(self, name: str, text: str) -> None:
        self.files.write_text(name, text)

    def replace(self, source: str, target: str) -> None:
        self.files.replace(source, target)


@dataclass(frozen=True)
class PytestInterpreter:
    """The version and environment of the interpreter the pytest step runs under."""

    version: str
    environ: Mapping[str, str]


def parse_pytest_interpreter(output: str) -> PytestInterpreter | None:
    """Parse the probe's report, or return None for output it does not hold."""

    try:
        data = json.loads(output)
        version = data["version"]
        environ = data["environ"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(version, str) or not isinstance(environ, dict):
        return None
    return PytestInterpreter(
        version=version,
        environ={str(key): str(value) for key, value in environ.items()},
    )


def pytest_interpreter(repo: Path) -> PytestInterpreter | None:
    """Return the version and environment the pytest step's interpreter sees."""

    try:
        completed = run_captured(
            INTERPRETER_VERSION_ARGV,
            cwd=repo,
            timeout_seconds=INTERPRETER_VERSION_TIMEOUT_SECONDS,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return parse_pytest_interpreter(completed.stdout)


def resolve_full_gate_base_ref(repo: Path) -> str:
    """Return the default base ref, or the first parent where none is configured."""

    try:
        return resolve_default_base_ref(repo)
    except BaseRefDiscoveryError:
        return FIRST_PARENT_BASE_REF


def resolve_default_base_ref(repo: Path) -> str:
    """Return the canonical remote-tracking base ref for this repository."""

    changeset_scope = _load_changeset_scope()
    try:
        bare_base = changeset_scope.detect_base_ref(repo)
    except changeset_scope.BaseRefNotConfiguredError as exc:
        raise BaseRefDiscoveryError(str(exc)) from exc
    return changeset_scope.remote_tracking_ref(bare_base)


def _load_changeset_scope() -> ChangesetScopeModule:
    cached = sys.modules.get("changeset_scope")
    if cached is not None:
        return cast("ChangesetScopeModule", cached)
    spec = importlib.util.spec_from_file_location(
        "changeset_scope", CHANGESET_SCOPE_SCRIPT
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load changeset_scope from {CHANGESET_SCOPE_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["changeset_scope"] = module
    spec.loader.exec_module(module)
    return cast("ChangesetScopeModule", module)


def render_plan(plan: SelectedGatePlan, *, changeset_base: str | None = None) -> str:
    """Return the plan text the gate prints before it runs any step.

    ``changeset_base`` names the ref the changed paths were discovered
    against; a first-parent fallback carries a note saying why.
    """

    lines = [SELECTED_CHECK_PLAN_HEADER]
    if changeset_base is not None:
        note = (
            f" ({FIRST_PARENT_BASE_NOTE})"
            if changeset_base == FIRST_PARENT_BASE_REF
            else ""
        )
        lines.append(
            f"{PLAN_LINE_INDENT}{CHANGESET_BASE_LABEL}: {changeset_base}{note}"
        )
    if not plan.changed_paths and not plan.full_gate:
        lines.append(f"No gate steps selected: {NO_CHANGED_PATHS_REASON}.")
        return "\n".join(lines) + "\n"
    lines.extend(
        f"{PLAN_LINE_INDENT}{item.step.label}: {item.reason}"
        for item in plan.selected_steps
    )
    lines.extend(
        f"{PLAN_LINE_INDENT}{TOUCHED_L2_LABEL} {touch.test_file}: Node {touch.node}, "
        f"touched by {touch.changed_path}"
        for touch in plan.l2_touches
    )
    lines.extend(
        f"{PLAN_LINE_INDENT}{REUSED_LABEL} {item.test_file}: recorded at "
        f"{item.recorded_at} on head {item.head}"
        for item in plan.reused
    )
    lines.append(f"{PLAN_LINE_INDENT}{L3_SKIPPED_REASON}")
    return "\n".join(lines) + "\n"


def _write_plan(
    sink: TextIO, plan: SelectedGatePlan, *, changeset_base: str | None = None
) -> None:
    sink.write(render_plan(plan, changeset_base=changeset_base))
    sink.flush()


def _write_git_discovery_error(sink: TextIO, exc: GitDiscoveryError) -> None:
    sink.write(f"{exc.message}\n")
    stdout = exc.stdout.strip()
    stderr = exc.stderr.strip()
    if stdout:
        sink.write(f"{GIT_DISCOVERY_STDOUT_LABEL}:\n{stdout}\n")
    if stderr:
        sink.write(f"{GIT_DISCOVERY_STDERR_LABEL}:\n{stderr}\n")
    sink.flush()


def _matches_any(paths: tuple[str, ...], patterns: tuple[str, ...]) -> bool:
    return any(
        fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in patterns
    )


def _is_python_assertion_test(path: str) -> bool:
    return _matches_any(
        (path,), PATH_CATEGORY_PATTERNS[PathCategory.PYTHON_ASSERTION_TEST]
    )


def _changed_path_entries_from_output(
    command: tuple[str, ...],
    output: str,
) -> tuple[ChangedPath, ...]:
    entries: list[ChangedPath] = []
    status_output = command != GIT_LS_UNTRACKED_ARGV
    for line in output.splitlines():
        if not line:
            continue
        if status_output:
            entries.extend(_parse_name_status_line(line))
        else:
            entries.append(ChangedPath(path=line, status="A"))
    return tuple(entries)


def _parse_name_status_line(line: str) -> tuple[ChangedPath, ...]:
    parts = line.split("\t")
    status = parts[0]
    if len(parts) < 2:
        return ()
    if status.startswith(RENAMED_GIT_STATUS_PREFIX):
        if len(parts) < 3:
            return ()
        return (
            ChangedPath(path=parts[1], status=DELETED_GIT_STATUS_PREFIX),
            ChangedPath(path=parts[2], status=status),
        )
    if status.startswith(COPIED_GIT_STATUS_PREFIX):
        if len(parts) < 3:
            return ()
        return (
            ChangedPath(path=parts[1], status=status),
            ChangedPath(path=parts[2], status=status),
        )
    return (ChangedPath(path=parts[1], status=status),)
