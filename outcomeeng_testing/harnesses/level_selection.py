"""In-memory trees, import indexes, records, and stores for level-selection evidence.

The harness composes test trees as path tuples, import indexes from source
text, and result records over an in-memory repository, so the linked tests
exercise level selection, the touch rules, and result reuse with no file,
directory, or process. The linked test owns every predicate.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from hypothesis import given, seed, settings

from outcomeeng.validation._steps import (
    EXECUTION_LEVEL_L1,
    EXECUTION_LEVEL_L2,
    L3_LEVEL,
)
from outcomeeng.validation.infrastructure_index import (
    FIRST_PARTY_PACKAGES,
    InfrastructureIndex,
    build_infrastructure_index,
)
from outcomeeng.validation.result_reuse import (
    OUTCOME_PASSED,
    CurrentInputs,
    RecordContext,
    ResultRecord,
    ResultStore,
    Reuse,
    TraceFrame,
    build_record,
    content_hash,
    path_set_hash,
    reusable_record,
)
from outcomeeng.validation.selected_gate import ReuseLookup
from outcomeeng_testing.generators.level_selection import (
    InputChange,
    input_changes,
    level_trees,
)
from outcomeeng_testing.harnesses.property_evidence import run_replayable_property
from outcomeeng_testing.hypothesis_profiles import profile_examples

REPOSITORY: Final = "/repository"
INTERPRETER_PREFIX: Final = "/interpreter"
CACHE_TAG: Final = "cpython-314"
INTERPRETER_VERSION: Final = "3.14.2 (main) [Clang]"
HEAD: Final = "0123456789abcdef0123456789abcdef01234567"
OTHER_HEAD: Final = "fedcba9876543210fedcba9876543210fedcba98"
RECORDED_AT: Final = "2026-11-28T12:00:00.000000+00:00"
LATER_RECORDED_AT: Final = "2026-11-28T13:00:00.000000+00:00"

NODE_ALPHA: Final = "spx/21-alpha.enabler"
NODE_ALPHA_CHILD: Final = f"{NODE_ALPHA}/31-child.enabler"
NODE_BETA: Final = "spx/32-beta.enabler"
TREE_NODES: Final = (NODE_ALPHA, NODE_ALPHA_CHILD, NODE_BETA)
TREE_LEVELS: Final = (EXECUTION_LEVEL_L1, EXECUTION_LEVEL_L2, L3_LEVEL)


def tree_test_path(node: str, level: str, name: str = "subject") -> str:
    """Return the path of one executed test file of ``node`` at ``level``."""

    return f"{node}/tests/test_{name}.compliance.{level}.py"


@dataclass(frozen=True)
class LevelTree:
    """Executed test files by Node and level."""

    files: Mapping[tuple[str, str], str]

    def at(self, node: str, level: str) -> str:
        return self.files[(node, level)]

    def level(self, level: str) -> frozenset[str]:
        return frozenset(path for (_, at), path in self.files.items() if at == level)

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(sorted(self.files.values()))


def level_tree(nodes: Iterable[str] = TREE_NODES) -> LevelTree:
    """Return a tree whose every Node holds one `l1`, one `l2`, and one `l3` file."""

    return LevelTree(
        files={
            (node, level): tree_test_path(node, level)
            for node in nodes
            for level in TREE_LEVELS
        }
    )


def import_index(
    *,
    test_imports: Mapping[str, Iterable[str]],
    module_imports: Mapping[str, Iterable[str]] | None = None,
) -> InfrastructureIndex:
    """Return the static import index of tests and modules that import modules."""

    modules: dict[str, str] = {
        module: "".join(f"import {imported}\n" for imported in imports)
        for module, imports in (module_imports or {}).items()
    }
    for imports in (*test_imports.values(), *(module_imports or {}).values()):
        for imported in imports:
            modules.setdefault(imported, "")
    for module in tuple(modules):
        parts = module.split(".")
        for end in range(1, len(parts)):
            modules.setdefault(".".join(parts[:end]), "")
    return build_infrastructure_index(
        packages=FIRST_PARTY_PACKAGES,
        module_sources=modules,
        test_sources={
            test: "".join(f"import {imported}\n" for imported in imports)
            for test, imports in test_imports.items()
        },
    )


def module_path(module: str) -> str:
    """Return the repository path of a first-party module."""

    return f"{module.replace('.', '/')}.py"


def reuse_of(
    reused: Iterable[str], *, head: str = HEAD, recorded_at: str = RECORDED_AT
) -> ReuseLookup:
    """Return a reuse decision that reuses exactly the files ``reused`` names."""

    files = frozenset(reused)

    def lookup(test_file: str, /) -> Reuse | None:
        if test_file not in files:
            return None
        return Reuse(test_file=test_file, head=head, recorded_at=recorded_at)

    return lookup


@dataclass
class MemoryRepository:
    """A repository's files as bytes, its listed paths, and its environment."""

    files: dict[str, bytes]
    environment: dict[str, str | None]
    interpreter: str = INTERPRETER_VERSION
    extra_listed: set[str] = field(default_factory=set)
    ignored: set[str] = field(default_factory=set)

    @property
    def listing(self) -> str:
        listed = {*self.files, *self.extra_listed} - self.ignored
        return "\0".join(sorted(listed)) + "\0"

    def context(self, *, head: str = HEAD) -> RecordContext:
        return RecordContext(
            repo=REPOSITORY,
            head=head,
            path_set_listing=self.listing,
            interpreter=self.interpreter,
            environment=dict(self.environment),
            exempt_prefixes=(INTERPRETER_PREFIX,),
            cache_tag=CACHE_TAG,
            read_file=self.files.get,
            is_directory=lambda relative: any(
                path.startswith(f"{relative}/") for path in self.files
            ),
            exists=lambda relative: (
                relative in self.files
                or any(path.startswith(f"{relative}/") for path in self.files)
            ),
            realpath=lambda path: path,
        )

    def current(self) -> CurrentInputs:
        return CurrentInputs(
            interpreter=self.interpreter,
            path_set=path_set_hash(self.listing),
            environment=dict(self.environment),
            file_hash=lambda path: content_hash(self.files.get(path)),
        )


def absolute(relative: str) -> str:
    """Return the absolute path of a repository-relative path."""

    return f"{REPOSITORY}/{relative}"


def sample_repository(test_file: str) -> MemoryRepository:
    """Return a repository holding ``test_file``, its inputs, and an environment."""

    return MemoryRepository(
        files={
            test_file: b"def test_case() -> None:\n    pass\n",
            "outcomeeng/subject.py": b"VALUE = 1\n",
            "spx/21-alpha.enabler/alpha.md": b"# Alpha\n",
            "uv.lock": b"version = 1\n",
            "pyproject.toml": b"[project]\nname = 'sample'\n",
        },
        environment={
            "HOME": "/home/sample",
            "PATH": "/usr/bin",
            "TMPDIR": None,
            "OUTCOMEENG_SAMPLE": "one",
            "SPX_SAMPLE": "two",
        },
    )


SAMPLE_READS: Final = ("outcomeeng/subject.py", "spx/21-alpha.enabler/alpha.md")


def sample_frame() -> TraceFrame:
    """Return the frame of a run that read the sample repository's inputs."""

    return TraceFrame(reads={absolute(path) for path in SAMPLE_READS})


def record_run(
    repository: MemoryRepository,
    test_file: str,
    *,
    frame: TraceFrame | None = None,
    outcome: str = OUTCOME_PASSED,
    head: str = HEAD,
    recorded_at: str = RECORDED_AT,
) -> ResultRecord:
    """Return the record of one run of ``test_file`` over ``repository``."""

    return build_record(
        test_file,
        frame=frame if frame is not None else sample_frame(),
        outcome=outcome,
        recorded_at=recorded_at,
        context=repository.context(head=head),
    )


def apply_change(repository: MemoryRepository, change: InputChange) -> None:
    """Change one input a record holds in ``repository``."""

    if change.kind == "file":
        repository.files[change.target] = repository.files[change.target] + b"# edit\n"
    elif change.kind == "add-conftest":
        repository.files[change.target] = b"# conftest\n"
    elif change.kind == "interpreter":
        repository.interpreter = f"{repository.interpreter} {change.value}"
    elif change.kind == "add-path":
        repository.extra_listed.add(change.target)
    elif change.kind == "delete-path":
        repository.extra_listed.discard(change.target)
        repository.files.pop(change.target, None)
    elif change.kind == "rename-path":
        repository.files[change.value] = repository.files.pop(change.target)
    elif change.kind == "environment":
        before = repository.environment.get(change.target)
        repository.environment[change.target] = (
            f"{before}-{change.value}" if before else change.value
        )
    else:
        raise ValueError(f"unknown input change {change.kind}")


@dataclass
class MemoryStoreFiles:
    """The result store's files in memory, with every operation in order."""

    contents: dict[str, str] = field(default_factory=dict)
    operations: list[tuple[str, ...]] = field(default_factory=list)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self.contents))

    def read_text(self, name: str) -> str | None:
        return self.contents.get(name)

    def write_text(self, name: str, text: str) -> None:
        self.operations.append(("write", name))
        self.contents[name] = text

    def replace(self, source: str, target: str) -> None:
        self.operations.append(("replace", source, target))
        self.contents[target] = self.contents.pop(source)


def memory_store(files: MemoryStoreFiles | None = None) -> ResultStore:
    """Return a result store over in-memory files with numbered temporary names."""

    counter = iter(range(1_000_000))
    return ResultStore(
        files=files if files is not None else MemoryStoreFiles(),
        temporary_name=lambda: f"run-{next(counter)}",
    )


def store_lookup(store: ResultStore, repository: MemoryRepository) -> ReuseLookup:
    """Return the reuse decision over ``store`` as ``repository`` reads now."""

    current = repository.current()

    def lookup(test_file: str, /) -> Reuse | None:
        return reusable_record(store.records(test_file), current)

    return lookup


LEVEL_PLAN_PROPERTY_SEED: Final = 20261128
LEVEL_PLAN_PROPERTY_EXAMPLES: Final = 60
LEVEL_PLAN_REPLAY_PATH: Final = (
    "spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/tests/"
    "test_selected_gate.property.l1.py::test_the_plan_targets_every_l1_file_and_the_l2_files_of_touched_nodes"
)
INPUT_INVALIDATION_PROPERTY_SEED: Final = 20261129
INPUT_INVALIDATION_PROPERTY_EXAMPLES: Final = 60
INPUT_INVALIDATION_REPLAY_PATH: Final = (
    "spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/tests/"
    "test_selected_gate.property.l1.py::test_a_changed_input_runs_the_file_again"
)


def level_plan_property(
    test_func: Callable[[tuple[str, ...], frozenset[str]], None],
) -> Callable[[], None]:
    """Bind generated test trees and touched Nodes to a property test."""

    def over_tree(tree: tuple[tuple[str, ...], frozenset[str]]) -> None:
        test_files, touched_nodes = tree
        test_func(test_files, touched_nodes)

    configured = seed(LEVEL_PLAN_PROPERTY_SEED)(
        settings(
            max_examples=profile_examples(LEVEL_PLAN_PROPERTY_EXAMPLES), deadline=None
        )(given(tree=level_trees())(over_tree))
    )

    def wrapper() -> None:
        run_replayable_property(
            configured,
            seed_value=LEVEL_PLAN_PROPERTY_SEED,
            replay_path=LEVEL_PLAN_REPLAY_PATH,
        )

    return wrapper


def input_invalidation_property(
    test_func: Callable[[InputChange], None],
) -> Callable[[], None]:
    """Bind generated changes of one recorded input to a property test."""

    configured = seed(INPUT_INVALIDATION_PROPERTY_SEED)(
        settings(
            max_examples=profile_examples(INPUT_INVALIDATION_PROPERTY_EXAMPLES),
            deadline=None,
        )(given(change=input_changes())(test_func))
    )

    def wrapper() -> None:
        run_replayable_property(
            configured,
            seed_value=INPUT_INVALIDATION_PROPERTY_SEED,
            replay_path=INPUT_INVALIDATION_REPLAY_PATH,
        )

    return wrapper
