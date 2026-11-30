"""Source-owned CI quality-gate toolchain contract."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from outcomeeng.validation.selected_gate import RECIPE_CHECK_FULL

GATE_JOB_NAME: Final = "check"
PYTHON_SETUP_STEP_NAME: Final = "Set up Python"
PINNED_VERSION_ENVIRONMENT_SUFFIX: Final = "_VERSION"
GATE_PULL_REQUEST_EVENT: Final = "pull_request"
GATE_PUSH_EVENT: Final = "push"
GATE_PUSH_BRANCH: Final = "main"
JUST_BINARY: Final = "just"
GATE_RECIPE_COMMAND: Final = f"{JUST_BINARY} {RECIPE_CHECK_FULL}"
CODEX_API_KEY_ENVIRONMENT: Final = "OPENAI_API_KEY"
DISCOVERY_AUTH_MODE_ENVIRONMENT: Final = "SUBAGENT_DISCOVERY_AUTH_MODE"
SPX_REPOSITORY: Final = "outcomeeng/spx"
SPX_COMMIT_ENVIRONMENT: Final = "SPX_COMMIT"
SPX_CHECKOUT_REFERENCE: Final = f"${{{{ env.{SPX_COMMIT_ENVIRONMENT} }}}}"
CHECKOUT_ACTION_PREFIX: Final = "actions/checkout@"
STEP_USES_KEY: Final = "uses"
STEP_WITH_KEY: Final = "with"
CHECKOUT_REPOSITORY_KEY: Final = "repository"
CHECKOUT_PATH_KEY: Final = "path"
CHECKOUT_REF_KEY: Final = "ref"
SETUP_PYTHON_VERSION_KEY: Final = "python-version"
STEP_NAME_KEY: Final = "name"
STEP_RUN_KEY: Final = "run"
STEP_ENV_KEY: Final = "env"
CONDITION_KEY: Final = "if"
CONTINUE_ON_ERROR_KEY: Final = "continue-on-error"
WORKFLOW_ON_KEY: Final = "on"
PUSH_BRANCHES_KEY: Final = "branches"
PROJECT_TABLE_KEY: Final = "project"
REQUIRES_PYTHON_KEY: Final = "requires-python"
WORKFLOW_JOBS_KEY: Final = "jobs"
JOB_ENV_KEY: Final = "env"
JOB_STEPS_KEY: Final = "steps"
ENV_REFERENCE_PATTERN: Final = re.compile(r"\$\{\{\s*env\.(\w+)\s*\}\}")
CONTINUE_ON_ERROR_FALSY: Final = (None, "false")
FAIL_FAST_PREAMBLE: Final = "set -euo pipefail"
TRAP_COMMAND_PREFIX: Final = "trap "
SOFT_PASS_SHELL_SNIPPETS: Final = (
    "|| true",
    "|| :",
    "|| exit 0",
    "set +e",
    "exit 0",
    "if !",
)


@dataclass(frozen=True)
class CiToolRequirement:
    """One tool the CI gate must provision and optionally verify."""

    version_environment: str | None
    provision_fragment: str
    verification_fragment: str | None


@dataclass(frozen=True)
class CiStepEnvironmentRequirement:
    """One environment variable required by a named CI gate step."""

    step_name: str
    environment_name: str


CI_TOOL_REQUIREMENTS: Final = (
    CiToolRequirement("UV_VERSION", "astral-sh/setup-uv@", None),
    CiToolRequirement(None, "oven-sh/setup-bun@", None),
    CiToolRequirement(
        "JUST_VERSION",
        "casey/just/releases/download/${JUST_VERSION}",
        "just --version",
    ),
    CiToolRequirement(
        "ACTIONLINT_VERSION",
        "rhysd/actionlint/releases/download/v${ACTIONLINT_VERSION}",
        "actionlint -version",
    ),
    CiToolRequirement(
        "SHELLCHECK_VERSION",
        "koalaman/shellcheck/releases/download/v${SHELLCHECK_VERSION}",
        "shellcheck --version",
    ),
    CiToolRequirement(
        "CLAUDE_CLI_VERSION",
        "@anthropic-ai/claude-code@${CLAUDE_CLI_VERSION}",
        "claude --version",
    ),
    CiToolRequirement(
        "CODEX_CLI_VERSION",
        "@openai/codex@${CODEX_CLI_VERSION}",
        "codex --version",
    ),
    CiToolRequirement(
        "DPRINT_VERSION",
        "dprint@${DPRINT_VERSION}",
        "dprint --version",
    ),
    CiToolRequirement(None, "pnpm run build", "spx --version"),
    CiToolRequirement(None, "actions/checkout@", None),
    CiToolRequirement(None, "actions/setup-python@", None),
    CiToolRequirement(None, "actions/setup-node@", None),
)
CI_STEP_ENVIRONMENT_REQUIREMENTS: Final[tuple[CiStepEnvironmentRequirement, ...]] = ()
RETIRED_SPX_VERSION_ENVIRONMENT: Final = "SPX_VERSION"
FULL_COMMIT_SHA_PATTERN: Final = r"[0-9a-f]{40}"
MAXIMUM_JOB_TIMEOUT_MINUTES: Final = 30
REUSABLE_WORKFLOW_CALL_KEY: Final = "uses"
JOB_TIMEOUT_KEY: Final = "timeout-minutes"
WORKFLOW_FILE_GLOBS: Final = ("*.yml", "*.yaml")
REVIEW_WORKFLOW_FILE: Final = "product-tree-review.yml"
REVIEW_CALLER_JOB_NAME: Final = "product-tree-review"
REVIEW_OUTCOME_JOB_NAME: Final = "review-outcome"
JOB_NEEDS_KEY: Final = "needs"
REVIEW_OUTCOME_CONDITION: Final = (
    f"always() && (needs.{REVIEW_CALLER_JOB_NAME}.result == 'success'"
    f" || needs.{REVIEW_CALLER_JOB_NAME}.result == 'failure')"
)
INNER_REVIEW_JOB_ENVIRONMENT: Final = "REVIEW_JOB"
INNER_REVIEW_JOB_NAME: Final = f"{REVIEW_CALLER_JOB_NAME} / {REVIEW_CALLER_JOB_NAME}"
REVIEWER_ENVIRONMENT: Final = "REVIEWER"
REVIEW_IDENTITY: Final = "claude[bot]"
REVIEW_RUN_JOBS_ENDPOINT: Final = (
    "repos/$REPO/actions/runs/$RUN_ID/attempts/$RUN_ATTEMPT/jobs"
)
REVIEW_OUTCOME_ENDPOINTS: Final = (
    "repos/$REPO/issues/$PR_NUMBER/comments",
    "repos/$REPO/pulls/$PR_NUMBER/reviews",
)
REVIEW_OUTCOME_IDENTITY_FILTER: Final = f".user.login == env.{REVIEWER_ENVIRONMENT}"
REVIEW_OUTCOME_START_FILTERS: Final = (
    ".created_at >= env.STARTED_AT",
    ".submitted_at >= env.STARTED_AT",
)
SKIPPED_REVIEW_TEST: Final = '[[ "$conclusion" == "skipped" ]]'
NO_OUTCOME_TEST: Final = "(( comments + reviews == 0 ))"
FAILING_EXIT: Final = "exit 1"
PASSING_EXIT: Final = "exit 0"


__all__ = [
    "CHECKOUT_ACTION_PREFIX",
    "CHECKOUT_PATH_KEY",
    "CHECKOUT_REF_KEY",
    "ENV_REFERENCE_PATTERN",
    "JOB_ENV_KEY",
    "JOB_STEPS_KEY",
    "WORKFLOW_JOBS_KEY",
    "CHECKOUT_REPOSITORY_KEY",
    "STEP_USES_KEY",
    "STEP_WITH_KEY",
    "CI_STEP_ENVIRONMENT_REQUIREMENTS",
    "CODEX_API_KEY_ENVIRONMENT",
    "DISCOVERY_AUTH_MODE_ENVIRONMENT",
    "CI_TOOL_REQUIREMENTS",
    "FULL_COMMIT_SHA_PATTERN",
    "RETIRED_SPX_VERSION_ENVIRONMENT",
    "SPX_CHECKOUT_REFERENCE",
    "SPX_COMMIT_ENVIRONMENT",
    "SPX_REPOSITORY",
    "CONTINUE_ON_ERROR_FALSY",
    "JOB_TIMEOUT_KEY",
    "MAXIMUM_JOB_TIMEOUT_MINUTES",
    "REUSABLE_WORKFLOW_CALL_KEY",
    "FAIL_FAST_PREAMBLE",
    "GATE_JOB_NAME",
    "GATE_PULL_REQUEST_EVENT",
    "GATE_PUSH_BRANCH",
    "GATE_PUSH_EVENT",
    "GATE_RECIPE_COMMAND",
    "JUST_BINARY",
    "PINNED_VERSION_ENVIRONMENT_SUFFIX",
    "PYTHON_SETUP_STEP_NAME",
    "SOFT_PASS_SHELL_SNIPPETS",
    "TRAP_COMMAND_PREFIX",
    "WORKFLOW_FILE_GLOBS",
    "REVIEW_WORKFLOW_FILE",
    "REVIEW_CALLER_JOB_NAME",
    "REVIEW_OUTCOME_JOB_NAME",
    "JOB_NEEDS_KEY",
    "REVIEW_OUTCOME_CONDITION",
    "INNER_REVIEW_JOB_ENVIRONMENT",
    "INNER_REVIEW_JOB_NAME",
    "REVIEWER_ENVIRONMENT",
    "REVIEW_IDENTITY",
    "REVIEW_RUN_JOBS_ENDPOINT",
    "REVIEW_OUTCOME_ENDPOINTS",
    "REVIEW_OUTCOME_IDENTITY_FILTER",
    "REVIEW_OUTCOME_START_FILTERS",
    "SKIPPED_REVIEW_TEST",
    "NO_OUTCOME_TEST",
    "FAILING_EXIT",
    "PASSING_EXIT",
    "CiStepEnvironmentRequirement",
    "CiToolRequirement",
]
