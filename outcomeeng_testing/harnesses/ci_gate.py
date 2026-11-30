"""Harness-owned CI gate workflow parsing for compliance tests."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import yaml

from outcomeeng.validation import VALIDATION_STEPS
from outcomeeng.validation.ci_gate import (
    CHECKOUT_ACTION_PREFIX,
    CHECKOUT_REF_KEY,
    CHECKOUT_REPOSITORY_KEY,
    CONDITION_KEY,
    CONTINUE_ON_ERROR_KEY,
    GATE_PUSH_EVENT,
    PROJECT_TABLE_KEY,
    PUSH_BRANCHES_KEY,
    REQUIRES_PYTHON_KEY,
    SETUP_PYTHON_VERSION_KEY,
    STEP_ENV_KEY,
    STEP_NAME_KEY,
    STEP_RUN_KEY,
    WORKFLOW_ON_KEY,
    ENV_REFERENCE_PATTERN,
    JOB_ENV_KEY,
    JOB_STEPS_KEY,
    STEP_USES_KEY,
    STEP_WITH_KEY,
    WORKFLOW_JOBS_KEY,
    GATE_JOB_NAME,
    JOB_TIMEOUT_KEY,
    SPX_COMMIT_ENVIRONMENT,
    SPX_REPOSITORY,
    PYTHON_SETUP_STEP_NAME,
    REUSABLE_WORKFLOW_CALL_KEY,
    WORKFLOW_FILE_GLOBS,
    JOB_NEEDS_KEY,
    REVIEW_OUTCOME_JOB_NAME,
    REVIEW_WORKFLOW_FILE,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
WORKFLOW_DIRECTORY: Final = REPO_ROOT / ".github" / "workflows"
GATE_WORKFLOW: Final = WORKFLOW_DIRECTORY / "check.yml"


def workflow_paths(directory: Path | None = None) -> tuple[Path, ...]:
    """Return every workflow file in a directory, across both YAML extensions."""
    source = WORKFLOW_DIRECTORY if directory is None else directory
    return tuple(
        sorted(path for glob in WORKFLOW_FILE_GLOBS for path in source.glob(glob))
    )


PROJECT_METADATA: Final = REPO_ROOT / "pyproject.toml"


@dataclass(frozen=True)
class CiToolchainObservation:
    """Raw job environment, action, command, and step-environment observations."""

    job_environment: frozenset[str]
    action_references: tuple[str, ...]
    run_commands: tuple[str, ...]
    step_environments: tuple[tuple[str, frozenset[str]], ...]


@dataclass(frozen=True)
class GateTriggerObservation:
    """Events and push branches the gate workflow declares."""

    events: frozenset[str]
    push_branches: tuple[str, ...]


@dataclass(frozen=True)
class GateStepObservation:
    """One gate step's condition, soft-pass surface, and shell body."""

    name: str
    run: str
    shell_lines: tuple[str, ...]
    continue_on_error: str | None
    has_condition: bool


@dataclass(frozen=True)
class GateJobObservation:
    """The gate job's own condition, soft-pass, and completion-bound surface."""

    has_condition: bool
    continue_on_error: str | None
    timeout_minutes: str | None


@dataclass(frozen=True)
class WorkflowJobObservation:
    """One workflow job's identity, call kind, and declared completion bound."""

    workflow: str
    job: str
    calls_reusable_workflow: bool
    timeout_minutes: str | None


@dataclass(frozen=True)
class ReviewOutcomeStepObservation:
    """One step of the review-outcome job: its environment, body, and soft-pass surface."""

    environment: dict[str, str]
    run: str
    shell_lines: tuple[str, ...]
    continue_on_error: str | None
    has_condition: bool


@dataclass(frozen=True)
class ReviewOutcomeJobObservation:
    """The review-outcome job of the review workflow, or its absence."""

    present: bool
    needs: tuple[str, ...]
    condition: str | None
    continue_on_error: str | None
    calls_reusable_workflow: bool
    steps: tuple[ReviewOutcomeStepObservation, ...]


@dataclass(frozen=True)
class SpxSourceObservation:
    """The spx commit pin and every repository checkout the gate job declares."""

    commit_pin: str | None
    checkouts: tuple[tuple[str | None, str | None], ...]


@dataclass(frozen=True)
class SpxRevisionPinObservation:
    """Every `outcomeeng/spx` revision pin the workflow files in a directory declare."""

    revisions: frozenset[str]
    pin_variables: frozenset[str]
    checkout_count: int


@dataclass(frozen=True)
class GatePythonObservation:
    """Python versions the workflow provisions and the project declares."""

    workflow_version: str
    project_version: str


CI_GATE_FIXTURES: Final = REPO_ROOT / "outcomeeng_testing" / "fixtures" / "ci_gate"


def gate_fixture_path(name: str) -> Path:
    """Return the path to an inert violating- or conforming-workflow fixture."""
    return CI_GATE_FIXTURES / name


def workflow(workflow_path: Path | None = None) -> dict[str, Any]:
    source = GATE_WORKFLOW if workflow_path is None else workflow_path
    return cast(
        "dict[str, Any]",
        yaml.load(source.read_text(), Loader=yaml.BaseLoader),
    )


def gate_job(workflow_data: dict[str, Any]) -> dict[str, Any]:
    return cast("dict[str, Any]", workflow_data[WORKFLOW_JOBS_KEY][GATE_JOB_NAME])


def gate_steps(workflow_data: dict[str, Any]) -> list[dict[str, Any]]:
    return cast("list[dict[str, Any]]", gate_job(workflow_data)[JOB_STEPS_KEY])


def setup_python_version(workflow_data: dict[str, Any]) -> str:
    setup_step = next(
        step
        for step in gate_steps(workflow_data)
        if step.get(STEP_NAME_KEY) == PYTHON_SETUP_STEP_NAME
    )
    return cast("str", setup_step[STEP_WITH_KEY][SETUP_PYTHON_VERSION_KEY])


def required_python_version() -> str:
    metadata = tomllib.loads(PROJECT_METADATA.read_text())
    requires_python = cast("str", metadata[PROJECT_TABLE_KEY][REQUIRES_PYTHON_KEY])
    return requires_python.removeprefix(">=")


def shell_lines(run: str) -> list[str]:
    return [
        line.strip()
        for line in run.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def observe_gate_triggers(workflow_path: Path | None = None) -> GateTriggerObservation:
    """Return the events and push branches the gate workflow declares."""
    on_section = cast("dict[str, object]", workflow(workflow_path)[WORKFLOW_ON_KEY])
    push_section = cast("dict[str, object]", on_section.get(GATE_PUSH_EVENT, {}))
    return GateTriggerObservation(
        events=frozenset(on_section),
        push_branches=tuple(cast("list[str]", push_section.get(PUSH_BRANCHES_KEY, []))),
    )


def observe_gate_run_commands(workflow_path: Path | None = None) -> tuple[str, ...]:
    """Return every normalized `run:` body the gate job declares."""
    return tuple(
        cast("str", step[STEP_RUN_KEY]).strip()
        for step in gate_steps(workflow(workflow_path))
        if STEP_RUN_KEY in step
    )


def observe_validation_step_argvs() -> frozenset[tuple[str, ...]]:
    """Return the argv of every step the full validation recipe composes."""
    return frozenset(step.argv for step in VALIDATION_STEPS)


def observe_ci_toolchain(
    workflow_path: Path | None = None,
) -> CiToolchainObservation:
    """Return the workflow surfaces that provision and authenticate gate tools."""
    workflow_data = workflow(workflow_path)
    env = cast("dict[str, str]", gate_job(workflow_data).get(JOB_ENV_KEY, {}))
    steps = gate_steps(workflow_data)
    runs = tuple(
        cast("str", step[STEP_RUN_KEY]) for step in steps if STEP_RUN_KEY in step
    )
    return CiToolchainObservation(
        job_environment=frozenset(env),
        action_references=tuple(
            cast("str", step[STEP_USES_KEY]) for step in steps if STEP_USES_KEY in step
        ),
        run_commands=runs,
        step_environments=tuple(
            (
                cast("str", step.get(STEP_NAME_KEY, "")),
                frozenset(cast("dict[str, str]", step.get(STEP_ENV_KEY, {}))),
            )
            for step in steps
        ),
    )


def observe_gate_python_versions(
    workflow_path: Path | None = None,
) -> GatePythonObservation:
    """Return the workflow-provisioned and project-declared Python versions."""
    return GatePythonObservation(
        workflow_version=setup_python_version(workflow(workflow_path)),
        project_version=required_python_version(),
    )


def observe_gate_steps(
    workflow_path: Path | None = None,
) -> tuple[GateStepObservation, ...]:
    """Return each gate step's condition, soft-pass surface, and shell body."""
    observations: list[GateStepObservation] = []
    for step in gate_steps(workflow(workflow_path)):
        run = cast("str", step.get(STEP_RUN_KEY, ""))
        observations.append(
            GateStepObservation(
                name=cast("str", step.get(STEP_NAME_KEY, "")),
                run=run,
                shell_lines=tuple(shell_lines(run)),
                continue_on_error=cast("str | None", step.get(CONTINUE_ON_ERROR_KEY)),
                has_condition=CONDITION_KEY in step,
            )
        )
    return tuple(observations)


def observe_gate_job(workflow_path: Path | None = None) -> GateJobObservation:
    """Return the gate job's own condition, soft-pass, and completion bound."""
    job = gate_job(workflow(workflow_path))
    return GateJobObservation(
        has_condition=CONDITION_KEY in job,
        continue_on_error=cast("str | None", job.get(CONTINUE_ON_ERROR_KEY)),
        timeout_minutes=cast("str | None", job.get(JOB_TIMEOUT_KEY)),
    )


def observe_workflow_jobs(
    workflow_directory: Path | None = None,
) -> tuple[WorkflowJobObservation, ...]:
    """Return every job this repository declares in its own workflow files."""
    directory = WORKFLOW_DIRECTORY if workflow_directory is None else workflow_directory
    observations: list[WorkflowJobObservation] = []
    for path in workflow_paths(directory):
        jobs = cast("dict[str, Any]", workflow(path).get(WORKFLOW_JOBS_KEY) or {})
        observations.extend(
            WorkflowJobObservation(
                workflow=path.name,
                job=job_id,
                calls_reusable_workflow=REUSABLE_WORKFLOW_CALL_KEY in job,
                timeout_minutes=cast("str | None", job.get(JOB_TIMEOUT_KEY)),
            )
            for job_id, job in jobs.items()
        )
    return tuple(observations)


def observe_review_outcome_job(
    workflow_path: Path | None = None,
) -> ReviewOutcomeJobObservation:
    """Return the review workflow's review-outcome job, or an absent observation."""
    source = (
        WORKFLOW_DIRECTORY / REVIEW_WORKFLOW_FILE
        if workflow_path is None
        else workflow_path
    )
    jobs = cast("dict[str, Any]", workflow(source).get(WORKFLOW_JOBS_KEY) or {})
    job = cast("dict[str, Any] | None", jobs.get(REVIEW_OUTCOME_JOB_NAME))
    if job is None:
        return ReviewOutcomeJobObservation(
            present=False,
            needs=(),
            condition=None,
            continue_on_error=None,
            calls_reusable_workflow=False,
            steps=(),
        )
    needs = job.get(JOB_NEEDS_KEY, [])
    steps: list[ReviewOutcomeStepObservation] = []
    for step in cast("list[dict[str, Any]]", job.get(JOB_STEPS_KEY) or []):
        run = cast("str", step.get(STEP_RUN_KEY, ""))
        steps.append(
            ReviewOutcomeStepObservation(
                environment=cast("dict[str, str]", step.get(STEP_ENV_KEY) or {}),
                run=run,
                shell_lines=tuple(shell_lines(run)),
                continue_on_error=cast("str | None", step.get(CONTINUE_ON_ERROR_KEY)),
                has_condition=CONDITION_KEY in step,
            )
        )
    return ReviewOutcomeJobObservation(
        present=True,
        needs=(needs,) if isinstance(needs, str) else tuple(needs),
        condition=cast("str | None", job.get(CONDITION_KEY)),
        continue_on_error=cast("str | None", job.get(CONTINUE_ON_ERROR_KEY)),
        calls_reusable_workflow=REUSABLE_WORKFLOW_CALL_KEY in job,
        steps=tuple(steps),
    )


def observe_spx_source(workflow_path: Path | None = None) -> SpxSourceObservation:
    """Return the spx commit pin and the (repository, ref) of each checkout step."""
    job = gate_job(workflow(workflow_path))
    env = cast("dict[str, str]", job.get(JOB_ENV_KEY, {}))
    checkouts = tuple(
        (
            cast("dict[str, str]", step.get(STEP_WITH_KEY, {})).get(
                CHECKOUT_REPOSITORY_KEY
            ),
            cast("dict[str, str]", step.get(STEP_WITH_KEY, {})).get(CHECKOUT_REF_KEY),
        )
        for step in gate_steps(workflow(workflow_path))
        if CHECKOUT_ACTION_PREFIX in cast("str", step.get(STEP_USES_KEY, ""))
    )
    return SpxSourceObservation(
        commit_pin=env.get(SPX_COMMIT_ENVIRONMENT), checkouts=checkouts
    )


def observe_spx_revision_pins(
    workflow_directory: Path | None = None,
) -> SpxRevisionPinObservation:
    """Return each revision and job variable that pins a checkout of `outcomeeng/spx`."""
    directory = WORKFLOW_DIRECTORY if workflow_directory is None else workflow_directory
    revisions: set[str] = set()
    variables: set[str] = set()
    checkout_count = 0
    for path in workflow_paths(directory):
        for job in cast(
            "dict[str, Any]", workflow(path).get(WORKFLOW_JOBS_KEY) or {}
        ).values():
            env = cast("dict[str, str]", job.get(JOB_ENV_KEY, {}))
            for step in cast("list[dict[str, Any]]", job.get(JOB_STEPS_KEY, [])):
                inputs = cast("dict[str, str]", step.get(STEP_WITH_KEY, {}))
                if inputs.get(CHECKOUT_REPOSITORY_KEY) != SPX_REPOSITORY:
                    continue
                checkout_count += 1
                reference = inputs.get(CHECKOUT_REF_KEY, "")
                named = ENV_REFERENCE_PATTERN.fullmatch(reference)
                if named is None:
                    revisions.add(reference)
                else:
                    variables.add(named.group(1))
                    revisions.add(env.get(named.group(1), reference))
    return SpxRevisionPinObservation(
        revisions=frozenset(revisions),
        pin_variables=frozenset(variables),
        checkout_count=checkout_count,
    )
