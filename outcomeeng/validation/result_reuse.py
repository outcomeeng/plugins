"""Result records of test files that `just check` runs, and their reuse.

A run of a test file under `check` records its outcome and its inputs: the
content hash of each repository file the run imports or opens for reading,
the content hash of `uv.lock`, `pyproject.toml`, and each `conftest.py` on
the test file's path, the interpreter version, the hash of the repository's
path set, and the value of each named environment variable. `check` reuses a
passing record whose inputs all read the same and leaves its test file out
of the pytest step.

A run that starts a process, or that opens for reading a path Git ignores or
a file outside the repository, holds a blocker and is never reused. The
interpreter's own files under `sys.prefix` and `sys.base_prefix` and the
bytecode files under `__pycache__/` are exempt, a bytecode file counting as
its source file.

The records live in one store under the Git common directory, so every
worktree of a pool reads the records every other writes. Each record is
written to a temporary file in the store and renamed into place under a name
derived from its test file and the hash of its inputs.

This module holds the record format, the input tracker the pytest plugin
feeds with audit events, the store over an injected file system, and the
reuse decision. It starts no process and touches no file of its own.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Final, Protocol

RECORD_SCHEMA_VERSION: Final = 1
STORE_DIRECTORY_NAME: Final = "outcomeeng-test-results"
RECORD_SUFFIX: Final = ".json"
TEMPORARY_RECORD_PREFIX: Final = ".tmp-"
TEST_FILE_KEY_LENGTH: Final = 24
INPUTS_KEY_LENGTH: Final = 32
NAME_KEY_SEPARATOR: Final = "-"

OUTCOME_PASSED: Final = "passed"
OUTCOME_FAILED: Final = "failed"
OUTCOME_SKIPPED: Final = "skipped"
OUTCOME_INTERRUPTED: Final = "interrupted"

# The inputs every record holds beside the files its run read.
FIXED_INPUT_FILES: Final = ("uv.lock", "pyproject.toml")
CONFTEST_FILENAME: Final = "conftest.py"
ENVIRONMENT_PREFIXES: Final = ("OUTCOMEENG_", "SPX_")
ENVIRONMENT_NAMES: Final = ("HOME", "PATH", "TMPDIR")
# The content hash a record holds for a path its run opened that did not exist.
ABSENT_FILE_HASH: Final = "absent"

# The audit events that report a started process.
PROCESS_EVENTS: Final = frozenset(
    {"subprocess.Popen", "os.exec", "os.posix_spawn", "os.spawn", "os.system"}
)
OPEN_EVENT: Final = "open"
IMPORT_EVENT: Final = "import"
BYTECODE_DIRECTORY: Final = "__pycache__"
BYTECODE_SUFFIX: Final = ".pyc"
PYTHON_SUFFIX: Final = ".py"
WRITE_MODE_CHARACTERS: Final = frozenset("wax")
READ_UPDATE_CHARACTER: Final = "+"

BLOCKER_PROCESS: Final = "started a process"
BLOCKER_IGNORED_READ: Final = "read a path Git ignores"
BLOCKER_OUTSIDE_READ: Final = "read a file outside the repository"
# A record keeps the first blockers, sorted, and the count of the rest; one
# blocker already keeps it from reuse.
MAX_RECORDED_BLOCKERS: Final = 20
BLOCKERS_OMITTED: Final = "more blockers"


@dataclass
class TraceFrame:
    """What one run, import, or session fixture read and started."""

    reads: set[str] = field(default_factory=set)
    processes: set[str] = field(default_factory=set)

    def merge(self, other: TraceFrame) -> None:
        self.reads.update(other.reads)
        self.processes.update(other.processes)


def opens_for_reading(mode: object, flags: object) -> bool:
    """Return whether an ``open`` audit event's mode or flags read the file.

    ``builtins.open`` and ``io.open_code`` report a mode string; ``os.open``
    reports no mode and its flags.
    """

    if isinstance(mode, str):
        return READ_UPDATE_CHARACTER in mode or not (WRITE_MODE_CHARACTERS & set(mode))
    if isinstance(flags, int):
        return flags & os.O_ACCMODE in (os.O_RDONLY, os.O_RDWR)
    return True


def opened_path(path: object) -> str | None:
    """Return the path an ``open`` audit event names, or None for a descriptor."""

    if isinstance(path, str):
        return path
    if isinstance(path, bytes):
        return os.fsdecode(path)
    if isinstance(path, os.PathLike):
        return os.fsdecode(os.fspath(path))
    return None


class InputTracker:
    """Attributes the audit events of a pytest run to the frames that caused them.

    The plugin pushes one frame for each test file while pytest collects or
    runs it, one shared frame while a session- or package-scoped fixture sets
    up, and one frame for each module while its first import runs. An event
    lands in every frame on the stack. A module's frame stays as its
    footprint, so a later import that finds the module already loaded adds
    that footprint to the frames then on the stack.
    """

    def __init__(self, *, preloaded: TraceFrame | None = None) -> None:
        self._stack: list[TraceFrame] = []
        self.footprints: dict[str, TraceFrame] = {}
        self.preloaded = preloaded or TraceFrame()
        self.preloaded_modules: frozenset[str] = frozenset()

    def push(self, frame: TraceFrame) -> None:
        self._stack.append(frame)

    def pop(self, frame: TraceFrame) -> None:
        if self._stack and self._stack[-1] is frame:
            self._stack.pop()
        elif frame in self._stack:
            self._stack.remove(frame)

    def on_event(self, event: str, args: tuple[object, ...]) -> None:
        """Record one audit event in every frame on the stack."""

        if not self._stack:
            return
        if event == OPEN_EVENT:
            path = opened_path(args[0]) if args else None
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            if path is None or not opens_for_reading(mode, flags):
                return
            for frame in self._stack:
                frame.reads.add(path)
        elif event in PROCESS_EVENTS:
            for frame in self._stack:
                frame.processes.add(event)

    def begin_import(self, module: str) -> TraceFrame:
        """Push the footprint frame of a module whose first import starts."""

        frame = TraceFrame()
        self._stack.append(frame)
        return frame

    def end_import(self, module: str, frame: TraceFrame) -> None:
        """Pop a module's footprint frame and keep it as its footprint."""

        self.pop(frame)
        self.footprints[module] = frame

    def attribute_import(self, modules: Iterable[str]) -> None:
        """Add the footprint of each imported module to the frames on the stack."""

        if not self._stack:
            return
        for module in modules:
            footprint = self.footprints.get(module)
            if footprint is None and module in self.preloaded_modules:
                footprint = self.preloaded
            if footprint is None:
                continue
            for frame in self._stack:
                if frame is not footprint:
                    frame.merge(footprint)


def imported_module_names(absolute: str, fromlist: Sequence[str]) -> tuple[str, ...]:
    """Return every module an import of ``absolute`` names.

    The names are each package on its dotted path, the module itself, and
    each name of ``fromlist`` as a submodule of it.
    """

    parts = absolute.split(".")
    names = [".".join(parts[: index + 1]) for index in range(len(parts))]
    names.extend(f"{absolute}.{item}" for item in fromlist if item != "*")
    return tuple(names)


def bytecode_source(path: str, *, cache_tag: str | None) -> str | None:
    """Return the source a bytecode file under ``__pycache__/`` compiles, or None."""

    posix = PurePosixPath(path)
    if posix.parent.name != BYTECODE_DIRECTORY or posix.suffix != BYTECODE_SUFFIX:
        return None
    marker = f".{cache_tag}" if cache_tag else None
    name = posix.name
    stem = (
        name[: name.index(marker)] if marker and marker in name else name.split(".")[0]
    )
    return str(posix.parent.parent / f"{stem}{PYTHON_SUFFIX}")


@dataclass(frozen=True)
class ClassifiedReads:
    """The repository files a run read, and what keeps its record from reuse."""

    files: frozenset[str]
    blockers: tuple[str, ...]


def classify_reads(
    reads: Iterable[str],
    *,
    repo: str,
    exempt_prefixes: Sequence[str],
    listed_paths: frozenset[str],
    is_directory: Callable[[str], bool],
    exists: Callable[[str], bool],
    cache_tag: str | None,
    realpath: Callable[[str], str] = os.path.realpath,
) -> ClassifiedReads:
    """Classify each path a run opened for reading.

    ``repo`` and every path in ``exempt_prefixes`` are real paths. A read
    under an exempt prefix counts for nothing. A bytecode file under
    ``__pycache__/`` counts as its source file. A read of a repository path
    that ``listed_paths`` holds, or of one that does not exist, is an input;
    a read of any other existing repository file is a read of a path Git
    ignores; any read outside the repository blocks reuse.
    """

    files: set[str] = set()
    blockers: set[str] = set()
    repo_prefix = repo.rstrip(os.sep) + os.sep
    for raw in reads:
        resolved = realpath(raw)
        if any(
            resolved == prefix or resolved.startswith(prefix.rstrip(os.sep) + os.sep)
            for prefix in exempt_prefixes
        ):
            continue
        source = bytecode_source(resolved, cache_tag=cache_tag)
        if source is not None:
            if source.startswith(repo_prefix):
                files.add(source[len(repo_prefix) :])
            continue
        if not resolved.startswith(repo_prefix):
            blockers.add(f"{BLOCKER_OUTSIDE_READ}: {resolved}")
            continue
        relative = resolved[len(repo_prefix) :]
        if relative in listed_paths or not exists(relative):
            files.add(relative)
        elif is_directory(relative):
            continue
        else:
            blockers.add(f"{BLOCKER_IGNORED_READ}: {relative}")
    return ClassifiedReads(files=frozenset(files), blockers=tuple(sorted(blockers)))


def conftest_paths(test_file: str) -> tuple[str, ...]:
    """Return each ``conftest.py`` path on the directory path of ``test_file``."""

    parents = PurePosixPath(test_file).parents
    return tuple(
        (PurePosixPath(parent) / CONFTEST_FILENAME).as_posix()
        if str(parent) != "."
        else CONFTEST_FILENAME
        for parent in reversed(tuple(parents))
    )


def recorded_environment(environ: Mapping[str, str]) -> dict[str, str | None]:
    """Return the value of each environment variable a record holds."""

    names = {
        name
        for name in environ
        if any(name.startswith(prefix) for prefix in ENVIRONMENT_PREFIXES)
    }
    names.update(ENVIRONMENT_NAMES)
    return {name: environ.get(name) for name in sorted(names)}


def path_set_hash(listing: str) -> str:
    """Return the hash of a path set ``git ls-files -z`` listed."""

    paths = sorted(path for path in listing.split("\0") if path)
    return hashlib.sha256("\0".join(paths).encode("utf-8")).hexdigest()


def content_hash(content: bytes | None) -> str:
    """Return the content hash a record holds for a file, or its absence."""

    if content is None:
        return ABSENT_FILE_HASH
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class RecordInputs:
    """Every input a record of one test file's run holds."""

    files: Mapping[str, str]
    interpreter: str
    path_set: str
    environment: Mapping[str, str | None]

    def digest(self) -> str:
        payload = json.dumps(
            {
                "files": dict(sorted(self.files.items())),
                "interpreter": self.interpreter,
                "pathSet": self.path_set,
                "environment": dict(sorted(self.environment.items())),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ResultRecord:
    """The record of one test file's run under `check`."""

    test_file: str
    outcome: str
    head: str
    recorded_at: str
    inputs: RecordInputs
    blockers: tuple[str, ...] = ()

    def to_json(self) -> str:
        return json.dumps(
            {
                "schemaVersion": RECORD_SCHEMA_VERSION,
                "testFile": self.test_file,
                "outcome": self.outcome,
                "head": self.head,
                "recordedAt": self.recorded_at,
                "blockers": list(self.blockers),
                "inputs": {
                    "files": dict(sorted(self.inputs.files.items())),
                    "interpreter": self.inputs.interpreter,
                    "pathSet": self.inputs.path_set,
                    "environment": dict(sorted(self.inputs.environment.items())),
                },
            },
            indent=2,
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> ResultRecord | None:
        """Parse a record, or return None for text no current record holds."""

        try:
            data = json.loads(text)
            if data.get("schemaVersion") != RECORD_SCHEMA_VERSION:
                return None
            inputs = data["inputs"]
            return cls(
                test_file=str(data["testFile"]),
                outcome=str(data["outcome"]),
                head=str(data["head"]),
                recorded_at=str(data["recordedAt"]),
                blockers=tuple(str(item) for item in data["blockers"]),
                inputs=RecordInputs(
                    files={str(k): str(v) for k, v in inputs["files"].items()},
                    interpreter=str(inputs["interpreter"]),
                    path_set=str(inputs["pathSet"]),
                    environment={
                        str(k): None if v is None else str(v)
                        for k, v in inputs["environment"].items()
                    },
                ),
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            return None


@dataclass(frozen=True)
class RecordContext:
    """What a record of any test file in one session holds beside its own reads.

    ``read_file`` returns a repository file's bytes, or None when it is
    absent; ``is_directory`` and ``exists`` answer for a repository-relative
    path. ``repo`` and every path in ``exempt_prefixes`` are real paths.
    """

    repo: str
    head: str
    path_set_listing: str
    interpreter: str
    environment: Mapping[str, str | None]
    exempt_prefixes: tuple[str, ...]
    cache_tag: str | None
    read_file: Callable[[str], bytes | None]
    is_directory: Callable[[str], bool]
    exists: Callable[[str], bool]
    realpath: Callable[[str], str] = os.path.realpath


def build_record(
    test_file: str,
    *,
    frame: TraceFrame,
    outcome: str,
    recorded_at: str,
    context: RecordContext,
) -> ResultRecord:
    """Return the record of one test file's run from what its frame traced."""

    listed = frozenset(path for path in context.path_set_listing.split("\0") if path)
    classified = classify_reads(
        frame.reads,
        repo=context.repo,
        exempt_prefixes=context.exempt_prefixes,
        listed_paths=listed,
        is_directory=context.is_directory,
        exists=context.exists,
        cache_tag=context.cache_tag,
        realpath=context.realpath,
    )
    paths = {
        *classified.files,
        test_file,
        *FIXED_INPUT_FILES,
        *conftest_paths(test_file),
    }
    found = sorted(
        {
            *classified.blockers,
            *(f"{BLOCKER_PROCESS}: {event}" for event in sorted(frame.processes)),
        }
    )
    blockers = found[:MAX_RECORDED_BLOCKERS]
    if len(found) > MAX_RECORDED_BLOCKERS:
        blockers.append(f"{BLOCKERS_OMITTED}: {len(found) - MAX_RECORDED_BLOCKERS}")
    return ResultRecord(
        test_file=test_file,
        outcome=outcome,
        head=context.head,
        recorded_at=recorded_at,
        blockers=tuple(blockers),
        inputs=RecordInputs(
            files={
                path: content_hash(context.read_file(path)) for path in sorted(paths)
            },
            interpreter=context.interpreter,
            path_set=path_set_hash(context.path_set_listing),
            environment=dict(context.environment),
        ),
    )


def record_key_prefix(test_file: str) -> str:
    """Return the name prefix every record of ``test_file`` carries."""

    digest = hashlib.sha256(test_file.encode("utf-8")).hexdigest()
    return f"{digest[:TEST_FILE_KEY_LENGTH]}{NAME_KEY_SEPARATOR}"


def record_name(record: ResultRecord) -> str:
    """Return the store name of a record: its test file's key and its inputs' hash."""

    return (
        f"{record_key_prefix(record.test_file)}"
        f"{record.inputs.digest()[:INPUTS_KEY_LENGTH]}{RECORD_SUFFIX}"
    )


class StoreFiles(Protocol):
    """The file operations the result store needs, relative to its directory."""

    def names(self) -> Iterable[str]: ...

    def read_text(self, name: str) -> str | None: ...

    def write_text(self, name: str, text: str) -> None: ...

    def replace(self, source: str, target: str) -> None: ...


@dataclass(frozen=True)
class ResultStore:
    """The records of every test file's runs, in one directory."""

    files: StoreFiles
    temporary_name: Callable[[], str]

    def write(self, record: ResultRecord) -> str:
        """Write ``record`` to a temporary file and rename it into place."""

        name = record_name(record)
        temporary = f"{TEMPORARY_RECORD_PREFIX}{self.temporary_name()}{RECORD_SUFFIX}"
        self.files.write_text(temporary, record.to_json())
        self.files.replace(temporary, name)
        return name

    def records(self, test_file: str) -> tuple[ResultRecord, ...]:
        """Return every record of ``test_file`` the store holds."""

        prefix = record_key_prefix(test_file)
        found: list[ResultRecord] = []
        for name in sorted(self.files.names()):
            if not name.startswith(prefix) or not name.endswith(RECORD_SUFFIX):
                continue
            text = self.files.read_text(name)
            record = ResultRecord.from_json(text) if text is not None else None
            if record is not None and record.test_file == test_file:
                found.append(record)
        return tuple(found)


@dataclass(frozen=True)
class CurrentInputs:
    """How the inputs a record holds read now."""

    interpreter: str
    path_set: str
    environment: Mapping[str, str | None]
    file_hash: Callable[[str], str]

    def matches(self, inputs: RecordInputs) -> bool:
        if inputs.interpreter != self.interpreter or inputs.path_set != self.path_set:
            return False
        if dict(inputs.environment) != dict(self.environment):
            return False
        return all(
            self.file_hash(path) == recorded for path, recorded in inputs.files.items()
        )


@dataclass(frozen=True)
class Reuse:
    """A passing record ``check`` reuses for its test file."""

    test_file: str
    head: str
    recorded_at: str


def reusable_record(
    records: Sequence[ResultRecord], current: CurrentInputs
) -> Reuse | None:
    """Return the reuse of a test file's records, or None when it runs.

    Of the records whose every input reads the same now, the latest decides:
    the file is reused exactly when that record passed and holds no blocker.
    """

    matching = [record for record in records if current.matches(record.inputs)]
    if not matching:
        return None
    latest = max(matching, key=lambda record: record.recorded_at)
    if latest.outcome != OUTCOME_PASSED or latest.blockers:
        return None
    return Reuse(
        test_file=latest.test_file, head=latest.head, recorded_at=latest.recorded_at
    )
