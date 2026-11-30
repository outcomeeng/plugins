"""Single command surface for review verification runs.

The skill invokes only this runner. The runner owns diff-bundle scratch
storage, every `spx verification run` invocation of a review run, state passing
between verbs, and sealing the run. A review run is a verification run of type
`review` with changeset scope `<base>..<head>`: `start` starts it with the diff
bundle as its input, `append-scope` records one scope unit for a changed file
the reviewer read, `append-finding` records one finding with its disposition,
and `finish` records the runner's one accounting unit, reconciles the run,
seals it with the terminal status its findings give, and prints only the run
token. The sibling-skill modules it imports — the run-journal projection, for
the run metadata keys, and the changeset-scope provider — are reached by the
installed tree's `__file__`-relative layout, the plugin build's contract for
logic one provider skill owns and several consumers execute.

Tested with: the stale-base refusal before any run starts, an unfetchable base
reported as a diagnostic line rather than a traceback, an empty scope refused
before any run starts, the start/append-scope/append-finding/finish round trip
against the `spx` build the gate provisions, a finish refused while
`spx verification run reconcile` reports an unaccounted path, a content-changed
rename whose scope unit at its new path also judges its former path's deletion,
a declared generated extent and a content-unchanged rename accounted for by the
runner's accounting unit without a reviewer scope unit, the declaration read at
the scope's base ref, a relation flagged when the changeset also changes its
sources or generator, a changeset that changes the declaration exempting no
extent, a finding's optional `unit` and `tracked` fields carried verbatim in the
recorded finding's body, the terminal status mapped from the findings'
dispositions, a nonzero `spx` exit propagated with its stderr, a branch value
naming a commit replaced by the checked-out branch as the run's branch
identity, and scratch cleanup: `start` removes its scratch directory on every
failure exit and on any exception after creating it, and each later verb
removes it on every non-zero exit, so a failed verb, a reconciliation refusal
included, ends the runner's state, and `finish` removes it on every exit.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from types import ModuleType
from typing import Any

_HERE = pathlib.Path(__file__).resolve().parent
_SKILL_DIR = _HERE.parent
_SKILLS_DIR = _SKILL_DIR.parent
_REVIEW_PROMPT = pathlib.Path("references") / "review-prompt.md"
_STATE_FILENAME = "state.json"
_EXPECTATIONS_FILENAME = "expectations.json"
_MANIFEST_NAME = "review manifest"
_STATE_NAME = "review runner state"
_DEFAULT_TARGET = "working-diff"
_PARTICIPANTS = ("review",)

ENV_BRANCH = "SPX_VERIFY_BRANCH"
ENV_TARGET_KIND = "SPX_VERIFY_TARGET_KIND"
ENV_PULL_REQUEST_NUMBER = "SPX_VERIFY_PULL_REQUEST_NUMBER"

# The verification run a review records: its type, its scope type, and the
# `spx verification run` verbs the runner issues.
VERIFICATION_TYPE = "review"
SCOPE_TYPE = "changeset"
RUN_START = "start"
RUN_SCOPE_ADD = ("scope", "add")
RUN_FINDING_ADD = ("finding", "add")
RUN_RECONCILE = "reconcile"
RUN_RENDER = "render"
RUN_FINISH = "finish"
EXPECTATIONS_SCHEMA_VERSION = 1

# The terminal statuses a review run seals with, and the finding dispositions
# that decide between them.
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
DISPOSITION_BLOCKING = "BLOCKING"
DISPOSITION_DEBT = "DEBT"
SEVERITY_DISPOSITIONS = {"blocking": DISPOSITION_BLOCKING, "debt": DISPOSITION_DEBT}

# Fields of a review scope unit and a review finding payload, as the
# verification run's review type names them.
UNIT_PATH = "path"
UNIT_COMMIT = "commit"
UNIT_SIDE = "side"
UNIT_COVERAGE = "coverageState"
UNIT_JUDGED_PATHS = "judgedPaths"
UNIT_JUDGED_DELETIONS = "judgedDeletions"
SIDE_RIGHT = "RIGHT"
SIDE_LEFT = "LEFT"
COVERAGE_CLEAN = "clean"
COVERAGE_FINDING = "finding"
FINDING_ORIGINAL_COMMIT = "originalCommit"
FINDING_BODY = "body"
FINDING_METADATA = "finding"
FINDING_DISPOSITION = "disposition"
FINDING_SUMMARY = "summary"

# Fields of the reports `spx verification run` prints.
REPORT_RUN_TOKEN = "runToken"
REPORT_RESOLVED_SCOPE = "resolvedScope"
REPORT_INVENTORY_PATH = "path"
REPORT_CHANGE_KIND = "changeKind"
REPORT_CHANGE_KIND_DELETED = "deleted"
REPORT_CHANGE_KIND_HELD = "held"
REPORT_RECONCILED = "reconciled"
REPORT_UNACCOUNTED = "unaccounted"
REPORT_UNEXPECTED = "unexpected"
REPORT_DRIFTED = "drifted"
REPORT_FINDING_COUNTS = "findingCounts"
REPORT_COUNT_BLOCKING = "blocking"

# Keys of the run-scope record inside the run metadata. ``CHANGED_FILES_KEY`` also
# names the changed-file list in the ``start`` payload.
SCOPE_BASE_REF = "baseRef"
SCOPE_HEAD_REF = "headRef"
CHANGED_FILES_KEY = "changedFiles"
SCOPE_REVIEW_INPUT_SHA256 = "reviewInputSha256"

# Keys of the ``start`` payload. The runner state file shares every key but
# ``START_STATE_PATH`` and ``CHANGED_FILES_KEY``.
START_RUN_TOKEN = "runToken"
START_STATE_PATH = "statePath"
START_DIFF_PATH = "diffPath"
START_MANIFEST_PATH = "manifestPath"
START_GENERATED_EXTENTS = "generatedExtents"
START_RENAMES = "renames"
# Whether the generated-sources declaration changed: a boolean in the ``start``
# payload and the runner state.
DECLARATION_CHANGED_KEY = "generatedDeclarationChanged"
STATE_METADATA = "metadata"
CHECKOUT_ROOT_KEY = "checkoutRoot"
STATE_SCOPE = "scope"
STATE_HEAD_COMMIT = "headCommit"
STATE_INVENTORY = "inventory"
STATE_UNIT_COUNT = "unitCount"
STATE_FINDING_COUNT = "findingCount"


def _load_module(name: str, path: pathlib.Path) -> ModuleType:
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    if not path.is_file():
        raise RuntimeError(
            f"cannot load module {name!r}: {path} does not exist. The sibling "
            "skills (project-run-journal, scope-changeset) must be installed "
            "beside review-changes under the same skills directory; reinstall "
            "the product-tree plugin so every skill is present."
        )
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(
            f"cannot load module {name!r} from {path}: Python found no import "
            "loader for the file. Confirm it is a readable .py module and "
            "reinstall the product-tree plugin if it is damaged."
        )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


compute_diff = _load_module("compute_diff", _HERE / "compute_diff.py")
jp = _load_module(
    "journal_projection",
    _SKILLS_DIR / "project-run-journal" / "scripts" / "journal_projection.py",
)
changeset_scope = _load_module(
    "changeset_scope",
    _SKILLS_DIR / "scope-changeset" / "scripts" / "changeset_scope.py",
)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _digest(value: object, *, length: int | None = None) -> str:
    digest = hashlib.sha256(_json_dumps(value).encode("utf-8")).hexdigest()
    if length is None:
        return digest
    return digest[:length]


def _file_digest(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _review_config_digest() -> str:
    prompt_path = _SKILL_DIR / _REVIEW_PROMPT
    return _digest(
        {
            "skill": "review-changes",
            "runner": "review_run.py",
            "recording": "spx verification run",
            "prompt": {
                "path": str(_REVIEW_PROMPT),
                "sha256": _file_digest(prompt_path),
            },
        }
    )


def _error_text(exc: BaseException) -> str:
    """Return the exception's message, naming its type when the message is empty."""
    return str(exc) or f"{type(exc).__name__} raised with no message"


def _read_json_file(path: pathlib.Path, *, name: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{name} {path} is invalid JSON: {exc.msg} at line {exc.lineno} "
            f"column {exc.colno}. Do not edit the file by hand; start a new "
            "run with `review_run.py start` to regenerate it."
        ) from exc
    except OSError as exc:
        raise ValueError(
            f"cannot read {name} at {path}: {_error_text(exc)}. Pass the path "
            "that `review_run.py start` printed, and confirm the run was not "
            "already ended by `finish` or a failed verb, which remove its "
            "scratch directory."
        ) from exc
    if not isinstance(value, dict):
        raise ValueError(
            f"{name} {path} must be a JSON object, got {type(value).__name__}. "
            "Start a new run with `review_run.py start` to regenerate it."
        )
    return value


def _manifest_changed_files(
    manifest: dict[str, Any], *, path: pathlib.Path
) -> list[str]:
    sections = manifest.get(compute_diff.MANIFEST_SECTIONS)
    if not isinstance(sections, list):
        raise ValueError(
            f"review manifest {path} key 'sections' must be a JSON array, got "
            f"{type(sections).__name__}. Start a new run with "
            "`review_run.py start` to regenerate the manifest."
        )
    changed_files: list[str] = []
    seen: set[str] = set()
    for section_index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise ValueError(
                f"review manifest {path} sections[{section_index}] must be a "
                f"JSON object, got {type(section).__name__}. Start a new run "
                "with `review_run.py start` to regenerate the manifest."
            )
        files = section.get(compute_diff.MANIFEST_SECTION_FILES)
        if not isinstance(files, list):
            raise ValueError(
                f"review manifest {path} sections[{section_index}] key 'files' "
                f"must be a JSON array, got {type(files).__name__}. Start a "
                "new run with `review_run.py start` to regenerate the manifest."
            )
        for file_index, file_value in enumerate(files):
            if not isinstance(file_value, str) or file_value == "":
                raise ValueError(
                    f"review manifest {path} "
                    f"sections[{section_index}].files[{file_index}] must be a "
                    f"non-empty string, got {file_value!r}. Start a new run "
                    "with `review_run.py start` to regenerate the manifest."
                )
            if file_value not in seen:
                seen.add(file_value)
                changed_files.append(file_value)
    return changed_files


def _require_manifest_str(
    manifest: dict[str, Any], key: str, *, path: pathlib.Path
) -> str:
    value = manifest.get(key)
    if not isinstance(value, str) or value == "":
        raise ValueError(
            f"review manifest {path} key {key!r} must be a non-empty string, "
            f"got {value!r}; keys present: {', '.join(sorted(manifest))}. "
            "Start a new run with `review_run.py start` to regenerate the "
            "manifest."
        )
    return value


def _record_list(
    container: dict[str, Any], key: str, *, path: pathlib.Path, name: str
) -> list[dict[str, Any]]:
    """Return ``container[key]`` as a list of JSON objects; absent means empty."""
    value = container.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError(
            f"{name} {path} key {key!r} must be a JSON array of objects, got "
            f"{value!r}. Start a new run with `review_run.py start` to "
            "regenerate it."
        )
    return value


def _target_kind() -> object:
    value = os.environ.get(ENV_TARGET_KIND, "").strip()
    if value == "":
        return jp.JournalTargetKind.BRANCH
    try:
        return jp.JournalTargetKind(value)
    except ValueError as exc:
        accepted = ", ".join(kind.value for kind in jp.JournalTargetKind)
        raise ValueError(
            f"{ENV_TARGET_KIND}={value!r} is not a valid target kind; "
            f"accepted values: {accepted}. Set {ENV_TARGET_KIND} to one of "
            "them or unset it to default to branch."
        ) from exc


def _pull_request_number(target_kind: object) -> int | None:
    value = os.environ.get(ENV_PULL_REQUEST_NUMBER, "").strip()
    if target_kind == jp.JournalTargetKind.PULL_REQUEST:
        if value == "":
            raise ValueError(
                f"{ENV_PULL_REQUEST_NUMBER} is empty while {ENV_TARGET_KIND} is "
                "pull-request; set it to the positive pull request number, "
                "for example 123."
            )
        try:
            number = int(value)
        except ValueError as exc:
            raise ValueError(
                f"{ENV_PULL_REQUEST_NUMBER}={value!r} is not an integer; "
                f"set {ENV_PULL_REQUEST_NUMBER} to the positive pull request "
                "number, for example 123."
            ) from exc
        if number <= 0:
            raise ValueError(
                f"{ENV_PULL_REQUEST_NUMBER}={value!r} must be a positive "
                "integer; set it to the pull request number, for example 123."
            )
        return number
    if value:
        raise ValueError(
            f"{ENV_PULL_REQUEST_NUMBER}={value!r} is set while "
            f"{ENV_TARGET_KIND} is not pull-request; set {ENV_TARGET_KIND} to "
            f"pull-request or unset {ENV_PULL_REQUEST_NUMBER}."
        )
    return None


def _names_commit_not_branch(value: str, repo: pathlib.Path) -> bool:
    """Whether ``value`` resolves to a commit and names no local or remote branch."""
    for namespace in ("refs/heads", "refs/remotes"):
        branch_ref = subprocess.run(  # noqa: S603,S607
            ["git", "show-ref", "--verify", "--quiet", f"{namespace}/{value}"],
            cwd=repo,
            capture_output=True,
            check=False,
        )
        if branch_ref.returncode == 0:
            return False
    resolved = subprocess.run(  # noqa: S603,S607
        ["git", "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        check=False,
    )
    return resolved.returncode == 0


def _branch_identity(repo: pathlib.Path) -> str:
    """The run's branch identity: a branch name, never a commit.

    A branch value in the process environment that names a commit and no
    branch ref, as a commit-range input supplies, yields the checked-out branch.
    """
    exported = os.environ.get(ENV_BRANCH, "").strip()
    if exported and not _names_commit_not_branch(exported, repo):
        return exported
    return str(changeset_scope.detect_current_branch(repo))


def _metadata_from_manifest(
    *, manifest_path: pathlib.Path, started_at: str, target: str
) -> dict[str, Any]:
    repo = pathlib.Path.cwd()
    manifest = _read_json_file(manifest_path, name=_MANIFEST_NAME)
    base_ref = _require_manifest_str(
        manifest, compute_diff.MANIFEST_BASE_REF, path=manifest_path
    )
    head_ref = _require_manifest_str(
        manifest, compute_diff.MANIFEST_HEAD_REF, path=manifest_path
    )
    scope = {
        SCOPE_BASE_REF: base_ref,
        SCOPE_HEAD_REF: head_ref,
        CHANGED_FILES_KEY: _manifest_changed_files(manifest, path=manifest_path),
        SCOPE_REVIEW_INPUT_SHA256: _require_manifest_str(
            manifest, compute_diff.MANIFEST_DIFF_SHA256, path=manifest_path
        ),
    }
    branch_name = _branch_identity(repo)
    target_kind = _target_kind()
    metadata: dict[str, Any] = {
        "target": target,
        jp.RUN_STATE_SCOPE_HASH: _digest(scope, length=12),
        jp.RUN_STATE_BRANCH_NAME: branch_name,
        jp.RUN_STATE_BRANCH_SLUG: str(changeset_scope.branch_slug(branch_name)),
        jp.RUN_STATE_TARGET_KIND: str(target_kind),
        jp.RUN_STATE_HEAD_SHA: str(changeset_scope.commit_oid(head_ref, repo=repo)),
        jp.RUN_STATE_BASE_REF: base_ref,
        jp.RUN_STATE_BASE_SHA: str(changeset_scope.commit_oid(base_ref, repo=repo)),
        jp.RUN_STATE_CONFIG_DIGEST: _review_config_digest(),
        jp.RUN_STATE_PARTICIPANTS: list(_PARTICIPANTS),
        jp.RUN_STATE_SCOPE: scope,
        jp.RUN_STATE_STARTED_AT: started_at,
    }
    pull_request_number = _pull_request_number(target_kind)
    if pull_request_number is not None:
        metadata[jp.RUN_STATE_PULL_REQUEST_NUMBER] = pull_request_number
    return metadata


def _run_spx(*args: str) -> subprocess.CompletedProcess[str]:
    """Run one `spx verification run` verb in the working directory."""
    return subprocess.run(  # noqa: S603,S607
        ["spx", "verification", "run", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _propagate_failure(result: subprocess.CompletedProcess[str]) -> int | None:
    if result.returncode == 0:
        return None
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if not result.stderr.strip():
        sys.stderr.write(
            f"`{shlex.join(str(arg) for arg in result.args)}` exited "
            f"{result.returncode} and wrote nothing to stderr. Run `spx "
            "verification run --help` to confirm the installed spx supports "
            "the verb, and rerun the review from `review_run.py start`.\n"
        )
    return result.returncode or 1


def _report(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """The JSON report a verb prints on its last non-empty stdout line."""
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise ValueError(
            f"`{shlex.join(str(arg) for arg in result.args)}` printed no "
            "report. Confirm the installed spx supports `spx verification "
            "run`, then start a new run with `review_run.py start`."
        )
    try:
        value = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"`{shlex.join(str(arg) for arg in result.args)}` printed invalid "
            f"JSON as its report: {exc.msg} at line {exc.lineno} column "
            f"{exc.colno}. Confirm the installed spx supports `spx "
            "verification run`, then start a new run with `review_run.py "
            "start`."
        ) from exc
    if not isinstance(value, dict):
        raise ValueError(
            f"`{shlex.join(str(arg) for arg in result.args)}` must report a "
            f"JSON object, got {type(value).__name__}. Start a new run with "
            "`review_run.py start`."
        )
    return value


def _started_inventory(
    result: subprocess.CompletedProcess[str], *, base: str, head: str
) -> list[dict[str, str]]:
    """The change inventory the run resolved at start, each path with its kind.

    The paths are the ``resolvedScope`` the start report lists; a path the
    changeset deletes, by git's rename-free comparison of base and head, is
    ``deleted``, and every other path is held at the head.
    """
    resolved = _report(result).get(REPORT_RESOLVED_SCOPE)
    if not isinstance(resolved, list) or not all(
        isinstance(item, str) and item for item in resolved
    ):
        raise ValueError(
            f"`{shlex.join(str(arg) for arg in result.args)}` reported no "
            f"resolvedScope list of paths, got {resolved!r}. Confirm the "
            "installed spx supports changeset-scoped `spx verification run "
            "start`, then rerun `review_run.py start`."
        )
    deleted = subprocess.run(  # noqa: S603,S607
        ["git", "diff", "--no-renames", "--diff-filter=D", "--name-only", "-z", base, head],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    return [
        {
            REPORT_INVENTORY_PATH: path,
            REPORT_CHANGE_KIND: REPORT_CHANGE_KIND_DELETED if path in deleted else REPORT_CHANGE_KIND_HELD,
        }
        for path in resolved
    ]


def _selectors(state: dict[str, Any]) -> list[str]:
    return [
        "--verification-type",
        VERIFICATION_TYPE,
        "--scope-type",
        SCOPE_TYPE,
        "--scope",
        str(state[STATE_SCOPE]),
        "--run",
        str(state[START_RUN_TOKEN]),
    ]


def _confined(scratch_dir: pathlib.Path, name: str) -> pathlib.Path:
    """The file ``name`` inside `scratch_dir`, confined to the temporary-file root.

    The scratch directory is one `start` created under the temporary-file
    root. The path is normalized and checked against that root before any
    write, so neither a value read out of a file nor a crafted directory name
    chooses a destination outside it.
    """
    temp_root = os.path.realpath(tempfile.gettempdir())
    candidate = os.path.normpath(os.path.join(os.path.realpath(scratch_dir), name))
    if not candidate.startswith(temp_root + os.sep):
        raise ValueError(
            f"review runner scratch path {candidate} lies outside the temporary "
            f"root {temp_root}. Start a new run with `review_run.py start`, "
            "which creates its scratch directory under that root."
        )
    return pathlib.Path(candidate)


def _write_json(value: object, scratch_dir: pathlib.Path, name: str) -> pathlib.Path:
    """Write ``value`` as JSON to the file ``name`` in the scratch directory."""
    path = _confined(scratch_dir, name)
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return path


def _read_state(path: pathlib.Path) -> dict[str, Any]:
    state = _read_json_file(path, name=_STATE_NAME)
    for key in (START_RUN_TOKEN, STATE_SCOPE, STATE_HEAD_COMMIT):
        value = state.get(key)
        if not isinstance(value, str) or value == "":
            raise ValueError(
                f"review runner state {path} key {key!r} must be a non-empty "
                f"string, got {value!r}; keys present: "
                f"{', '.join(sorted(state))}. Pass the statePath that "
                "`review_run.py start` printed, or start a new run."
            )
    metadata = state.get(STATE_METADATA)
    if not isinstance(metadata, dict):
        raise ValueError(
            f"review runner state {path} key 'metadata' must be a JSON "
            f"object, got {type(metadata).__name__}; keys present: "
            f"{', '.join(sorted(state))}. Pass the statePath that "
            "`review_run.py start` printed, or start a new run."
        )
    return state


def _inventory(state: dict[str, Any], *, path: pathlib.Path) -> dict[str, str]:
    """The run's change inventory as path to change kind."""
    return {
        str(entry[REPORT_INVENTORY_PATH]): str(entry[REPORT_CHANGE_KIND])
        for entry in _record_list(state, STATE_INVENTORY, path=path, name=_STATE_NAME)
    }


def _changed_files(state: dict[str, Any], *, path: pathlib.Path) -> list[str]:
    scope = state[STATE_METADATA].get(jp.RUN_STATE_SCOPE)
    changed = scope.get(CHANGED_FILES_KEY) if isinstance(scope, dict) else None
    if not isinstance(changed, list) or not all(
        isinstance(item, str) and item for item in changed
    ):
        raise ValueError(
            f"review runner state {path} metadata scope.changedFiles must be a "
            f"list of non-empty strings, got {changed!r}. The state file is "
            "damaged; start a new run with `review_run.py start`."
        )
    return list(changed)


def _former_paths(state: dict[str, Any], *, path: pathlib.Path) -> dict[str, str]:
    """Each renamed path's former path."""
    formers: dict[str, str] = {}
    for record in _record_list(state, START_RENAMES, path=path, name=_STATE_NAME):
        renamed = record.get("path")
        former = record.get("former_path")
        if not isinstance(renamed, str) or not renamed or not isinstance(former, str):
            raise ValueError(
                f"review runner state {path} key 'renames' holds an entry "
                f"with an unusable path or former_path: {record!r}. Start a "
                "new run with `review_run.py start` to regenerate it."
            )
        formers[renamed] = former
    return formers


def _judged(paths: list[str], inventory: dict[str, str]) -> tuple[list[str], list[str]]:
    """Split the inventory paths among ``paths`` into judged files and judged deletions."""
    files = [p for p in paths if inventory.get(p) not in (None, REPORT_CHANGE_KIND_DELETED)]
    deletions = [p for p in paths if inventory.get(p) == REPORT_CHANGE_KIND_DELETED]
    return files, deletions


def _scope_unit(
    *,
    path: str,
    head_commit: str,
    coverage: str,
    judged_files: list[str],
    judged_deletions: list[str],
) -> dict[str, object]:
    unit: dict[str, object] = {
        UNIT_PATH: path,
        UNIT_COMMIT: head_commit,
        UNIT_SIDE: SIDE_LEFT if judged_deletions and not judged_files else SIDE_RIGHT,
        UNIT_COVERAGE: coverage,
    }
    if judged_files:
        unit[UNIT_JUDGED_PATHS] = judged_files
    if judged_deletions:
        unit[UNIT_JUDGED_DELETIONS] = judged_deletions
    return unit


def _record_evidence(
    state: dict[str, Any],
    state_path: pathlib.Path,
    verb: tuple[str, str],
    payload: dict[str, object],
    *,
    counter: str,
    prefix: str,
) -> int:
    """Record one scope unit or finding through the run, then count it in the state."""
    number = int(state.get(counter, 0)) + 1
    key = f"{prefix}-{number}"
    payload_path = _write_json(payload, state_path.parent, f"{key}.json")
    result = _run_spx(
        *verb,
        *_selectors(state),
        "--payload",
        str(payload_path),
        "--idempotency-key",
        key,
    )
    failed = _propagate_failure(result)
    if failed is not None:
        return failed
    state[counter] = number
    _write_json(state, state_path.parent, _STATE_FILENAME)
    return 0


def _finding_payload(raw: dict[str, Any], *, head_commit: str) -> dict[str, object]:
    """The review finding the reviewer's finding object records.

    The body carries every field the reviewer's object holds, verbatim, so the
    recorded finding keeps its rule citation, concern, action, ``unit``, and
    ``tracked``; the summary is its message, and its severity maps to the
    disposition the verification run reads.
    """
    severity = raw.get("severity")
    disposition = SEVERITY_DISPOSITIONS.get(str(severity))
    if disposition is None:
        raise ValueError(
            f"finding severity {severity!r} is not one of "
            f"{', '.join(sorted(SEVERITY_DISPOSITIONS))}. Supply one JSON "
            "object whose severity is blocking or debt."
        )
    message = raw.get("message")
    if not isinstance(message, str) or not message.strip():
        raise ValueError(
            f"finding message must be a non-empty string, got {message!r}. "
            "Supply one JSON object with a message that states the defect."
        )
    payload: dict[str, object] = {
        FINDING_ORIGINAL_COMMIT: head_commit,
        FINDING_BODY: json.dumps(raw, sort_keys=True),
        FINDING_METADATA: {FINDING_DISPOSITION: disposition, FINDING_SUMMARY: message},
    }
    file_value = raw.get("file")
    if isinstance(file_value, str) and file_value:
        payload[UNIT_PATH] = file_value
    return payload


def _read_finding(stdin_text: str) -> dict[str, Any]:
    try:
        raw = json.loads(stdin_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"finding input on stdin is invalid JSON: {exc.msg} at line "
            f"{exc.lineno} column {exc.colno}. Supply one JSON object with "
            "the keys id, concern, severity, file, line, rule, message, and "
            "action."
        ) from exc
    if not isinstance(raw, dict):
        raise ValueError(
            "finding input on stdin must be a JSON object, got "
            f"{type(raw).__name__}. Supply one JSON object with the keys id, "
            "concern, severity, file, line, rule, message, and action."
        )
    return raw


def _accounting_paths(
    state: dict[str, Any], *, path: pathlib.Path
) -> tuple[list[str], list[str]]:
    """The judged files and deletions of the runner's one accounting unit.

    It accounts for each declared generated extent of a relation no changed
    declaration flags, and for each content-unchanged rename under its new path
    with its former path's deletion, each only where the run's change inventory
    lists it.
    """
    inventory = _inventory(state, path=path)
    accounted: list[str] = []
    for extent in _record_list(
        state, START_GENERATED_EXTENTS, path=path, name=_STATE_NAME
    ):
        if extent.get("flagged_reason"):
            continue
        files = extent.get("files")
        if not isinstance(files, list) or not all(
            isinstance(item, str) and item for item in files
        ):
            raise ValueError(
                f"review runner state {path} key 'generatedExtents' holds an "
                f"entry with unusable files: {extent!r}. Start a new run with "
                "`review_run.py start` to regenerate it."
            )
        accounted.extend(files)
    for record in _record_list(state, START_RENAMES, path=path, name=_STATE_NAME):
        if record.get("content_unchanged") is True:
            accounted.extend([str(record["path"]), str(record["former_path"])])
    unique = sorted(set(accounted))
    return _judged(unique, inventory)


def _terminal_status(rendered: dict[str, Any]) -> str:
    counts = rendered.get(REPORT_FINDING_COUNTS)
    blocking = counts.get(REPORT_COUNT_BLOCKING) if isinstance(counts, dict) else None
    if not isinstance(blocking, int):
        raise ValueError(
            "`spx verification run render` reported no blocking finding "
            f"count, got findingCounts {counts!r}. Confirm the installed spx "
            "supports review runs, then start a new run with "
            "`review_run.py start`."
        )
    return STATUS_REJECTED if blocking > 0 else STATUS_APPROVED


def _cleanup_state(state_path: pathlib.Path) -> None:
    scratch_dir = state_path.resolve().parent
    temp_root = pathlib.Path(tempfile.gettempdir()).resolve()
    try:
        scratch_dir.relative_to(temp_root)
    except ValueError:
        return
    if scratch_dir.name.startswith("review-changes-") and scratch_dir.is_dir():
        shutil.rmtree(scratch_dir)


def _checkout_root(value: str | None) -> pathlib.Path:
    """The root of the repository checkout ``value`` names, or ValueError.

    The value is the absolute root of a checkout: Git's top level for that
    directory resolves to the directory itself.
    """
    if value is None or value.strip() == "":
        raise ValueError(
            "start: --checkout is required and names the absolute root of the "
            f"checkout under review; got {value!r}. Pass "
            "`--checkout <absolute checkout root>` and rerun "
            "`review_run.py start`."
        )
    candidate = pathlib.Path(value)
    if not candidate.is_absolute() or not candidate.is_dir():
        raise ValueError(
            f"start: --checkout {value!r} names no repository checkout: it is "
            "not an absolute path to a directory. Pass the absolute root of "
            "the checkout under review and rerun `review_run.py start`."
        )
    top = subprocess.run(  # noqa: S603,S607
        ["git", "rev-parse", "--show-toplevel"],
        cwd=candidate,
        capture_output=True,
        text=True,
        check=False,
    )
    toplevel = top.stdout.strip()
    if top.returncode != 0 or os.path.realpath(toplevel) != os.path.realpath(candidate):
        detail = " | ".join(
            line.strip() for line in top.stderr.splitlines() if line.strip()
        ) or (f"its top level is {toplevel}" if toplevel else "git reported nothing")
        raise ValueError(
            f"start: --checkout {value!r} names no repository checkout root "
            f"({detail}). Pass the absolute root of the checkout under review "
            "and rerun `review_run.py start`."
        )
    return candidate


def _enter_checkout(state: dict[str, Any], *, path: pathlib.Path) -> None:
    """Make the run's checkout root the working directory of every command."""
    root = state.get(CHECKOUT_ROOT_KEY)
    if not isinstance(root, str) or not pathlib.Path(root).is_dir():
        raise ValueError(
            f"review runner state {path} key {CHECKOUT_ROOT_KEY!r} must name "
            f"the checkout root directory, got {root!r}. Pass the statePath "
            "that `review_run.py start` printed, or start a new run."
        )
    os.chdir(root)


def _start(args: argparse.Namespace) -> int:
    started_at = _utc_now()
    try:
        checkout = _checkout_root(args.checkout)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    # Every git and `spx verification run` command of the run runs in the checkout.
    os.chdir(checkout)
    # A head behind the fetched base is refused before any run starts, so no
    # run records a review of a tree that cannot merge. Every other resolution
    # failure reports through the runner's diagnostic line.
    try:
        base_ref = compute_diff.resolve_base_ref()
        # The head resolves to a commit id before the base fetch below, which
        # rewrites FETCH_HEAD, so a head named by that ref survives the fetch.
        head_ref = str(
            changeset_scope.commit_oid(
                compute_diff.resolve_head_ref(), repo=pathlib.Path.cwd()
            )
        )
        changeset_scope.require_current_base(
            base_ref, head_ref, repo=pathlib.Path.cwd()
        )
    except changeset_scope.StaleBaseError as exc:
        json.dump(exc.diagnostic(), sys.stderr, sort_keys=True)
        sys.stderr.write("\n")
        return int(changeset_scope.EXIT_STALE_BASE)
    except subprocess.CalledProcessError as exc:
        detail = " | ".join(
            line.strip() for line in (exc.stderr or "").splitlines() if line.strip()
        )
        sys.stderr.write(
            f"{exc}: {detail or 'git wrote nothing to stderr'}. Check that "
            "the remote is reachable and the base ref exists, then rerun "
            "`review_run.py start`.\n"
        )
        return 1
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"start: cannot resolve the review refs in {pathlib.Path.cwd()}: "
            f"{_error_text(exc)}. Set SPX_VERIFY_BASE_REF and "
            "SPX_VERIFY_HEAD_REF if the defaults do not apply, then rerun "
            "`review_run.py start`.\n"
        )
        return 1
    scratch_dir = pathlib.Path(tempfile.mkdtemp(prefix="review-changes-"))
    started = False
    try:
        summary = compute_diff.write_bundle(
            base_ref=base_ref,
            head_ref=head_ref,
            bundle_dir=scratch_dir,
        )
        manifest_path = pathlib.Path(str(summary[compute_diff.SUMMARY_MANIFEST_PATH]))
        manifest = _read_json_file(manifest_path, name=_MANIFEST_NAME)
        repo = pathlib.Path.cwd()
        if not _manifest_changed_files(manifest, path=manifest_path):
            sys.stderr.write(
                "start: the review scope holds no changed path between base "
                f"commit {changeset_scope.commit_oid(base_ref, repo=repo)} and "
                f"head commit {head_ref}; no verification run was started. "
                f"Check that {compute_diff.ENV_BASE_REF} and "
                f"{compute_diff.ENV_HEAD_REF} name the changeset to review, "
                "then rerun `review_run.py start`.\n"
            )
            return 1
        metadata = _metadata_from_manifest(
            manifest_path=manifest_path,
            started_at=started_at,
            target=args.target,
        )
        scope = f"{metadata[jp.RUN_STATE_BASE_SHA]}..{head_ref}"
        diff_path = str(summary[compute_diff.SUMMARY_DIFF_PATH])
        expectations_path = _write_json(
            {"schemaVersion": EXPECTATIONS_SCHEMA_VERSION},
            scratch_dir,
            _EXPECTATIONS_FILENAME,
        )
        result = _run_spx(
            RUN_START,
            "--verification-type",
            VERIFICATION_TYPE,
            "--scope-type",
            SCOPE_TYPE,
            "--scope",
            scope,
            "--input",
            diff_path,
            "--expect-content-sha256",
            _require_manifest_str(
                manifest, compute_diff.MANIFEST_DIFF_SHA256, path=manifest_path
            ),
            "--expectations",
            str(expectations_path),
        )
        failed = _propagate_failure(result)
        if failed is not None:
            return failed
        run_token = _report(result).get(REPORT_RUN_TOKEN)
        if not isinstance(run_token, str) or run_token == "":
            sys.stderr.write(
                "`spx verification run start` must report a string "
                f"'runToken', got {run_token!r}. Confirm the installed spx "
                "supports changeset-scoped review runs and rerun "
                "`review_run.py start`.\n"
            )
            return 1
        generated_extents = _record_list(
            manifest,
            compute_diff.MANIFEST_GENERATED_EXTENTS,
            path=manifest_path,
            name=_MANIFEST_NAME,
        )
        renames = _record_list(
            manifest,
            compute_diff.MANIFEST_RENAMES,
            path=manifest_path,
            name=_MANIFEST_NAME,
        )
        declaration_changed = (
            manifest.get(compute_diff.MANIFEST_GENERATED_DECLARATION_CHANGED) is True
        )
        state: dict[str, object] = {
            START_RUN_TOKEN: run_token,
            STATE_SCOPE: scope,
            STATE_HEAD_COMMIT: head_ref,
            STATE_INVENTORY: _started_inventory(
                result, base=str(metadata[jp.RUN_STATE_BASE_SHA]), head=head_ref
            ),
            "startedAt": started_at,
            "scratchDir": str(scratch_dir),
            START_DIFF_PATH: diff_path,
            START_MANIFEST_PATH: str(manifest_path),
            STATE_METADATA: metadata,
            CHECKOUT_ROOT_KEY: str(checkout),
            START_GENERATED_EXTENTS: generated_extents,
            DECLARATION_CHANGED_KEY: declaration_changed,
            START_RENAMES: renames,
        }
        state_path = _write_json(state, scratch_dir, _STATE_FILENAME)
        output = {
            START_RUN_TOKEN: run_token,
            START_STATE_PATH: str(state_path),
            START_DIFF_PATH: diff_path,
            START_MANIFEST_PATH: str(manifest_path),
            CHANGED_FILES_KEY: _manifest_changed_files(manifest, path=manifest_path),
            START_GENERATED_EXTENTS: generated_extents,
            DECLARATION_CHANGED_KEY: declaration_changed,
            START_RENAMES: renames,
        }
        json.dump(output, sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
        started = True
        return 0
    except (
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
        TypeError,
        ValueError,
    ) as exc:
        sys.stderr.write(
            f"start: the review run could not be started: {_error_text(exc)}. "
            "The scratch directory was removed; fix the cause and rerun "
            "`review_run.py start`.\n"
        )
        return 1
    finally:
        if not started and scratch_dir.is_dir():
            shutil.rmtree(scratch_dir)


def _append_scope(args: argparse.Namespace) -> int:
    try:
        state = _read_state(args.state)
        _enter_checkout(state, path=args.state)
        changed = _changed_files(state, path=args.state)
        if args.unit not in changed:
            raise ValueError(
                f"{args.unit!r} is no changed file; `append-scope` accepts only "
                f"changed files, which are: {', '.join(sorted(changed))}"
            )
        inventory = _inventory(state, path=args.state)
        paths = [args.unit]
        former = _former_paths(state, path=args.state).get(args.unit)
        if former is not None:
            paths.append(former)
        judged_files, judged_deletions = _judged(paths, inventory)
        unit = _scope_unit(
            path=args.unit,
            head_commit=str(state[STATE_HEAD_COMMIT]),
            coverage=COVERAGE_FINDING if args.finding else COVERAGE_CLEAN,
            judged_files=judged_files,
            judged_deletions=judged_deletions,
        )
        code = _record_evidence(
            state, args.state, RUN_SCOPE_ADD, unit, counter=STATE_UNIT_COUNT, prefix="scope"
        )
    except (OSError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"append-scope: cannot record unit {args.unit!r} using state "
            f"{args.state}: {_error_text(exc)}. The run is ended; start a new "
            "one with `review_run.py start`.\n"
        )
        return 1
    if code != 0:
        return code
    json.dump({"recorded": "scope", "unit": args.unit}, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


def _append_finding(args: argparse.Namespace) -> int:
    try:
        state = _read_state(args.state)
        _enter_checkout(state, path=args.state)
        payload = _finding_payload(
            _read_finding(sys.stdin.read()), head_commit=str(state[STATE_HEAD_COMMIT])
        )
        code = _record_evidence(
            state,
            args.state,
            RUN_FINDING_ADD,
            payload,
            counter=STATE_FINDING_COUNT,
            prefix="finding",
        )
    except (OSError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"append-finding: cannot record the finding using state "
            f"{args.state}: {_error_text(exc)}. The run is ended; start a new "
            "one with `review_run.py start`.\n"
        )
        return 1
    if code != 0:
        return code
    json.dump({"recorded": "finding"}, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


def _finish(args: argparse.Namespace) -> int:
    try:
        state = _read_state(args.state)
        _enter_checkout(state, path=args.state)
        judged_files, judged_deletions = _accounting_paths(state, path=args.state)
        if judged_files or judged_deletions:
            unit = _scope_unit(
                path=(judged_files or judged_deletions)[0],
                head_commit=str(state[STATE_HEAD_COMMIT]),
                coverage=COVERAGE_CLEAN,
                judged_files=judged_files,
                judged_deletions=judged_deletions,
            )
            code = _record_evidence(
                state,
                args.state,
                RUN_SCOPE_ADD,
                unit,
                counter=STATE_UNIT_COUNT,
                prefix="accounting",
            )
            if code != 0:
                return code
        reconciled = _run_spx(RUN_RECONCILE, *_selectors(state))
        reconciliation = _report(reconciled)
        if reconciliation.get(REPORT_RECONCILED) is not True:
            # A rename's former path is accounted for by the scope unit of its
            # new path, so the message names the path the reviewer records.
            renamed_from = {
                former: renamed
                for renamed, former in _former_paths(state, path=args.state).items()
            }
            reported = reconciliation.get(REPORT_UNACCOUNTED) or []
            unaccounted = [
                path
                for path in reported
                if renamed_from.get(str(path)) not in reported
            ]
            unexpected = reconciliation.get(REPORT_UNEXPECTED) or []
            drifted = reconciliation.get(REPORT_DRIFTED) or []
            parts = []
            if unaccounted:
                parts.append(
                    "unaccounted changed paths, which no scope unit records as "
                    f"read: {', '.join(map(str, unaccounted))}"
                )
            if unexpected:
                parts.append(f"judged paths outside the changeset: {', '.join(map(str, unexpected))}")
            if drifted:
                parts.append(f"drifted change entries: {json.dumps(drifted, sort_keys=True)}")
            sys.stderr.write(
                "finish: `spx verification run reconcile` reports the run "
                f"unreconciled, so nothing was sealed: {'; '.join(parts) or reconciled.stdout.strip()}. "
                "The run is ended; start a new run with `review_run.py start`, "
                "call `append-scope` for each changed file after reading it, "
                "and finish again.\n"
            )
            return 1
        rendered = _run_spx(RUN_RENDER, *_selectors(state))
        failed = _propagate_failure(rendered)
        if failed is not None:
            return failed
        status = _terminal_status(_report(rendered))
        sealed = _run_spx(RUN_FINISH, *_selectors(state), "--terminal-status", status)
        failed = _propagate_failure(sealed)
        if failed is not None:
            return failed
        sys.stdout.write(f"{state[START_RUN_TOKEN]}\n")
        return 0
    except (OSError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"finish: cannot finish the run using state {args.state}: "
            f"{_error_text(exc)}. The run is ended; start a new one with "
            "`review_run.py start`.\n"
        )
        return 1


def _run_run_verb(
    handler: Callable[[argparse.Namespace], int], args: argparse.Namespace
) -> int:
    """Run a verb on an open run and remove the run's scratch on every end.

    `finish` ends the run on every exit; `append-scope` and `append-finding`
    end it on a non-zero exit or an unhandled exception and leave it open on
    success.
    """
    code = 1
    try:
        code = handler(args)
        return code
    finally:
        if args.command == "finish" or code != 0:
            _cleanup_state(args.state)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="start a review run")
    start.add_argument("--target", default=_DEFAULT_TARGET)
    start.add_argument(
        "--checkout",
        default=None,
        help="the absolute root of the checkout under review; required",
    )

    append_scope = subparsers.add_parser(
        "append-scope", help="record one changed file the review read"
    )
    append_scope.add_argument("--state", type=pathlib.Path, required=True)
    append_scope.add_argument(
        "--finding",
        action="store_true",
        help="a finding sits in the file; records the unit with coverage finding",
    )
    append_scope.add_argument("unit")

    append_finding = subparsers.add_parser(
        "append-finding", help="record one finding read from stdin"
    )
    append_finding.add_argument("--state", type=pathlib.Path, required=True)

    finish = subparsers.add_parser(
        "finish", help="reconcile, seal the run, and print its token"
    )
    finish.add_argument("--state", type=pathlib.Path, required=True)

    args = parser.parse_args(argv)
    # Paths the caller passes read against its own working directory, before a
    # verb moves into the run's checkout.
    if hasattr(args, "state"):
        args.state = args.state.absolute()
    if args.command == "start":
        return _start(args)
    handlers = {
        "append-scope": _append_scope,
        "append-finding": _append_finding,
        "finish": _finish,
    }
    return _run_run_verb(handlers[args.command], args)


if __name__ == "__main__":
    raise SystemExit(main())
