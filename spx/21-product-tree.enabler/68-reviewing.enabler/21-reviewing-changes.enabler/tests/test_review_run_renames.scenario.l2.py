"""Scenario tests for renamed files in ``review_run.py``.

Covers the scenarios in ``../reviewing-changes.md`` that govern renames:

1. A rename with unchanged content lists the file once under its new path with its former
   path recorded; ``finish`` accounts for it in the runner's one ``clean`` accounting
   unit, the new path judged and the former path's deletion judged, with no reviewer
   scope unit for it.
2. A rename with content changes needs a reviewer scope unit under the new path,
   exactly as any other changed file.

The tests are ``l2`` because they spawn ``git`` and the runner against synthetic git
repositories under ``tmp_path``.
"""

from __future__ import annotations

import pathlib

from outcomeeng_testing.generators.reviewing_changes_runs import (
    modified_rename_case,
    pure_rename_case,
)
from outcomeeng_testing.harnesses.reviewing_changes_runs import (
    build_changeset_repo,
    finish_changeset_review,
    nodes_mentioning,
    review_run,
    run_state_listing,
    start_changeset_review,
    units_by_recorder,
)


class TestRenameScenarios:
    def test_pure_rename_is_listed_once_and_needs_no_review_event(
        self, tmp_path: pathlib.Path
    ) -> None:
        case = pure_rename_case()
        repo = tmp_path / "repo"
        base_ref = build_changeset_repo(
            repo, declaration=None, changed_paths=[case.companion_path], rename=case
        )
        started = start_changeset_review(tmp_path / "run", repo, base_ref)

        changed = started.start_payload[review_run.CHANGED_FILES_KEY]
        assert sorted(changed) == sorted([case.new_path, case.companion_path])
        assert changed.count(case.new_path) == 1
        assert nodes_mentioning(
            [started.manifest, run_state_listing(started)],
            case.new_path,
            case.old_path,
        )

        finished = finish_changeset_review(started, scope=[case.companion_path])

        assert finished.finished.returncode == 0, finished.finished.stderr
        reviewer, accounting = units_by_recorder(finished.report)
        assert [unit[review_run.UNIT_PATH] for unit in reviewer] == [case.companion_path]
        assert len(accounting) == 1
        assert accounting[0][review_run.UNIT_COVERAGE] == "clean"
        assert accounting[0][review_run.UNIT_JUDGED_PATHS] == [case.new_path]
        assert accounting[0][review_run.UNIT_JUDGED_DELETIONS] == [case.old_path]
        assert finished.status == "approved"

    def test_rename_with_content_changes_needs_a_reviewer_scope_unit(
        self, tmp_path: pathlib.Path
    ) -> None:
        case = modified_rename_case()
        repo = tmp_path / "repo"
        base_ref = build_changeset_repo(
            repo, declaration=None, changed_paths=[case.companion_path], rename=case
        )

        unexamined = finish_changeset_review(
            start_changeset_review(tmp_path / "unexamined-run", repo, base_ref),
            scope=[case.companion_path],
        )
        assert unexamined.finished.returncode != 0
        assert case.new_path in unexamined.finished.stderr
        assert case.old_path not in unexamined.finished.stderr

        scoped = finish_changeset_review(
            start_changeset_review(tmp_path / "scoped-run", repo, base_ref),
            scope=[case.companion_path, case.new_path],
        )
        assert scoped.finished.returncode == 0, scoped.finished.stderr
        reviewer, accounting = units_by_recorder(scoped.report)
        assert [unit[review_run.UNIT_PATH] for unit in reviewer] == [
            case.companion_path,
            case.new_path,
        ]
        assert accounting == []
