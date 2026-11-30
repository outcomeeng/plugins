"""Harness for review-changes scenario, property, and compliance tests.

Provides the shared scaffolding consumed by every test file under
``spx/21-product-tree.enabler/68-reviewing.enabler/21-reviewing-changes.enabler/tests/``:

- ``SCRIPTS_DIR`` and the per-script paths derived from it. A single source
  keeps every test file from walking ``__file__.parents[...]`` to find the
  generated ``dist/claude/product-tree/skills/review-changes/scripts`` tree, which
  carries the agent-tokens data file the build renders beside ``review_result.py``.
- ``run_review_result_with_agent_tokens_file``. Runs a copy of the module beside
  an agent-tokens file in a chosen state, observing the load failure it reports.
- ``REFERENCES_DIR`` and ``REVIEW_PROMPT_PATH``. Tests that assert the
  swappable prompt is a standalone reference file consume the path from
  one source.
- ``SKILL_DIR`` and ``SKILL_FILE``. The compliance tests inspect skill
  prose for the absence of an embedded prompt and presence of a
  ``${CLAUDE_SKILL_DIR}/references/review-prompt.md`` load expression.
- ``REVIEW_RUN_SCRIPT``. Tests assert the skill's public command surface is
  the single runner.
- ``runner_env`` and ``read_recorded_spx``. The runner reaches the ``spx``
  build the gate provisions through a shim that records each invocation's
  arguments and working directory; ``review_run_report`` renders a run
  through that build, so a test observes what the run recorded.
- ``WRAPPER_AGENT_PATH``. Compliance tests check the wrapper agent's
  frontmatter shape when the agent file exists; missing files are
  tolerated (the agent is authored in a separate step).
- ``load_review_result_module``. An importlib loader for the
  ``review_result`` policy module.
- ``run_script``. A thin ``subprocess.run`` wrapper for CLI invocations.
- ``make_review_result_dict``. Factory that returns a synthetic
  ``review-result`` JSON-ready dict with every required field populated,
  ready to be mutated by callers to construct invalid documents for
  rejection-path tests.

The harness lives in ``outcomeeng_testing/harnesses/`` because shared test
scaffolding is production code with its home outside ``tests/`` and
outside ``spx/``.
"""

from __future__ import annotations

import enum
import io
import json
import os
import pathlib
import shutil
import string
import subprocess
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from types import ModuleType
from typing import Any, Callable, NamedTuple, cast
from unittest.mock import patch

from outcomeeng.distribution.contracts import Target
from outcomeeng.distribution.instruction_block import GENERATOR_PATH
from outcomeeng.distribution.shipped_scripts import load_shipped_module
from outcomeeng.validation.spx_version import floor_spx_command
from outcomeeng_testing.harnesses.agent_tokens import stage_agent_tokens_file
from outcomeeng_testing.harnesses.dist_tree import DistTreeReader

# Two ``parents`` hops land at the repository root: this file lives at
# ``outcomeeng_testing/harnesses/reviewing_changes.py``.
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _standard_traceback_header() -> str:
    """Return the header the standard library's traceback module starts a traceback with.

    Formats one raised exception and takes the start of the first line of the result.
    """
    try:
        raise RuntimeError
    except RuntimeError as raised:
        first_line = traceback.format_exception(raised)[0].splitlines()[0]
    return first_line.split(maxsplit=1)[0]


TRACEBACK_HEADER = _standard_traceback_header()

SKILL_DIR = REPO_ROOT / "src" / "plugins" / "product-tree" / "skills" / "review-changes"
SKILL_FILE = SKILL_DIR / "SKILL.md"
# The scripts run from the generated tree: the build renders the agent-tokens data file
# beside the one that reads it, so the authored directory alone cannot load that script.
SCRIPTS_DIR = (
    DistTreeReader(REPO_ROOT).target_root(Target.CLAUDE)
    / "product-tree"
    / "skills"
    / "review-changes"
    / "scripts"
)
REFERENCES_DIR = SKILL_DIR / "references"
REVIEW_PROMPT_PATH = REFERENCES_DIR / "review-prompt.md"

REVIEW_RESULT_MODULE_PATH = SCRIPTS_DIR / "review_result.py"
# The sibling skill whose script owns the agent-tokens loader, in the generated tree.
TOKENS_PROVIDER_SCRIPTS_DIR = (
    SCRIPTS_DIR.parents[1] / GENERATOR_PATH.parents[1].name / SCRIPTS_DIR.name
)
COMPUTE_DIFF_SCRIPT = SCRIPTS_DIR / "compute_diff.py"
REVIEW_RUN_SCRIPT = SCRIPTS_DIR / "review_run.py"

# The environment variable naming the file the recording ``spx`` shim appends to,
# and the fields of each record and of a rendered run's events.
SPX_RECORD_ENV = "SPX_RECORD_PATH"
RECORD_ARGS = "args"
RECORD_CWD = "cwd"
RUN_EVENTS = "events"
EVENT_TYPE = "type"
EVENT_DATA = "data"
EVENT_PAYLOAD = "payload"
SCOPE_EVENT = "sh.spx.verify.scope"
FINDING_EVENT = "sh.spx.verify.finding"
TERMINAL_EVENT = "sh.spx.verify.terminal"
TERMINAL_STATUS = "terminalStatus"
# The ignore file every synthetic repository commits, so the run store ``spx``
# writes inside the checkout never enters a changeset.
SPX_STORE_IGNORE = ".spx/\n"

WRAPPER_AGENT_PATH = (
    REPO_ROOT / "src" / "plugins" / "product-tree" / "agents" / "changes-reviewer.md"
)

# Fixture rule citation: a real path-style citation that satisfies the
# parser's rule-form check. Points at this verification skill's own spec so the citation
# is stable and self-contained — no external rule required.
FIXTURE_RULE_CITATION = (
    "spx/21-product-tree.enabler/68-reviewing.enabler/"
    "21-reviewing-changes.enabler/reviewing-changes.md:ALWAYS:1"
)
FIXTURE_ADR_RULE_CITATION = (
    "spx/21-product-tree.enabler/68-reviewing.enabler/"
    "21-reviewing-changes.enabler/21-script-decomposition.adr.md"
)
FIXTURE_AGENTS_RULE_CITATION = "AGENTS.md:critical-rules"
FIXTURE_SKILL_RULE_CITATION = (
    "plugins/product-tree/skills/review-changes/SKILL.md:api-surface"
)
FIXTURE_MALFORMED_RULE_CITATION = "record this in ISSUES.md"

# A root agent guide whose one rule section declares the slug the root-rule
# citation names. The repository's own root guides carry no rule section, so
# the root-rule exemplar resolves against a fixture checkout holding this file.
FIXTURE_AGENTS_GUIDE = (
    "# Agent guide\n\n## Critical rules\n\n- ALWAYS: cite a declared rule slug.\n"
)

# One real citation per accepted family, keyed by the family name the
# ``review_result`` module declares in ``RULE_CITATION_FAMILIES``. Each value
# resolves against a checkout, so acceptance exercises the parser's file and
# slug verification, not only its grammar: the root-rule value against the
# fixture checkout ``root_rule_checkout`` writes, every other value against
# this checkout.
RULE_CITATION_EXEMPLARS: dict[str, str] = {
    "spec-assertion": FIXTURE_RULE_CITATION,
    "decision": FIXTURE_ADR_RULE_CITATION,
    "plugin-skill": FIXTURE_SKILL_RULE_CITATION,
    "root-rule": FIXTURE_AGENTS_RULE_CITATION,
}


def root_rule_checkout(directory: pathlib.Path) -> pathlib.Path:
    """Write a fixture checkout whose root ``AGENTS.md`` declares one rule slug.

    The parser finds the repository root as the nearest directory holding
    ``.git``, so the fixture holds an empty ``.git`` directory beside the guide.
    Returns the checkout root.
    """
    (directory / ".git").mkdir()
    (directory / "AGENTS.md").write_text(FIXTURE_AGENTS_GUIDE, encoding="utf-8")
    return directory


def citation_checkout(directory: pathlib.Path) -> pathlib.Path:
    """Write a fixture checkout that resolves every citation family's exemplar.

    The root-rule exemplar resolves against the fixture guide
    ``root_rule_checkout`` writes, and the spec-assertion and decision
    exemplars against copies of the files they cite, at the paths they cite.
    The plugin-skill exemplar resolves through the parser's own installed skill
    tree, whatever the working directory. No file of the live root guides
    enters the checkout. Returns the checkout root.
    """
    checkout = root_rule_checkout(directory)
    for citation in (FIXTURE_RULE_CITATION, FIXTURE_ADR_RULE_CITATION):
        relative = pathlib.PurePosixPath(citation.split(":", 1)[0])
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / relative, target)
    return checkout


def load_review_result_module() -> ModuleType:
    """Load the ``review_result`` policy module via importlib.

    The review-changes scripts ship under ``src/plugins/`` (the authored
    plugin source directory) and are not importable as a package.
    Tests that introspect ``SCHEMA_VERSION``, the ``Severity`` /
    ``Concern`` enums, the frozen ``Finding`` /
    ``ReviewResult`` dataclasses, or the ``parse_json`` /
    ``ReviewResultValidationError`` entry points load the module here.

    Returns the already-loaded module on subsequent calls so the importlib
    loader runs at most once per test session.
    """
    return load_shipped_module("review_result", REVIEW_RESULT_MODULE_PATH)


def run_review_result_with_agent_tokens_file(
    scratch: pathlib.Path, *, tokens: str | None, make_directory: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run a copy of the shipped module beside an agent-tokens file of the given state.

    ``tokens`` is the file's text, or ``None`` for an absent file; ``make_directory`` places a
    directory at the file's path so reading it fails as an unreadable file. The copy sits in
    the installed tree's layout: the sibling skill that owns the loader is copied whole beside
    it, with the data file it loads for itself, and the module's own data file is the state
    under observation. The copy loads in its own interpreter so the import-time load is the
    behavior under observation.
    """
    skills_dir = scratch / SCRIPTS_DIR.parents[1].name
    scripts_dir = skills_dir / SCRIPTS_DIR.parent.name / SCRIPTS_DIR.name
    scripts_dir.mkdir(parents=True)
    shutil.copytree(
        TOKENS_PROVIDER_SCRIPTS_DIR,
        skills_dir / TOKENS_PROVIDER_SCRIPTS_DIR.parent.name / SCRIPTS_DIR.name,
    )
    module = scripts_dir / REVIEW_RESULT_MODULE_PATH.name
    module.write_text(
        REVIEW_RESULT_MODULE_PATH.read_text(encoding="utf-8"), encoding="utf-8"
    )
    stage_agent_tokens_file(scripts_dir, tokens=tokens, make_directory=make_directory)
    return subprocess.run(  # noqa: S603 — the interpreter and the copied module are harness-built
        [sys.executable, "-I", "-B", str(module)],
        capture_output=True,
        text=True,
        check=False,
    )


def load_compute_diff_module() -> ModuleType:
    """Load the ``compute_diff`` script as a module via importlib."""
    return load_shipped_module("compute_diff", COMPUTE_DIFF_SCRIPT)


def load_review_run_module() -> ModuleType:
    """Load the review runner module via importlib."""
    return load_shipped_module("review_run", REVIEW_RUN_SCRIPT)


def _module_main(module: ModuleType) -> Callable[[list[str] | None], int]:
    return cast("Callable[[list[str] | None], int]", module.main)


def run_compute_diff_in_process(
    *,
    repo: pathlib.Path,
    env: dict[str, str],
    args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``compute_diff.main`` in-process with CLI-shaped outputs.

    The script path is still loaded from authored plugin source and the same
    ``main([])`` entry point runs. Running in-process lets coverage observe the
    script's lines while preserving a ``CompletedProcess`` result shape for
    scenario tests.
    """

    module = load_compute_diff_module()
    stdout = io.StringIO()
    stderr = io.StringIO()
    old_cwd = pathlib.Path.cwd()
    script_args = args or []
    argv = [sys.executable, str(COMPUTE_DIFF_SCRIPT), *script_args]
    try:
        os.chdir(repo)
        with (
            patch.dict(os.environ, env, clear=True),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            returncode = _module_main(module)(script_args)
    finally:
        os.chdir(old_cwd)
    return subprocess.CompletedProcess(
        argv,
        returncode,
        stdout=stdout.getvalue(),
        stderr=stderr.getvalue(),
    )


def run_git(*args: str, cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    """Run ``git`` rooted at ``cwd`` with workstation configuration suppressed.

    The invocation blanks global and system config and pins the author and
    committer identity so a synthetic repository never inherits operator
    identity or commit-signing settings.
    """
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    return subprocess.run(  # noqa: S603 — args come from the harness, not user input
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def init_repo_with_branch(repo: pathlib.Path) -> str:
    """Create a synthetic repository with ``main`` and a feature branch.

    The feature branch changes ``README.md``. Returns the base ref name.
    """
    run_git("init", "-q", "-b", "main", str(repo), cwd=pathlib.Path.cwd())
    run_git("config", "commit.gpgsign", "false", cwd=repo)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    (repo / ".gitignore").write_text(SPX_STORE_IGNORE, encoding="utf-8")
    run_git("add", ".gitignore", "README.md", cwd=repo)
    run_git("commit", "-q", "-m", "initial", cwd=repo)
    run_git("switch", "-c", "feature/x", cwd=repo)
    (repo / "README.md").write_text("hello\nworld\n", encoding="utf-8")
    run_git("add", "README.md", cwd=repo)
    run_git("commit", "-q", "-m", "add world", cwd=repo)
    return "main"


def init_work_branch_repo(repo: pathlib.Path, edit: str) -> None:
    """Create a repository whose ``work`` branch has one commit over ``main``.

    The commit writes ``edit`` to ``sample.txt``, which ``main`` holds with
    other content.
    """
    run_git("init", "-q", "-b", "main", str(repo), cwd=pathlib.Path.cwd())
    run_git("config", "commit.gpgsign", "false", cwd=repo)
    (repo / "sample.txt").write_text("base\n", encoding="utf-8")
    (repo / ".gitignore").write_text(SPX_STORE_IGNORE, encoding="utf-8")
    run_git("add", ".gitignore", "sample.txt", cwd=repo)
    run_git("commit", "-q", "-m", "initial", cwd=repo)
    run_git("switch", "-q", "-c", "work", cwd=repo)
    (repo / "sample.txt").write_text(f"{edit}\n", encoding="utf-8")
    run_git("add", "sample.txt", cwd=repo)
    run_git("commit", "-q", "-m", "edit sample", cwd=repo)


def isolated_git_env(cwd: pathlib.Path) -> dict[str, str]:
    """Return a subprocess environment whose git reads no workstation config."""
    return {
        **os.environ,
        "PWD": str(cwd),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }


def runner_env(
    tmp_path: pathlib.Path, repo: pathlib.Path, base_ref: str
) -> tuple[dict[str, str], pathlib.Path]:
    """Return an environment that routes ``review_run.py`` at a recording ``spx``.

    Writes under ``tmp_path/bin`` a shim that appends each invocation's
    arguments and working directory to a fresh record file, then runs the
    ``spx`` build on the path that meets the repository floor. Returns the
    environment and that record path. The caller owns cleanup through the
    ``tmp_path`` fixture.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record_path = tmp_path / "spx-calls.jsonl"
    write_recording_spx(bin_dir)
    env = isolated_git_env(repo)
    env[str(load_compute_diff_module().ENV_BASE_REF)] = base_ref
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env[SPX_RECORD_ENV] = str(record_path)
    return env, record_path


def open_scoped_review_run(
    env: dict[str, str], repo: pathlib.Path, *, unit: str = "README.md"
) -> str:
    """Start a review run and record ``unit`` as examined; return the state path.

    Drives ``review_run.py start`` and ``append-scope`` so a test that judges a
    later verb starts from an opened, fully covered run. A non-zero exit is a
    setup failure and raises with the runner's stderr.
    """
    started = run_script(
        REVIEW_RUN_SCRIPT, "start", "--checkout", str(repo), env=env, cwd=repo
    )
    if started.returncode != 0:
        raise RuntimeError(f"review_run.py start failed: {started.stderr}")
    state_path = str(
        json.loads(started.stdout)[load_review_run_module().START_STATE_PATH]
    )
    scoped = run_script(
        REVIEW_RUN_SCRIPT,
        "append-scope",
        "--state",
        state_path,
        unit,
        env=env,
        cwd=repo,
    )
    if scoped.returncode != 0:
        raise RuntimeError(f"review_run.py append-scope failed: {scoped.stderr}")
    return state_path


class BranchExport(enum.Enum):
    """What the caller exports as the review's branch value."""

    NOTHING = "nothing"
    CHECKED_OUT_BRANCH = "checked-out-branch"
    OTHER_BRANCH = "other-branch"
    HEAD_COMMIT = "head-commit"


class StartedReviewRun(NamedTuple):
    """A started review run: its recorded metadata and the repository facts around it."""

    metadata: dict[str, Any]
    checked_out_branch: str
    head_commit: str
    exported: str | None


def start_review_run_exporting(
    scratch: pathlib.Path, export: BranchExport
) -> StartedReviewRun:
    """Start a review run in a fresh synthetic repository under ``scratch``.

    The exported branch value follows ``export``: nothing, the checked-out branch's name,
    the name of an existing branch that is not checked out (the base branch), or the full
    identity of the head commit. A non-zero exit is a setup failure and raises
    with the runner's stderr.
    """
    scratch.mkdir(parents=True)
    repo = scratch / "repo"
    repo.mkdir()
    base_ref = init_repo_with_branch(repo)
    env, _record_path = runner_env(scratch, repo, base_ref)
    checked_out_branch = run_git(
        "symbolic-ref", "--short", "HEAD", cwd=repo
    ).stdout.strip()
    head_commit = run_git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    exported = {
        BranchExport.NOTHING: None,
        BranchExport.CHECKED_OUT_BRANCH: checked_out_branch,
        BranchExport.OTHER_BRANCH: base_ref,
        BranchExport.HEAD_COMMIT: head_commit,
    }[export]
    if exported is not None:
        env[str(load_review_run_module().ENV_BRANCH)] = exported
    started = run_script(
        REVIEW_RUN_SCRIPT, "start", "--checkout", str(repo), env=env, cwd=repo
    )
    if started.returncode != 0:
        raise RuntimeError(f"review_run.py start failed: {started.stderr}")
    review_run = load_review_run_module()
    state_path = pathlib.Path(json.loads(started.stdout)[review_run.START_STATE_PATH])
    metadata = json.loads(state_path.read_text(encoding="utf-8"))[
        review_run.STATE_METADATA
    ]
    return StartedReviewRun(metadata, checked_out_branch, head_commit, exported)


def run_script(
    script: pathlib.Path,
    *args: str,
    stdin: str | None = None,
    check: bool = False,
    env: dict[str, str] | None = None,
    cwd: pathlib.Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Invoke a script as a subprocess and return the result.

    Captures stdout/stderr in text mode with optional stdin payload and
    optional explicit environment. ``check=False`` is the default so tests can
    inspect returncode explicitly; success-path tests pass ``check=True``.
    """
    return subprocess.run(  # noqa: S603 — script path comes from the harness, not user input
        [sys.executable, "-B", str(script), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=check,
        env=env,
        cwd=cwd,
    )


class RecordedSpx(NamedTuple):
    """What the recording ``spx`` shim saw: each invocation's arguments and directory."""

    calls: list[dict[str, Any]]

    def verbs(self) -> list[str]:
        """The ``spx verification run`` verb of each call, such as ``scope add``."""
        return [" ".join(_verb_words(call[RECORD_ARGS])) for call in self.calls]

    def cwds(self) -> list[str]:
        """The working directory of each call, in order."""
        return [str(call[RECORD_CWD]) for call in self.calls]


def _verb_words(args: list[str]) -> list[str]:
    words: list[str] = []
    for arg in args[2:]:
        if arg.startswith("--"):
            break
        words.append(arg)
    return words


def read_recorded_spx(record_path: pathlib.Path) -> RecordedSpx:
    """Return the shim's records as an observation; an absent file records none."""
    if not record_path.is_file():
        return RecordedSpx([])
    lines = record_path.read_text(encoding="utf-8").splitlines()
    return RecordedSpx([json.loads(line) for line in lines if line.strip()])


def _option(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


def review_run_report(record_path: pathlib.Path, run_token: str) -> dict[str, Any]:
    """Render the review run the recorded ``start`` began, through the floor ``spx``.

    The scope and the checkout come from the recorded ``start`` call; the
    rendered projection is what the run recorded, read back from ``spx``.
    """
    starts = [
        call
        for call in read_recorded_spx(record_path).calls
        if call[RECORD_ARGS][:3] == ["verification", "run", "start"]
    ]
    if len(starts) != 1:
        raise RuntimeError(f"expected one recorded start, found {len(starts)}")
    args = starts[0][RECORD_ARGS]
    rendered = subprocess.run(  # noqa: S603 — the command comes from the harness
        [
            *floor_spx_command(),
            "verification",
            "run",
            "render",
            "--verification-type",
            _option(args, "--verification-type"),
            "--scope-type",
            _option(args, "--scope-type"),
            "--scope",
            _option(args, "--scope"),
            "--run",
            run_token,
        ],
        cwd=starts[0][RECORD_CWD],
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line for line in rendered.stdout.splitlines() if line.strip()]
    return cast("dict[str, Any]", json.loads(lines[-1]))


def run_events(report: dict[str, Any], event_type: str) -> list[dict[str, Any]]:
    """The payload of each event of ``event_type`` in a rendered run, in order."""
    return [
        event[EVENT_DATA].get(EVENT_PAYLOAD, event[EVENT_DATA])
        for event in report[RUN_EVENTS]
        if event[EVENT_TYPE] == event_type
    ]


def run_terminal_status(report: dict[str, Any]) -> str | None:
    """The terminal status a rendered run sealed with, or None while it is open."""
    terminals = [
        event[EVENT_DATA][TERMINAL_STATUS]
        for event in report[RUN_EVENTS]
        if event[EVENT_TYPE] == TERMINAL_EVENT
    ]
    return terminals[-1] if terminals else None


def write_recording_spx(bin_dir: pathlib.Path) -> pathlib.Path:
    """Write an ``spx`` shim that records each invocation, then runs the floor build.

    The shim appends one JSON line holding its arguments and working
    directory to the file the ``SPX_RECORD_PATH`` environment variable names,
    then replaces itself with the ``spx`` build on the path that meets the
    repository floor, so the runner meets the real verification-run contract.
    """
    executable = shutil.which(floor_spx_command()[0])
    if executable is None:
        raise RuntimeError("no spx build on the path meets the repository floor")
    script = bin_dir / "spx"
    script.write_text(
        string.Template(
            """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ[$record_env], "a", encoding="utf-8") as record:
    record.write(json.dumps({$args: sys.argv[1:], $cwd: os.getcwd()}) + "\\n")
os.execv($executable, [$executable, *sys.argv[1:]])
"""
        ).substitute(
            record_env=json.dumps(SPX_RECORD_ENV),
            args=json.dumps(RECORD_ARGS),
            cwd=json.dumps(RECORD_CWD),
            executable=json.dumps(executable),
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def make_review_result_dict(
    *,
    findings: list[dict[str, Any]] | None = None,
    schema_version: int | None = None,
) -> dict[str, Any]:
    """Return a synthetic review-result dict with every required field.

    Default shape: one ``debt``-severity finding under the ``architecture``
    concern. A review carries findings only — no summary, acknowledgement,
    decision, or verdict field — so the dict has exactly ``schema_version``
    and ``findings``. The debt finding carries an ``action`` populated with
    a required change to satisfy the required-field check. The defaults make
    the conforming case the trivial caller; rejection-path tests mutate one
    field on the returned dict to construct each violation.

    ``schema_version`` defaults to the module-level ``SCHEMA_VERSION``
    from the loaded ``review_result`` module so tests automatically pick
    up future bumps without re-asserting the version.
    """
    review_result = load_review_result_module()
    version = (
        schema_version if schema_version is not None else review_result.SCHEMA_VERSION
    )
    if findings is None:
        findings = [
            {
                "id": "F-001",
                "concern": review_result.Concern.ARCHITECTURE,
                "severity": review_result.Severity.DEBT,
                "file": "example.py",
                "line": 10,
                "rule": FIXTURE_RULE_CITATION,
                "message": "The identifier is not descriptive.",
                "action": "Rename the symbol to convey its role.",
            }
        ]
    return {
        "schema_version": version,
        "findings": findings,
    }


def make_finding_dict(**overrides: Any) -> dict[str, Any]:
    """Return one synthetic finding dict with every required field populated.

    The streaming review emits findings one at a time, so the per-finding
    validity gate (``review_result.parse_finding_json``) parses a single
    finding document.
    The default is a ``debt``/``architecture`` finding with a valid rule
    citation; callers pass ``**overrides`` to vary a field or construct a
    rejection-path document.
    """
    review_result = load_review_result_module()
    finding = {
        "id": "F-001",
        "concern": review_result.Concern.ARCHITECTURE,
        "severity": review_result.Severity.DEBT,
        "file": "example.py",
        "line": 10,
        "rule": FIXTURE_RULE_CITATION,
        "message": "The identifier is not descriptive.",
        "action": "Rename the symbol to convey its role.",
    }
    finding.update(overrides)
    return finding
