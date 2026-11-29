"""Static import index deciding how far a first-party module change reaches.

The index records which first-party modules — the modules of ``outcomeeng``,
``outcomeeng_evals``, and ``outcomeeng_testing`` — each executed test, each
``conftest.py``, and each other first-party module imports, derived from
``ast`` over the source text. It never imports or executes the modules it
indexes. The planner receives the index as a value; only the command edge
builds one from a repository root.
"""

from __future__ import annotations

import ast
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

TEST_INFRASTRUCTURE_PACKAGE: Final = "outcomeeng_testing"
FIRST_PARTY_PACKAGES: Final = (
    "outcomeeng",
    "outcomeeng_evals",
    TEST_INFRASTRUCTURE_PACKAGE,
)
PRODUCT_TREE_ROOT: Final = "spx"
TESTS_DIRECTORY_NAME: Final = "tests"
CONFTEST_FILENAME: Final = "conftest.py"
PACKAGE_INIT_FILENAME: Final = "__init__.py"
PYTHON_SUFFIX: Final = ".py"
EXECUTED_TEST_PREFIX: Final = "test_"
# The directory a repository-root `conftest.py` governs.
REPOSITORY_ROOT_DIRECTORY: Final = ""


class InfrastructureReach(StrEnum):
    """How far a changed first-party path reaches into executed tests."""

    NODE_LOCAL = "node-local"
    SHARED = "shared"
    UNTRACEABLE = "untraceable"
    UNREACHED = "unreached"


@dataclass(frozen=True)
class ReachReport:
    """The reach of one changed first-party path.

    ``nodes`` holds the Node of each executed test the path reaches, and
    ``conftest_directories`` the directory of each ``conftest.py`` it
    reaches, ``""`` for the repository root: every test beneath such a
    directory runs under that conftest.
    """

    path: str
    kind: InfrastructureReach
    tests: tuple[str, ...]
    nodes: tuple[str, ...]
    conftest_directories: tuple[str, ...] = ()


@dataclass(frozen=True)
class InfrastructureIndex:
    """Import dependencies of executed tests and first-party modules.

    ``module_dependencies`` maps each first-party module to the first-party
    modules it imports. ``test_dependencies`` maps each executed test path to
    the first-party modules it imports. ``conftest_dependencies`` maps each
    ``conftest.py`` path to the first-party modules it imports.
    """

    packages: tuple[str, ...]
    modules: frozenset[str]
    module_dependencies: Mapping[str, frozenset[str]]
    test_dependencies: Mapping[str, frozenset[str]]
    conftest_dependencies: Mapping[str, frozenset[str]]

    def module_for_path(self, path: str) -> str | None:
        """Return the module name a repository-relative path denotes, or None."""

        return module_name_for_path(path, packages=self.packages)

    def dependents(self, module: str) -> frozenset[str]:
        """Return ``module`` plus every first-party module reaching it."""

        closure = {module}
        frontier = [module]
        while frontier:
            current = frontier.pop()
            for candidate, dependencies in self.module_dependencies.items():
                if current in dependencies and candidate not in closure:
                    closure.add(candidate)
                    frontier.append(candidate)
        return frozenset(closure)

    def reaching_tests(self, module: str) -> tuple[str, ...]:
        """Return the executed tests that import ``module`` directly or transitively."""

        closure = self.dependents(module)
        return tuple(
            sorted(
                path
                for path, dependencies in self.test_dependencies.items()
                if dependencies & closure
            )
        )

    def reaching_conftests(self, module: str) -> tuple[str, ...]:
        """Return each ``conftest.py`` that imports ``module`` directly or transitively."""

        closure = self.dependents(module)
        return tuple(
            sorted(
                path
                for path, dependencies in self.conftest_dependencies.items()
                if dependencies & closure
            )
        )

    def reaches_conftest(self, module: str) -> bool:
        """Return whether any ``conftest.py`` imports ``module`` directly or transitively."""

        return bool(self.reaching_conftests(module))

    def reach(self, path: str) -> ReachReport:
        """Classify how far a changed path under a first-party package reaches."""

        module = self.module_for_path(path)
        if module is None:
            return ReachReport(
                path=path, kind=InfrastructureReach.UNTRACEABLE, tests=(), nodes=()
            )
        tests = self.reaching_tests(module)
        nodes = tuple(sorted({node_for_test_path(test) for test in tests}))
        conftest_directories = tuple(
            sorted(
                {
                    conftest_directory(conftest)
                    for conftest in self.reaching_conftests(module)
                }
            )
        )
        if conftest_directories or len(nodes) > 1:
            kind = InfrastructureReach.SHARED
        elif tests:
            kind = InfrastructureReach.NODE_LOCAL
        else:
            kind = InfrastructureReach.UNREACHED
        return ReachReport(
            path=path,
            kind=kind,
            tests=tests,
            nodes=nodes,
            conftest_directories=conftest_directories,
        )


def conftest_directory(path: str) -> str:
    """Return the directory a ``conftest.py`` path governs, ``""`` for the root."""

    return path.rsplit("/", 1)[0] if "/" in path else REPOSITORY_ROOT_DIRECTORY


def first_party_package(path: str, *, packages: Sequence[str]) -> str | None:
    """Return the first-party package a repository-relative path lies in, or None."""

    for package in packages:
        if path == package or path.startswith(f"{package}/"):
            return package
    return None


def module_name_for_path(path: str, *, packages: Sequence[str]) -> str | None:
    """Return the dotted module name for a Python path under one of ``packages``."""

    if first_party_package(path, packages=packages) is None:
        return None
    if not path.endswith(PYTHON_SUFFIX):
        return None
    parts = path[: -len(PYTHON_SUFFIX)].split("/")
    if parts[-1] == PACKAGE_INIT_FILENAME[: -len(PYTHON_SUFFIX)]:
        parts = parts[:-1]
    return ".".join(parts)


def node_for_test_path(path: str) -> str:
    """Return the spec node directory that owns an executed test path."""

    return path.rsplit(f"/{TESTS_DIRECTORY_NAME}/", 1)[0]


def importing_package_for_module(module: str, *, modules: Collection[str]) -> str:
    """Return the package that relative imports in ``module`` resolve against."""

    if module in modules and module_is_package(module, modules=modules):
        return module
    return module.rsplit(".", 1)[0] if "." in module else module


def module_is_package(module: str, *, modules: Collection[str]) -> bool:
    """Return whether ``module`` has submodules in ``modules``."""

    prefix = f"{module}."
    return any(candidate.startswith(prefix) for candidate in modules)


def import_dependencies(
    source: str,
    *,
    importing_package: str | None,
    packages: Sequence[str],
    modules: Collection[str],
) -> frozenset[str]:
    """Return the first-party modules ``source`` imports.

    Every import records the named module and every package on its dotted
    path inside one of ``packages``. A ``from`` import also records the
    imported name as a submodule when ``modules`` contains it. Relative
    imports resolve against ``importing_package``; a source outside the
    packages passes ``None`` and its relative imports record nothing.
    """

    dependencies: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                dependencies.update(_within_packages(alias.name, packages=packages))
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_import_from_base(node, importing_package=importing_package)
            if base is None:
                continue
            dependencies.update(_within_packages(base, packages=packages))
            for alias in node.names:
                candidate = f"{base}.{alias.name}"
                if candidate in modules:
                    dependencies.update(_within_packages(candidate, packages=packages))
    return frozenset(dependencies)


def build_infrastructure_index(
    *,
    packages: Sequence[str] = FIRST_PARTY_PACKAGES,
    module_sources: Mapping[str, str],
    test_sources: Mapping[str, str],
    conftest_sources: Mapping[str, str] | None = None,
) -> InfrastructureIndex:
    """Build the index from source text already in hand.

    ``module_sources`` maps each first-party module name to its source,
    ``test_sources`` maps each executed test path to its source, and
    ``conftest_sources`` maps each ``conftest.py`` path to its source. The
    function parses the text and reads nothing else.
    """

    package_names = tuple(packages)
    modules = frozenset(module_sources)
    module_dependencies = {
        module: import_dependencies(
            source,
            importing_package=importing_package_for_module(module, modules=modules),
            packages=package_names,
            modules=modules,
        )
        for module, source in module_sources.items()
    }
    test_dependencies = {
        path: import_dependencies(
            source, importing_package=None, packages=package_names, modules=modules
        )
        for path, source in test_sources.items()
    }
    conftest_dependencies = {
        path: import_dependencies(
            source, importing_package=None, packages=package_names, modules=modules
        )
        for path, source in (conftest_sources or {}).items()
    }
    return InfrastructureIndex(
        packages=package_names,
        modules=modules,
        module_dependencies=module_dependencies,
        test_dependencies=test_dependencies,
        conftest_dependencies=conftest_dependencies,
    )


def index_first_party(
    repo: Path,
    *,
    packages: Sequence[str] = FIRST_PARTY_PACKAGES,
) -> InfrastructureIndex:
    """Build the index from the repository's source text without importing it."""

    package_names = tuple(packages)
    return build_infrastructure_index(
        packages=package_names,
        module_sources={
            _module_name(path.relative_to(repo).as_posix(), packages=package_names): (
                path.read_text(encoding="utf-8")
            )
            for package in package_names
            for path in _python_files(repo / package)
        },
        test_sources={
            path.relative_to(repo).as_posix(): path.read_text(encoding="utf-8")
            for path in _executed_test_files(repo / PRODUCT_TREE_ROOT)
        },
        conftest_sources={
            path.relative_to(repo).as_posix(): path.read_text(encoding="utf-8")
            for path in _conftest_files(repo)
        },
    )


def executed_test_paths(repo: Path) -> tuple[str, ...]:
    """Return the repository-relative path of every executed test under `spx/`."""

    return tuple(
        path.relative_to(repo).as_posix()
        for path in _executed_test_files(repo / PRODUCT_TREE_ROOT)
    )


def _module_name(path: str, *, packages: Sequence[str]) -> str:
    module = module_name_for_path(path, packages=packages)
    if module is None:
        raise ValueError(f"{path} is not a Python module under {', '.join(packages)}")
    return module


def _within_packages(module: str, *, packages: Sequence[str]) -> tuple[str, ...]:
    if not any(
        module == package or module.startswith(f"{package}.") for package in packages
    ):
        return ()
    parts = module.split(".")
    return tuple(".".join(parts[: index + 1]) for index in range(len(parts)))


def _resolve_import_from_base(
    node: ast.ImportFrom, *, importing_package: str | None
) -> str | None:
    if node.level == 0:
        return node.module
    if importing_package is None:
        return None
    base_parts = importing_package.split(".")
    ascend = node.level - 1
    if ascend >= len(base_parts):
        return None
    base_parts = base_parts[: len(base_parts) - ascend] if ascend else base_parts
    if node.module:
        base_parts = [*base_parts, *node.module.split(".")]
    return ".".join(base_parts)


def _python_files(root: Path) -> Iterator[Path]:
    if not root.is_dir():
        return
    yield from sorted(root.rglob(f"*{PYTHON_SUFFIX}"))


def _executed_test_files(root: Path) -> Iterator[Path]:
    if not root.is_dir():
        return
    for path in sorted(root.rglob(f"{EXECUTED_TEST_PREFIX}*{PYTHON_SUFFIX}")):
        if path.parent.name == TESTS_DIRECTORY_NAME:
            yield path


def _conftest_files(repo: Path) -> Iterator[Path]:
    root_conftest = repo / CONFTEST_FILENAME
    if root_conftest.is_file():
        yield root_conftest
    spec_dir = repo / PRODUCT_TREE_ROOT
    if spec_dir.is_dir():
        yield from sorted(spec_dir.rglob(CONFTEST_FILENAME))
