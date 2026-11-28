"""Pytest plugin that records the run of each test file `just check` runs.

`check` passes this plugin to its pytest step; `check-full` never does. The
plugin installs an audit hook and an import wrapper when pytest configures,
attributes each read and each started process to the test file pytest is
collecting or running, and writes one record per test file to the result
store when the session finishes.
"""

from __future__ import annotations

import builtins
import importlib
import importlib.util
import os
import sys
import uuid
import warnings
from collections.abc import Callable, Generator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Final

import pytest

from outcomeeng.validation._git import run_git_command
from outcomeeng.validation.infrastructure_index import FIRST_PARTY_PACKAGES
from outcomeeng.validation.result_reuse import (
    OUTCOME_FAILED,
    OUTCOME_INTERRUPTED,
    OUTCOME_PASSED,
    OUTCOME_SKIPPED,
    InputTracker,
    RecordContext,
    ResultStore,
    TraceFrame,
    build_record,
    imported_module_names,
    recorded_environment,
)
from outcomeeng.validation.result_store import (
    DirectoryStoreFiles,
    RepositoryFacts,
    repository_facts,
)

PLUGIN_NAME: Final = "outcomeeng-result-recorder"
SHARED_FIXTURE_SCOPES: Final = frozenset({"session", "package"})
NODE_ID_SEPARATOR: Final = "::"
RECORD_WRITE_WARNING: Final = "the result store could not take a record"


class ResultRecorder:
    """Traces a pytest session and records the run of each test file."""

    def __init__(self, *, repo: Path, facts: RepositoryFacts) -> None:
        self._repo = os.path.realpath(repo)
        self._facts = facts
        self._tracker = InputTracker(preloaded=_preloaded_footprint())
        self._tracker.preloaded_modules = frozenset(
            name for name in sys.modules if name.split(".")[0] in FIRST_PARTY_PACKAGES
        )
        self._shared = TraceFrame()
        self._frames: dict[str, TraceFrame] = {}
        self._items: dict[str, int] = {}
        self._finished: dict[str, int] = {}
        self._failed: set[str] = set()
        self._skipped: set[str] = set()
        self._active = True
        self._original_import = builtins.__import__
        self._original_import_module = importlib.import_module

    def install(self) -> None:
        sys.addaudithook(self._audit)
        builtins.__import__ = self._import
        importlib.import_module = self._import_module

    def uninstall(self) -> None:
        self._active = False
        builtins.__import__ = self._original_import
        importlib.import_module = self._original_import_module

    def _audit(self, event: str, args: tuple[object, ...]) -> None:
        if not self._active:
            return
        try:
            self._tracker.on_event(event, args)
        except Exception:  # noqa: BLE001 - an audit hook that raises aborts the audited call
            return

    def _traced(
        self,
        absolute: str | None,
        fromlist: Sequence[str],
        load: Callable[[], ModuleType],
    ) -> ModuleType:
        names = imported_module_names(absolute, fromlist) if absolute else ()
        new_names = tuple(name for name in names if name not in sys.modules)
        frame = self._tracker.begin_import(absolute) if new_names and absolute else None
        try:
            return load()
        finally:
            if frame is not None and absolute is not None:
                self._tracker.end_import(absolute, frame)
                for name in new_names:
                    if name in sys.modules:
                        self._tracker.footprints[name] = frame
            if names:
                self._tracker.attribute_import(names)

    def _import(
        self,
        name: str,
        globals: Mapping[str, object] | None = None,  # noqa: A002 - builtins.__import__ signature
        locals: Mapping[str, object] | None = None,  # noqa: A002 - builtins.__import__ signature
        fromlist: Sequence[str] | None = (),
        level: int = 0,
    ) -> ModuleType:
        absolute = _absolute_name(name, globals, level)
        return self._traced(
            absolute,
            tuple(fromlist or ()),
            lambda: self._original_import(name, globals, locals, fromlist or (), level),
        )

    def _import_module(self, name: str, package: str | None = None) -> ModuleType:
        try:
            absolute: str | None = importlib.util.resolve_name(name, package)
        except (ImportError, ValueError):
            absolute = None
        return self._traced(
            absolute, (), lambda: self._original_import_module(name, package)
        )

    def _relative(self, path: Path | str) -> str | None:
        resolved = os.path.realpath(path)
        prefix = self._repo.rstrip(os.sep) + os.sep
        if not resolved.startswith(prefix):
            return None
        return resolved[len(prefix) :]

    def _file_frame(self, path: Path | str) -> TraceFrame | None:
        relative = self._relative(path)
        if relative is None:
            return None
        return self._frames.setdefault(relative, TraceFrame())

    @pytest.hookimpl(wrapper=True)
    def pytest_make_collect_report(
        self, collector: pytest.Collector
    ) -> Generator[None, pytest.CollectReport, pytest.CollectReport]:
        frame = (
            self._file_frame(collector.path)
            if isinstance(collector, pytest.Module)
            else None
        )
        if frame is not None:
            self._tracker.push(frame)
        try:
            return (yield)
        finally:
            if frame is not None:
                self._tracker.pop(frame)

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(
        self, item: pytest.Item, nextitem: pytest.Item | None
    ) -> Generator[None, object, object]:
        frame = self._file_frame(item.path)
        if frame is not None:
            self._tracker.push(frame)
        try:
            return (yield)
        finally:
            if frame is not None:
                self._tracker.pop(frame)

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(
        self, fixturedef: pytest.FixtureDef[object], request: pytest.FixtureRequest
    ) -> Generator[None, object, object]:
        shared = fixturedef.scope in SHARED_FIXTURE_SCOPES
        if shared:
            self._tracker.push(self._shared)
        try:
            return (yield)
        finally:
            if shared:
                self._tracker.pop(self._shared)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            relative = self._relative(
                self._repo + os.sep + report.nodeid.split(NODE_ID_SEPARATOR)[0]
            )
            if relative is not None:
                self._failed.add(relative)
                self._frames.setdefault(relative, TraceFrame())

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        for item in session.items:
            relative = self._relative(item.path)
            if relative is not None:
                self._items[relative] = self._items.get(relative, 0) + 1

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        relative = self._relative(report.fspath)
        if relative is None:
            return
        if report.failed:
            self._failed.add(relative)
        elif report.skipped:
            self._skipped.add(relative)
        if report.when == "teardown":
            self._finished[relative] = self._finished.get(relative, 0) + 1

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        self.uninstall()
        store = ResultStore(
            files=DirectoryStoreFiles(self._facts.store_directory),
            temporary_name=lambda: f"{os.getpid()}-{uuid.uuid4().hex}",
        )
        recorded_at = datetime.now(UTC).isoformat(timespec="microseconds")
        context = RecordContext(
            repo=self._repo,
            head=self._facts.head,
            path_set_listing=self._facts.path_set_listing,
            interpreter=sys.version,
            environment=recorded_environment(os.environ),
            exempt_prefixes=tuple(
                sorted(
                    {os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)}
                )
            ),
            cache_tag=sys.implementation.cache_tag,
            read_file=self._read_file,
            is_directory=lambda relative: os.path.isdir(
                os.path.join(self._repo, relative)
            ),
            exists=lambda relative: os.path.lexists(os.path.join(self._repo, relative)),
        )
        for test_file in sorted(set(self._items) | self._failed):
            frame = TraceFrame()
            frame.merge(self._frames.get(test_file, TraceFrame()))
            frame.merge(self._shared)
            record = build_record(
                test_file,
                frame=frame,
                outcome=self._outcome(test_file),
                recorded_at=recorded_at,
                context=context,
            )
            try:
                store.write(record)
            except OSError as error:
                warnings.warn(f"{RECORD_WRITE_WARNING}: {error}", stacklevel=1)

    def _outcome(self, test_file: str) -> str:
        if test_file in self._failed:
            return OUTCOME_FAILED
        if self._finished.get(test_file, 0) < self._items.get(test_file, 0):
            return OUTCOME_INTERRUPTED
        if test_file in self._skipped:
            return OUTCOME_SKIPPED
        return OUTCOME_PASSED

    def _read_file(self, relative: str) -> bytes | None:
        try:
            return Path(self._repo, relative).read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None


def _preloaded_footprint() -> TraceFrame:
    """Return the files of every module loaded before the recorder started."""

    frame = TraceFrame()
    for module in tuple(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if isinstance(path, str):
            frame.reads.add(path)
    return frame


def _absolute_name(
    name: str, globals: Mapping[str, object] | None, level: int
) -> str | None:  # noqa: A002 - builtins.__import__ signature
    if level == 0:
        return name or None
    package = None
    if globals is not None:
        package = globals.get("__package__") or globals.get("__name__")
    if not isinstance(package, str) or not package:
        return None
    try:
        return importlib.util.resolve_name("." * level + name, package)
    except (ImportError, ValueError):
        return None


def pytest_configure(config: pytest.Config) -> None:
    """Start recording when the repository's Git facts resolve."""

    repo = Path(config.rootpath)
    facts = repository_facts(repo, runner=run_git_command)
    if facts is None:
        return
    recorder = ResultRecorder(repo=repo, facts=facts)
    config.pluginmanager.register(recorder, PLUGIN_NAME)
    recorder.install()
