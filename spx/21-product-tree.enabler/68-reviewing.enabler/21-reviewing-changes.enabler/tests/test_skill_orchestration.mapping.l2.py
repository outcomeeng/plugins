"""Mapping evidence for the review runner's terminal status and finding fields.

Covers two Mappings in ``../reviewing-changes.md``: ``terminal-status``, under
which ``review_run.py finish`` maps the dispositions of a reconciled run's
findings to the terminal status it seals with; and ``unit-and-tracked``, under
which ``review_run.py append-finding`` carries a finding payload's optional
``unit`` and ``tracked`` fields onto the finding it records through
``spx verification run finding add`` and ``finish`` gives a ``tracked`` ``debt``
finding the terminal status an untracked one gets.

The expected statuses are the spec's table rows; the observed run is read back
from the ``spx`` build the gate provisions, so the test is ``l2``.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from outcomeeng_testing.harnesses.reviewing_changes import (
    FINDING_EVENT,
    REVIEW_RUN_SCRIPT,
    init_repo_with_branch,
    make_finding_dict,
    open_scoped_review_run,
    review_run_report,
    run_events,
    run_script,
    run_terminal_status,
    runner_env,
)

# The ``terminal-status`` table: each case's finding severities and the
# terminal status the spec maps them to.
TERMINAL_STATUS_CASES = {
    "none": ((), "approved"),
    "debt-only": (("debt", "debt"), "approved"),
    "blocking": (("blocking",), "rejected"),
    "blocking-debt": (("blocking", "debt"), "rejected"),
}


def _finish_with_findings(
    tmp_path: pathlib.Path, findings: list[dict]
) -> tuple[dict, list[dict]]:
    """Run a review that records ``findings``; return the rendered run and its findings."""
    repo = tmp_path / "repo"
    repo.mkdir()
    base_ref = init_repo_with_branch(repo)
    env, record_path = runner_env(tmp_path, repo, base_ref)
    state_path = open_scoped_review_run(env, repo)
    for finding in findings:
        appended = run_script(
            REVIEW_RUN_SCRIPT,
            "append-finding",
            "--state",
            state_path,
            stdin=json.dumps(finding),
            env=env,
            cwd=repo,
        )
        assert appended.returncode == 0, appended.stderr
    finished = run_script(
        REVIEW_RUN_SCRIPT, "finish", "--state", state_path, env=env, cwd=repo
    )
    assert finished.returncode == 0, finished.stderr
    report = review_run_report(record_path, finished.stdout.strip())
    return report, run_events(report, FINDING_EVENT)


@pytest.mark.parametrize(
    ("severities", "expected_status"),
    list(TERMINAL_STATUS_CASES.values()),
    ids=list(TERMINAL_STATUS_CASES),
)
def test_finish_seals_the_status_the_findings_dispositions_map_to(
    tmp_path: pathlib.Path, severities: tuple[str, ...], expected_status: str
) -> None:
    findings = [
        make_finding_dict(
            id=f"finding-{index}", file="README.md", line=2, severity=severity
        )
        for index, severity in enumerate(severities)
    ]

    report, recorded = _finish_with_findings(tmp_path, findings)

    assert len(recorded) == len(severities)
    assert run_terminal_status(report) == expected_status


# The ``unit-and-tracked`` table: both fields set, ``unit`` alone, or neither,
# with ``tracked`` set both ways where it is present. A field the payload holds
# reaches the recorded finding verbatim; a field it lacks is absent there.
@pytest.mark.parametrize(
    "optional_fields",
    [
        {"unit": "Reviewing Changes", "tracked": True},
        {"unit": "Reviewing Changes", "tracked": False},
        {"unit": "Reviewing Changes"},
        {},
    ],
    ids=["both-set-tracked", "both-set-untracked", "unit-only", "both-absent"],
)
def test_append_finding_carries_unit_and_tracked_and_a_tracked_debt_seals_approved(
    tmp_path: pathlib.Path, optional_fields: dict
) -> None:
    finding = make_finding_dict(
        file="README.md", line=2, severity="debt", **optional_fields
    )

    report, recorded = _finish_with_findings(tmp_path, [finding])

    assert len(recorded) == 1
    data = json.loads(recorded[0]["body"])
    for field in ("unit", "tracked"):
        assert (field in data) is (field in optional_fields)
        if field in optional_fields:
            assert data[field] == optional_fields[field]
    assert run_terminal_status(report) == "approved"
