"""End-to-end scenario tests for the review-changes script chain.

Covers the Scenario clauses in ``../reviewing-changes.md`` that govern
how ``compute_diff.py`` resolves refs and how the runner records a review:

1. ``SPX_VERIFY_BASE_REF`` env set -> env value is used as ``base_ref``.
2. No env + ``refs/remotes/origin/HEAD`` resolves -> derived from that symbolic
   ref, stripped of the prefix.
3. No source available -> non-zero exit; stderr names the env and git sources.
4. ``SPX_VERIFY_HEAD_REF`` env set -> env value is used as ``head_ref``.
5. No ``SPX_VERIFY_HEAD_REF`` env -> ``HEAD`` is used as ``head_ref``.
6. ``start`` starts a verification run of type ``review`` with changeset scope;
   ``append-scope`` and ``append-finding`` record a scope unit and a finding;
   ``finish`` reconciles, seals, and prints only the run token, or refuses to
   seal while a changed path is unaccounted.

The universal claims over the runner — the disposition-to-status mapping and the
raw-token-only output of ``finish`` — live in the sibling mapping and
conformance files.

The tests are ``l2`` because they spawn ``git``, Python subprocesses, and the
``spx`` build the gate provisions against synthetic git repositories seeded
under ``tmp_path``; they do not depend on remote services or credentials.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess

import pytest

from outcomeeng_testing.harnesses.changeset_scope import (
    ORIGIN_HEAD_SYMBOLIC_REF,
    ORIGIN_TRACKING_REF_PREFIX,
    build_stale_local_base_repo,
)
from outcomeeng_testing.generators.reviewing_changes_runs import pure_rename_case
from outcomeeng_testing.harnesses.reviewing_changes import (
    COMPUTE_DIFF_SCRIPT,
    FINDING_EVENT,
    REVIEW_RUN_SCRIPT,
    init_repo_with_branch,
    isolated_git_env,
    make_finding_dict,
    read_recorded_spx,
    review_run_report,
    run_compute_diff_in_process,
    run_events,
    run_git,
    run_script,
    run_terminal_status,
    runner_env,
)

from outcomeeng_testing.harnesses.reviewing_changes_runs import (
    build_changeset_repo,
    compute_diff,
    finish_changeset_review,
    review_run,
    start_changeset_review,
    units_by_recorder,
)

CHANGED_FILE = "README.md"


def _option(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


@pytest.mark.skipif(
    not REVIEW_RUN_SCRIPT.exists(),
    reason="review_run.py is not yet present.",
)
class TestReviewRunnerBoundary:
    """The public runner records a verification run and returns only its token."""

    def test_start_starts_a_review_run_and_finish_seals_it_with_its_finding(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_ref = init_repo_with_branch(repo)
        env, record_path = runner_env(tmp_path, repo, base_ref)

        started = run_script(
            REVIEW_RUN_SCRIPT, "start", "--checkout", str(repo), env=env, cwd=repo
        )
        assert started.returncode == 0, started.stderr
        start_payload = json.loads(started.stdout)
        for key in (
            review_run.START_RUN_TOKEN,
            review_run.START_STATE_PATH,
            review_run.START_DIFF_PATH,
            review_run.START_MANIFEST_PATH,
        ):
            assert start_payload[key]
        assert start_payload[review_run.CHANGED_FILES_KEY] == [CHANGED_FILE]
        start_args = read_recorded_spx(record_path).calls[0]["args"]
        base = run_git("rev-parse", base_ref, cwd=repo).stdout.strip()
        head = run_git("rev-parse", "HEAD", cwd=repo).stdout.strip()
        assert start_args[:3] == ["verification", "run", "start"]
        assert _option(start_args, "--verification-type") == "review"
        assert _option(start_args, "--scope-type") == "changeset"
        assert _option(start_args, "--scope") == f"{base}..{head}"
        assert _option(start_args, "--input") == start_payload[review_run.START_DIFF_PATH]

        state_path = start_payload[review_run.START_STATE_PATH]
        scoped = run_script(
            REVIEW_RUN_SCRIPT, "append-scope", "--state", state_path, CHANGED_FILE,
            env=env, cwd=repo,
        )
        assert scoped.returncode == 0, scoped.stderr
        finding = make_finding_dict(file=CHANGED_FILE, line=2)
        appended = run_script(
            REVIEW_RUN_SCRIPT, "append-finding", "--state", state_path,
            stdin=json.dumps(finding), env=env, cwd=repo,
        )
        assert appended.returncode == 0, appended.stderr
        finished = run_script(
            REVIEW_RUN_SCRIPT, "finish", "--state", state_path, env=env, cwd=repo
        )
        assert finished.returncode == 0, finished.stderr

        assert finished.stdout == f"{start_payload[review_run.START_RUN_TOKEN]}\n"
        assert pathlib.Path(state_path).exists() is False
        assert (
            pathlib.Path(start_payload[review_run.START_DIFF_PATH]).parent.exists()
            is False
        )
        assert read_recorded_spx(record_path).verbs() == [
            "start",
            "scope add",
            "finding add",
            "reconcile",
            "render",
            "finish",
        ]
        report = review_run_report(record_path, finished.stdout.strip())
        reviewer, accounting = units_by_recorder(report)
        assert [unit[review_run.UNIT_JUDGED_PATHS] for unit in reviewer] == [
            [CHANGED_FILE]
        ]
        assert accounting == []
        recorded = run_events(report, FINDING_EVENT)
        assert len(recorded) == 1
        assert recorded[0]["finding"]["disposition"] == "DEBT"
        assert json.loads(recorded[0]["body"])["id"] == finding["id"]
        assert run_terminal_status(report) == "approved"

    def test_runner_refuses_to_seal_before_every_changed_file_has_a_scope_unit(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_ref = init_repo_with_branch(repo)
        env, record_path = runner_env(tmp_path, repo, base_ref)

        started = run_script(
            REVIEW_RUN_SCRIPT, "start", "--checkout", str(repo), env=env, cwd=repo
        )
        assert started.returncode == 0, started.stderr
        start_payload = json.loads(started.stdout)

        finished = run_script(
            REVIEW_RUN_SCRIPT,
            "finish",
            "--state",
            start_payload[review_run.START_STATE_PATH],
            env=env,
            cwd=repo,
        )
        assert finished.returncode == 1
        assert CHANGED_FILE in finished.stderr
        assert "unaccounted" in finished.stderr

        assert "finish" not in read_recorded_spx(record_path).verbs()
        report = review_run_report(record_path, start_payload[review_run.START_RUN_TOKEN])
        assert run_terminal_status(report) is None
        assert (
            pathlib.Path(start_payload[review_run.START_STATE_PATH]).exists() is False
        )
        assert (
            pathlib.Path(start_payload[review_run.START_DIFF_PATH]).parent.exists()
            is False
        )

    def test_runner_removes_scratch_when_append_finding_fails(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_ref = init_repo_with_branch(repo)
        env, _record_path = runner_env(tmp_path, repo, base_ref)

        started = run_script(
            REVIEW_RUN_SCRIPT, "start", "--checkout", str(repo), env=env, cwd=repo
        )
        assert started.returncode == 0, started.stderr
        start_payload = json.loads(started.stdout)
        assert pathlib.Path(start_payload[review_run.START_STATE_PATH]).exists() is True

        appended = run_script(
            REVIEW_RUN_SCRIPT,
            "append-finding",
            "--state",
            start_payload[review_run.START_STATE_PATH],
            stdin="not json",
            env=env,
            cwd=repo,
        )
        assert appended.returncode == 1
        assert (
            pathlib.Path(start_payload[review_run.START_STATE_PATH]).exists() is False
        )
        assert (
            pathlib.Path(start_payload[review_run.START_DIFF_PATH]).parent.exists()
            is False
        )

    def test_runner_refusal_names_only_unaccounted_non_rename_files(
        self, tmp_path: pathlib.Path
    ) -> None:
        case = pure_rename_case()
        repo = tmp_path / "repo"
        base_ref = build_changeset_repo(
            repo, declaration=None, changed_paths=[case.companion_path], rename=case
        )
        started = start_changeset_review(tmp_path / "run", repo, base_ref)

        finished = finish_changeset_review(started)

        assert finished.finished.returncode == 1
        assert case.companion_path in finished.finished.stderr
        assert case.new_path not in finished.finished.stderr
        assert case.old_path not in finished.finished.stderr
        assert finished.status is None
        reviewer, _accounting = units_by_recorder(finished.report)
        assert reviewer == []
        assert (
            pathlib.Path(started.start_payload[review_run.START_STATE_PATH]).exists()
            is False
        )


def _set_origin_head(repo: pathlib.Path, branch: str) -> None:
    """Manually set ``refs/remotes/origin/HEAD`` without needing a real remote.

    The synthetic repo has no remote; ``git symbolic-ref`` lets us point
    ``refs/remotes/origin/HEAD`` directly at a local branch so
    ``compute_diff``'s strict origin-HEAD derivation has something to find.
    """
    tracking_ref = f"{ORIGIN_TRACKING_REF_PREFIX}{branch}"
    run_git("symbolic-ref", ORIGIN_HEAD_SYMBOLIC_REF, tracking_ref, cwd=repo)
    # The symbolic ref above only exists if the target ref exists too.
    # Mirror the local branch's tip into the remote-tracking namespace.
    rev = run_git("rev-parse", branch, cwd=repo).stdout.strip()
    run_git("update-ref", tracking_ref, rev, cwd=repo)


@pytest.mark.skipif(
    not COMPUTE_DIFF_SCRIPT.exists(),
    reason="compute_diff.py is not yet present.",
)
class TestComputeDiffBaseRefDerivation:
    """compute_diff.py resolves base_ref from env -> git, in that order."""

    def _setup_repo(self, tmp_path: pathlib.Path) -> tuple[pathlib.Path, str]:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_ref = init_repo_with_branch(repo)
        return repo, base_ref

    def _run_compute_diff(
        self, repo: pathlib.Path, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return run_compute_diff_in_process(repo=repo, env=env)

    def test_env_base_ref_works(self, tmp_path: pathlib.Path) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref
        result = self._run_compute_diff(repo, env)
        assert result.returncode == 0, result.stderr
        assert "README.md" in result.stdout

    def test_includes_committed_staged_unstaged_and_untracked_diffs(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref

        (repo / "STAGED.md").write_text("staged\n", encoding="utf-8")
        run_git("add", "STAGED.md", cwd=repo)
        (repo / "README.md").write_text("hello\nworld\nunstaged\n", encoding="utf-8")
        (repo / "UNTRACKED.md").write_text("untracked\n", encoding="utf-8")

        result = self._run_compute_diff(repo, env)
        assert result.returncode == 0, result.stderr
        assert "### Committed diff" in result.stdout
        assert "### Staged diff" in result.stdout
        assert "### Unstaged diff" in result.stdout
        assert "### Untracked files" in result.stdout
        assert "world" in result.stdout
        assert "STAGED.md" in result.stdout
        assert "unstaged" in result.stdout
        assert "UNTRACKED.md" in result.stdout
        assert "untracked" in result.stdout

    def test_bundle_dir_writes_random_access_diff_and_manifest(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref
        bundle_dir = tmp_path / "review-input"

        (repo / "STAGED.md").write_text("staged\n", encoding="utf-8")
        run_git("add", "STAGED.md", cwd=repo)
        (repo / "README.md").write_text("hello\nworld\nunstaged\n", encoding="utf-8")
        (repo / "UNTRACKED.md").write_text("untracked\n", encoding="utf-8")

        result = run_compute_diff_in_process(
            repo=repo,
            env=env,
            args=["--bundle-dir", str(bundle_dir)],
        )
        assert result.returncode == 0, result.stderr
        summary = json.loads(result.stdout)
        diff_path = pathlib.Path(summary[compute_diff.SUMMARY_DIFF_PATH])
        manifest_path = pathlib.Path(summary[compute_diff.SUMMARY_MANIFEST_PATH])
        assert diff_path == bundle_dir / compute_diff.BUNDLE_DIFF_FILENAME
        assert manifest_path == bundle_dir / compute_diff.BUNDLE_MANIFEST_FILENAME
        assert diff_path.is_file()
        assert manifest_path.is_file()

        diff_text = diff_path.read_text(encoding="utf-8")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        diff_bytes = diff_text.encode("utf-8")
        assert summary[compute_diff.SUMMARY_DIFF_BYTES] == len(diff_bytes)
        assert summary[compute_diff.SUMMARY_SECTION_COUNT] == 4
        assert (
            manifest[compute_diff.MANIFEST_SCHEMA_VERSION_KEY]
            == compute_diff.MANIFEST_SCHEMA_VERSION
        )
        assert manifest[compute_diff.MANIFEST_BASE_REF] == base_ref
        assert manifest[compute_diff.MANIFEST_HEAD_REF] == compute_diff.DEFAULT_HEAD_REF
        assert (
            manifest[compute_diff.MANIFEST_DIFF_PATH]
            == compute_diff.BUNDLE_DIFF_FILENAME
        )
        assert (
            manifest[compute_diff.MANIFEST_DIFF_SHA256]
            == hashlib.sha256(diff_bytes).hexdigest()
        )
        section_titles = [
            section[compute_diff.MANIFEST_SECTION_TITLE]
            for section in manifest[compute_diff.MANIFEST_SECTIONS]
        ]
        assert section_titles == [
            compute_diff.DIFF_SECTION_COMMITTED,
            compute_diff.DIFF_SECTION_STAGED,
            compute_diff.DIFF_SECTION_UNSTAGED,
            compute_diff.DIFF_SECTION_UNTRACKED,
        ]
        files_by_section = {
            section[compute_diff.MANIFEST_SECTION_TITLE]: section[
                compute_diff.MANIFEST_SECTION_FILES
            ]
            for section in manifest[compute_diff.MANIFEST_SECTIONS]
        }
        assert files_by_section[compute_diff.DIFF_SECTION_COMMITTED] == ["README.md"]
        assert files_by_section[compute_diff.DIFF_SECTION_STAGED] == ["STAGED.md"]
        assert files_by_section[compute_diff.DIFF_SECTION_UNSTAGED] == ["README.md"]
        assert files_by_section[compute_diff.DIFF_SECTION_UNTRACKED] == ["UNTRACKED.md"]
        for section in manifest[compute_diff.MANIFEST_SECTIONS]:
            byte_start = section[compute_diff.MANIFEST_SECTION_BYTE_START]
            byte_length = section[compute_diff.MANIFEST_SECTION_BYTE_LENGTH]
            start_line = section[compute_diff.MANIFEST_SECTION_START_LINE]
            line_count = section[compute_diff.MANIFEST_SECTION_LINE_COUNT]
            section_text = diff_bytes[byte_start : byte_start + byte_length].decode(
                "utf-8"
            )
            section_lines = section_text.splitlines()
            manifest_line_slice = diff_text.splitlines()[
                start_line - 1 : start_line - 1 + line_count
            ]
            assert (
                section["start_line"]
                == diff_bytes[: section["byte_start"]].decode("utf-8").count("\n") + 1
            )
            assert section["line_count"] == len(section_lines)
            assert manifest_line_slice == section_lines
            assert section_text.startswith(f"### {section['title']}")

    def test_bundle_dir_rejects_existing_file(self, tmp_path: pathlib.Path) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref
        bundle_file = tmp_path / "review-input"
        bundle_file.write_text("not a directory\n", encoding="utf-8")

        result = run_compute_diff_in_process(
            repo=repo,
            env=env,
            args=["--bundle-dir", str(bundle_file)],
        )

        assert result.returncode == 1
        assert "--bundle-dir exists and is not a directory" in result.stderr

    def test_bundle_dir_rejects_paths_inside_git_worktree(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref

        result = run_compute_diff_in_process(
            repo=repo,
            env=env,
            args=["--bundle-dir", str(repo / ".review-input")],
        )

        assert result.returncode == 1
        assert "--bundle-dir must be outside the git worktree" in result.stderr
        assert not (repo / ".review-input").exists()

    def test_git_origin_head_works_without_changes_or_env(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, base_ref = self._setup_repo(tmp_path)
        _set_origin_head(repo, base_ref)
        env = isolated_git_env(repo)
        env.pop("SPX_VERIFY_BASE_REF", None)
        result = self._run_compute_diff(repo, env)
        assert result.returncode == 0, result.stderr
        assert "README.md" in result.stdout

    def test_aborts_when_no_source_yields_base_ref(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, _base_ref = self._setup_repo(tmp_path)
        env = isolated_git_env(repo)
        env.pop("SPX_VERIFY_BASE_REF", None)
        # No env; no origin/HEAD symbolic ref.
        result = self._run_compute_diff(repo, env)
        assert result.returncode != 0
        # The error must name every source so the operator can pick one.
        for token in ("SPX_VERIFY_BASE_REF", "origin/HEAD"):
            assert token in result.stderr, (
                f"stderr should name {token!r}; got: {result.stderr!r}"
            )


def _add_secondary_branch(repo: pathlib.Path, branch: str, filename: str) -> None:
    """Create ``branch`` off ``main`` carrying a single distinct file commit.

    The resulting branch differs from ``feature/x`` so a diff against ``main``
    over the secondary branch surfaces the unique filename rather than the
    feature/x payload — that is the signal the head_ref tests assert on.
    Returns to ``feature/x`` so subsequent commands run from the same HEAD
    the other tests assume.
    """
    run_git("switch", "main", cwd=repo)
    run_git("switch", "-c", branch, cwd=repo)
    (repo / filename).write_text("secondary branch content\n", encoding="utf-8")
    run_git("add", filename, cwd=repo)
    run_git("commit", "-q", "-m", f"add {filename} on {branch}", cwd=repo)
    run_git("switch", "feature/x", cwd=repo)


@pytest.mark.skipif(
    not COMPUTE_DIFF_SCRIPT.exists(),
    reason="compute_diff.py is not yet present.",
)
class TestComputeDiffHeadRefDerivation:
    """compute_diff.py resolves head_ref from env -> literal HEAD.

    Asserts the parallel precedence chain to TestComputeDiffBaseRefDerivation
    so the spec's new head_ref scenarios carry executed evidence. A secondary
    branch with its own distinct filename gives each scenario a falsifiable
    signal: when head_ref selects the secondary branch, the diff surfaces
    that file; when head_ref defaults to literal HEAD (feature/x), it does
    not.
    """

    def _setup_repo_with_secondary(
        self, tmp_path: pathlib.Path
    ) -> tuple[pathlib.Path, str, str]:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_ref = init_repo_with_branch(repo)
        secondary = "feature/y"
        _add_secondary_branch(repo, secondary, "SECONDARY.md")
        return repo, base_ref, secondary

    def _run_compute_diff(
        self, repo: pathlib.Path, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return run_compute_diff_in_process(repo=repo, env=env)

    def test_env_head_ref_selects_alternate_head(self, tmp_path: pathlib.Path) -> None:
        repo, base_ref, secondary = self._setup_repo_with_secondary(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref
        env["SPX_VERIFY_HEAD_REF"] = secondary
        result = self._run_compute_diff(repo, env)
        assert result.returncode == 0, result.stderr
        # head_ref pointed at the secondary branch — its file appears, not
        # feature/x's README change. This is what distinguishes head_ref
        # selection from the default-HEAD behaviour.
        assert "SECONDARY.md" in result.stdout
        assert "world" not in result.stdout

    def test_head_ref_defaults_to_literal_head_when_no_source(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo, base_ref, _secondary = self._setup_repo_with_secondary(tmp_path)
        env = isolated_git_env(repo)
        env[compute_diff.ENV_BASE_REF] = base_ref
        env.pop("SPX_VERIFY_HEAD_REF", None)
        # No SPX_VERIFY_HEAD_REF; HEAD is feature/x, so the diff must surface
        # feature/x's payload, not secondary's SECONDARY.md.
        result = self._run_compute_diff(repo, env)
        assert result.returncode == 0, result.stderr
        assert "world" in result.stdout
        assert "SECONDARY.md" not in result.stdout


@pytest.mark.skipif(
    not COMPUTE_DIFF_SCRIPT.exists(),
    reason="compute_diff.py is not yet present.",
)
class TestComputeDiffStaleLocalBase:
    """A git-derived base scopes against origin/<base>, not a stale local ref.

    Reproduces the multi-worktree staleness bug: the feature branch holds a
    commit already merged into ``origin/main`` while the local ``main`` ref lags
    behind it. With no ``SPX_VERIFY_BASE_REF``, ``compute_diff`` auto-derives
    the base from ``origin/HEAD``; the derived base must resolve to the
    remote-tracking ref ``origin/main`` so the already-merged commit stays out
    of the diff. Diffing against the bare local ``main`` would re-include it.
    """

    def test_git_derived_base_excludes_already_merged_commit(
        self, tmp_path: pathlib.Path
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        stale = build_stale_local_base_repo(repo)
        env = isolated_git_env(stale.repo)
        env.pop("SPX_VERIFY_BASE_REF", None)

        result = run_compute_diff_in_process(repo=stale.repo, env=env)
        assert result.returncode == 0, result.stderr
        # The feature change is in scope; the already-merged commit is not —
        # auto-derivation must scope against origin/<base>, not the stale local
        # ref.
        assert stale.feature_file in result.stdout
        assert stale.merged_file not in result.stdout
