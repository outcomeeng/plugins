"""A child pytest run under the result plugin, and the store it leaves.

The harness writes a temporary Git repository with one passing, one failing
and one process-starting test file, runs pytest over it with the result
plugin `check` passes, and returns the records the store holds afterwards
with the reuse decision the store gives each file. The linked test owns every
predicate.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from outcomeeng.validation.result_reuse import (
    STORE_DIRECTORY_NAME,
    ResultRecord,
    ResultStore,
    Reuse,
)
from outcomeeng.validation.result_store import DirectoryStoreFiles
from outcomeeng.validation.selected_gate import (
    RESULT_PLUGIN_ARGV,
    PytestInterpreter,
    store_reuse_lookup,
)

PASSING_TEST_FILE: Final = "tests/test_passing.py"
FAILING_TEST_FILE: Final = "tests/test_failing.py"
PROCESS_TEST_FILE: Final = "tests/test_process.py"
RECORDED_TEST_FILES: Final = (FAILING_TEST_FILE, PASSING_TEST_FILE, PROCESS_TEST_FILE)

RECORDING_ENVIRONMENT_VALUE: Final = "recorded"
RECORDING_ENVIRONMENT_NAME: Final = "OUTCOMEENG_RESULT_RECORDING"
UNRECORDED_ENVIRONMENT_NAME: Final = "RESULT_RECORDING_UNRECORDED"

CHILD_PYTEST_TIMEOUT_SECONDS: Final = 120
PYPROJECT_TEXT: Final = '[project]\nname = "result-recording"\nversion = "0"\n'
TEST_FILE_TEXTS: Final[Mapping[str, str]] = {
    PASSING_TEST_FILE: "def test_passes() -> None:\n    assert 1 + 1 == 2\n",
    FAILING_TEST_FILE: "def test_fails() -> None:\n    assert 1 + 1 == 3\n",
    PROCESS_TEST_FILE: (
        "import subprocess\n"
        "import sys\n"
        "\n"
        "\n"
        "def test_starts_a_process() -> None:\n"
        '    subprocess.run([sys.executable, "-c", "pass"], check=True)\n'
    ),
}
GIT_IDENTITY: Final[Mapping[str, str]] = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}
FIRST_PARTY_ROOT: Final = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class RecordedRun:
    """What one child pytest under the result plugin left in its store."""

    repo: Path
    exit_code: int
    output: str
    git_common_dir: Path
    store_directory: Path
    store_names: tuple[str, ...]
    records: Mapping[str, tuple[ResultRecord, ...]]
    reuse: Mapping[str, Reuse | None]
    environment: Mapping[str, str]
    interpreter: str


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args),
        cwd=repo,
        env={**os.environ, **GIT_IDENTITY},
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout


def _child_environment() -> dict[str, str]:
    environment = {
        name: os.environ[name]
        for name in ("HOME", "PATH", "TMPDIR")
        if name in os.environ
    }
    environment.update(
        {
            "PYTHONPATH": str(FIRST_PARTY_ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            RECORDING_ENVIRONMENT_NAME: RECORDING_ENVIRONMENT_VALUE,
            UNRECORDED_ENVIRONMENT_NAME: RECORDING_ENVIRONMENT_VALUE,
        }
    )
    return environment


def _write_repository(repo: Path) -> None:
    _git(repo, "init", "--quiet")
    (repo / "pyproject.toml").write_text(PYPROJECT_TEXT, encoding="utf-8")
    for relative, text in TEST_FILE_TEXTS.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "-m", "tests")


@contextmanager
def recorded_run() -> Iterator[RecordedRun]:
    """Yield the store a child pytest under the result plugin wrote."""

    with TemporaryDirectory() as tmp:
        repo = Path(os.path.realpath(tmp))
        _write_repository(repo)
        environment = _child_environment()
        completed = subprocess.run(
            (
                sys.executable,
                "-m",
                "pytest",
                *RESULT_PLUGIN_ARGV,
                "-p",
                "no:cacheprovider",
                "--rootdir",
                str(repo),
                "-q",
                *sorted(TEST_FILE_TEXTS),
            ),
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            timeout=CHILD_PYTEST_TIMEOUT_SECONDS,
            check=False,
        )
        git_common_dir = Path(
            _git(
                repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
            ).strip()
        )
        store_directory = git_common_dir / STORE_DIRECTORY_NAME
        files = DirectoryStoreFiles(store_directory)
        store = ResultStore(files=files, temporary_name=lambda: "")
        interpreter = PytestInterpreter(version=sys.version, environ=environment)
        lookup = store_reuse_lookup(repo, interpreter_facts=lambda _repo: interpreter)
        yield RecordedRun(
            repo=repo,
            exit_code=completed.returncode,
            output=completed.stdout + completed.stderr,
            git_common_dir=git_common_dir,
            store_directory=store_directory,
            store_names=tuple(sorted(files.names())),
            records={
                test_file: store.records(test_file) for test_file in TEST_FILE_TEXTS
            },
            reuse={test_file: lookup(test_file) for test_file in TEST_FILE_TEXTS},
            environment=environment,
            interpreter=sys.version,
        )
