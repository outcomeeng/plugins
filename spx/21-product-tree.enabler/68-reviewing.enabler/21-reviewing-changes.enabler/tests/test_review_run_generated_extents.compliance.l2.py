"""Compliance test for region-bounded outputs in ``review_run.py start``.

NEVER: the runner treats a relation's region-bounded output (a ``file`` with ``begin``
and ``end`` markers) as a declared generated extent. Each violating case declares a
region-bounded output beside a whole-file relation, so the whole-file extent proves the
declaration is read while the region-bounded file must stay ordinary: ``finish`` refuses
to seal while it carries no reviewer scope unit and seals once it carries one. The runner and ``git`` run as real subprocesses over synthetic repositories under
``tmp_path``, hence ``l2``.
"""

from __future__ import annotations

import pathlib

import pytest

from outcomeeng_testing.generators.reviewing_changes_runs import (
    RegionOutputCase,
    region_output_cases,
)
from outcomeeng_testing.harnesses.reviewing_changes_runs import (
    build_changeset_repo,
    compute_diff,
    finish_changeset_review,
    nodes_mentioning,
    render_generated_sources,
    run_state_listing,
    start_changeset_review,
    units_by_recorder,
    without_keys,
)


@pytest.mark.parametrize(
    "case", list(region_output_cases()), ids=lambda case: case.label
)
def test_region_bounded_output_stays_an_ordinary_changed_file(
    case: RegionOutputCase, tmp_path: pathlib.Path
) -> None:
    repo = tmp_path / "repo"
    base_ref = build_changeset_repo(
        repo,
        declaration=render_generated_sources([case.region, case.control]),
        changed_paths=[case.region_path, case.control_extent],
    )

    started = start_changeset_review(tmp_path / "unscoped-run", repo, base_ref)
    listing = run_state_listing(started)
    manifest = without_keys(started.manifest, compute_diff.MANIFEST_SECTIONS)
    assert nodes_mentioning(listing, case.control_extent, case.control.regenerate)
    assert not nodes_mentioning(listing, case.region_path)
    assert not nodes_mentioning(manifest, case.region_path)
    assert not nodes_mentioning(listing, case.region.regenerate)
    assert not nodes_mentioning(manifest, case.region.regenerate)

    unscoped = finish_changeset_review(started)
    assert unscoped.finished.returncode != 0
    assert case.region_path in unscoped.finished.stderr
    assert case.control_extent not in unscoped.finished.stderr

    assert unscoped.status is None

    scoped = finish_changeset_review(
        start_changeset_review(tmp_path / "scoped-run", repo, base_ref),
        scope=[case.region_path],
    )
    assert scoped.finished.returncode == 0, scoped.finished.stderr
    reviewer, _accounting = units_by_recorder(scoped.report)
    assert [unit["path"] for unit in reviewer] == [case.region_path]
    assert scoped.status == "approved"
