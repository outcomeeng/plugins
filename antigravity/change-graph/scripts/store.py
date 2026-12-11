"""Change Store operations interface, declared-store resolution, and recording adapter."""

from __future__ import annotations

import copy
import importlib.util
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.parse import urlparse

_SCRIPTS_DIR = Path(__file__).resolve().parent


def _load_sibling(stem: str) -> Any:
    mod_name = f"_change_graph_{stem}"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    path = _SCRIPTS_DIR / f"{stem}.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load sibling module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


if TYPE_CHECKING:
    from runtime import CommandRunner, default_runner
else:
    _rt = _load_sibling("runtime")
    CommandRunner = _rt.CommandRunner
    default_runner = _rt.default_runner

STORE_CONFIG_REL: Final = Path("spx") / "local" / "changes.md"
DEFAULT_BODY_SIZE_LIMIT: Final = 65_536

MATURITIES: Final[tuple[str, ...]] = ("Proposed", "Framed", "Sliced", "Applicable")
LIFECYCLES: Final[tuple[str, ...]] = (
    "Available",
    "Submitted",
    "Refining",
    "Applying",
    "Verifying",
    "Applied",
    "Abandoned",
)
OPEN_LIFECYCLES: Final[tuple[str, ...]] = (
    "Available",
    "Submitted",
    "Refining",
    "Applying",
    "Verifying",
)
PRIORITIES: Final[tuple[str, ...]] = ("Critical", "Urgent", "Normal", "Deferred")
PRIMARY_VALUES: Final[tuple[str, ...]] = (
    "Offering",
    "Quality",
    "Capability",
    "Safety",
)
INVESTMENTS: Final[tuple[str, ...]] = ("Harvest", "Shield", "Frontier", "Seed")
TRANSITION_KINDS: Final[tuple[str, ...]] = (
    "claim",
    "release",
    "submit",
    "advance",
    "lower",
    "applied",
    "abandoned",
)
ERROR_CODES: Final[frozenset[str]] = frozenset(
    {
        "stale_revision",
        "store_unrecognized",
        "store_option_mismatch",
        "partial_read",
        "invalid_state",
        "forbidden_store_mutation",
    }
)
DRAFT_METADATA_KEYS: Final[tuple[str, ...]] = (
    "title",
    "product",
    "maturity",
    "lifecycle",
    "parent",
    "predecessors",
    "blockers",
    "base",
    "priority",
    "primary_value",
    "investment",
    "design",
)
RECORD_METADATA_KEYS: Final[tuple[str, ...]] = (
    "title",
    "product",
    "maturity",
    "lifecycle",
    "holder",
    "parent",
    "predecessors",
    "blockers",
    "base",
    "priority",
    "primary_value",
    "investment",
    "design",
)

CHANGE_REF_RE: Final = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*$")
COMMIT_SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
REPO_SLUG_RE: Final = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BULLET_KV_RE: Final = re.compile(r"^\s*-\s*([^:]+):\s*(.+?)\s*$")


class ChangeStoreError(RuntimeError):
    """Structured error returned by Change Store resolution or operations."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unsupported error code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = dict(detail) if detail is not None else None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.detail is not None:
            payload["detail"] = dict(self.detail)
        return payload


if not TYPE_CHECKING:
    _existing_store_mod = sys.modules.get("_change_graph_store")
    if _existing_store_mod is not None and hasattr(
        _existing_store_mod, "ChangeStoreError"
    ):
        ChangeStoreError = _existing_store_mod.ChangeStoreError
    else:
        sys.modules["_change_graph_store"] = sys.modules[__name__]


def is_valid_uri(value: str) -> bool:
    """Return True when value is an RFC 3986 URI with scheme and authority or path."""
    if not value or any(ch.isspace() for ch in value):
        return False
    parsed = urlparse(value)
    if not parsed.scheme or not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*$", parsed.scheme):
        return False
    return bool(parsed.netloc or parsed.path)


def _strip_code_span(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`"):
        return text[1:-1].strip()
    return text


def _now_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class DeclaredStore:
    """Store declaration parsed from a repository's local changes configuration."""

    kind: str
    repository: str | None
    product: str | None
    repository_root_headings: bool
    dated_history: tuple[str, ...]
    config_path: Path


class ChangeStore(Protocol):
    """Protocol defining the seven operations of a Change Store."""

    @property
    def body_size_limit(self) -> int: ...

    def read_record(
        self,
        ref: str,
        *,
        include_history: bool = True,
        include_transitions: bool = True,
    ) -> dict[str, Any]: ...

    def list_records(
        self,
        *,
        product: str | None = None,
        lifecycle: Sequence[str] | None = None,
        page_bound: int | None = None,
    ) -> dict[str, Any]: ...

    def list_children(
        self,
        ref: str,
        *,
        page_bound: int | None = None,
    ) -> dict[str, Any]: ...

    def record_change(
        self,
        metadata: Mapping[str, Any],
        body: str,
    ) -> dict[str, Any]: ...

    def publish_revision(
        self,
        ref: str,
        expected_revision: str,
        *,
        metadata_patch: Mapping[str, Any] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]: ...

    def write_transition(
        self,
        ref: str,
        transition: str,
        maturity: str,
        harness: str,
        session: str,
        *,
        position: str | None = None,
        machine: str | None = None,
        worktree: str | None = None,
        reason: str | None = None,
        handoff: Mapping[str, Any] | None = None,
        changeset: str | None = None,
        audit_run: str | None = None,
        reviewed: str | None = None,
        audited: str | None = None,
        lifecycle: str | None = None,
    ) -> dict[str, Any]: ...

    def write_handoff(
        self,
        ref: str,
        handoff: Mapping[str, Any],
    ) -> dict[str, Any]: ...


StoreFactory = Callable[
    [DeclaredStore, CommandRunner, Path | None],
    ChangeStore,
]


def _build_github_adapter(
    declared: DeclaredStore,
    runner: CommandRunner,
    scratch_dir: Path | None,
) -> ChangeStore:
    if not declared.repository or not REPO_SLUG_RE.fullmatch(declared.repository):
        raise ChangeStoreError(
            "store_unrecognized",
            f"{STORE_CONFIG_REL.as_posix()} declares kind 'github' without a valid Repository",
            detail={"config": STORE_CONFIG_REL.as_posix(), "kind": declared.kind},
        )
    module = _load_sibling("github_adapter")
    factory: Any = module.GitHubChangeStore
    return cast(
        ChangeStore,
        factory(
            repository=declared.repository,
            runner=runner,
            scratch_dir=scratch_dir,
        ),
    )


DEFAULT_STORE_FACTORIES: Final[dict[str, StoreFactory]] = {
    "github": _build_github_adapter,
}


def resolve_declared_store(
    repo_root: Path,
    *,
    supported_kinds: Sequence[str] | None = None,
) -> DeclaredStore:
    """Parse local changes configuration and resolve store kind with github fallback."""
    config_path = repo_root / STORE_CONFIG_REL
    config_rel = STORE_CONFIG_REL.as_posix()
    if not config_path.is_file():
        raise ChangeStoreError(
            "store_unrecognized",
            f"{config_rel} is missing; cannot resolve Change Store kind",
            detail={"config": config_rel, "kind": None},
        )

    text = config_path.read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = _BULLET_KV_RE.match(line)
        if match:
            key = match.group(1).strip().lower()
            values[key] = _strip_code_span(match.group(2))

    raw_kind = values.get("kind")
    repository = values.get("repository")
    product = values.get("product")
    repo_root_headings = (
        values.get("repository-root headings", "").lower() == "admitted"
    )
    raw_history = values.get("dated history", "")
    dated_history = tuple(
        _strip_code_span(item) for item in raw_history.split(",") if item.strip()
    )

    if raw_kind:
        kind = raw_kind.strip().lower()
    elif repository and REPO_SLUG_RE.fullmatch(repository):
        kind = "github"
    else:
        raise ChangeStoreError(
            "store_unrecognized",
            f"{config_rel} declares neither - Kind: nor a valid - Repository:",
            detail={"config": config_rel, "kind": None},
        )

    allowed = (
        frozenset(k.lower() for k in supported_kinds)
        if supported_kinds is not None
        else frozenset(DEFAULT_STORE_FACTORIES)
    )
    if kind not in allowed:
        raise ChangeStoreError(
            "store_unrecognized",
            f"{config_rel} declares unsupported store kind {kind!r}",
            detail={"config": config_rel, "kind": kind},
        )

    return DeclaredStore(
        kind=kind,
        repository=repository,
        product=product,
        repository_root_headings=repo_root_headings,
        dated_history=dated_history,
        config_path=config_path,
    )


def open_store(
    repo_root: Path,
    *,
    runner: CommandRunner = default_runner,
    scratch_dir: Path | None = None,
    adapters: Mapping[str, StoreFactory] | None = None,
) -> ChangeStore:
    """Resolve the declared Change Store and return an initialized adapter."""
    factories: dict[str, StoreFactory] = dict(DEFAULT_STORE_FACTORIES)
    if adapters is not None:
        for key, factory in adapters.items():
            factories[key.lower()] = factory

    declared = resolve_declared_store(
        repo_root,
        supported_kinds=tuple(factories.keys()),
    )
    return factories[declared.kind](declared, runner, scratch_dir)


class RecordingChangeStore:
    """In-memory recording Change Store adapter for deterministic verification."""

    def __init__(
        self,
        *,
        repository: str = "example/changes",
        actor: str = "recorder",
        body_size_limit: int = DEFAULT_BODY_SIZE_LIMIT,
        initial_records: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        if not REPO_SLUG_RE.fullmatch(repository):
            raise ChangeStoreError(
                "invalid_state",
                f"invalid store repository slug: {repository!r}",
            )
        self.repository = repository
        self.actor = actor
        self._body_size_limit = body_size_limit
        self._next_number = 1
        self._records: dict[str, dict[str, Any]] = {}
        self._revisions: dict[str, int] = {}
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._transitions: dict[str, list[dict[str, Any]]] = {}
        self._handoffs: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[dict[str, Any]] = []

        if initial_records:
            for item in initial_records:
                rec = copy.deepcopy(dict(item))
                ref = str(rec["ref"])
                self._records[ref] = rec
                self._revisions[ref] = 1
                self._history[ref] = [
                    {
                        "edited_at": _now_iso(),
                        "editor": self.actor,
                        "diff": None,
                    }
                ]
                self._transitions[ref] = []
                self._handoffs[ref] = []
                num = int(ref.rsplit("#", 1)[1])
                if num >= self._next_number:
                    self._next_number = num + 1

    @property
    def body_size_limit(self) -> int:
        return self._body_size_limit

    def _validate_metadata_values(self, metadata: Mapping[str, Any]) -> None:
        if "design" in metadata and metadata["design"] is not None:
            design_val = metadata["design"]
            if not isinstance(design_val, str) or not is_valid_uri(design_val):
                raise ChangeStoreError(
                    "invalid_state",
                    f"design must be a valid URI or null, got {design_val!r}",
                )
        if "parent" in metadata and metadata["parent"] is not None:
            parent_val = metadata["parent"]
            if not isinstance(parent_val, str) or not CHANGE_REF_RE.fullmatch(
                parent_val
            ):
                raise ChangeStoreError(
                    "invalid_state",
                    f"parent must be a canonical change ref or null, got {parent_val!r}",
                )
        for list_key in ("predecessors", "blockers"):
            if list_key in metadata:
                entries = metadata[list_key]
                if not isinstance(entries, list) or not all(
                    isinstance(entry, str) and CHANGE_REF_RE.fullmatch(entry)
                    for entry in entries
                ):
                    raise ChangeStoreError(
                        "invalid_state",
                        f"{list_key} must be a list of canonical change refs",
                    )

    def read_record(
        self,
        ref: str,
        *,
        include_history: bool = True,
        include_transitions: bool = True,
    ) -> dict[str, Any]:
        input_payload: dict[str, Any] = {
            "ref": ref,
            "include_history": include_history,
            "include_transitions": include_transitions,
        }
        if ref not in self._records:
            raise ChangeStoreError(
                "invalid_state",
                f"change record not found: {ref}",
                detail={"ref": ref},
            )
        output_payload: dict[str, Any] = {
            "record": copy.deepcopy(self._records[ref]),
            "edit_history": copy.deepcopy(self._history[ref])
            if include_history
            else [],
            "transitions": copy.deepcopy(self._transitions[ref])
            if include_transitions
            else [],
        }
        self.calls.append(
            {
                "operation": "read_record",
                "input": input_payload,
                "output": output_payload,
            }
        )
        return copy.deepcopy(output_payload)

    def list_records(
        self,
        *,
        product: str | None = None,
        lifecycle: Sequence[str] | None = None,
        page_bound: int | None = None,
    ) -> dict[str, Any]:
        input_payload: dict[str, Any] = {
            "product": product,
            "lifecycle": list(lifecycle) if lifecycle is not None else [],
        }
        if page_bound is not None:
            input_payload["page_bound"] = page_bound

        allowed_lifecycles = set(lifecycle) if lifecycle else None
        matched: list[dict[str, Any]] = []
        for ref in sorted(self._records):
            rec = self._records[ref]
            if product is not None and rec["product"] != product:
                continue
            if (
                allowed_lifecycles is not None
                and rec["lifecycle"] not in allowed_lifecycles
            ):
                continue
            matched.append(copy.deepcopy(rec))

        partial = False
        if page_bound is not None and len(matched) > page_bound:
            matched = matched[:page_bound]
            partial = True

        output_payload: dict[str, Any] = {"records": matched, "partial": partial}
        self.calls.append(
            {
                "operation": "list_records",
                "input": input_payload,
                "output": copy.deepcopy(output_payload),
            }
        )
        return output_payload

    def list_children(
        self,
        ref: str,
        *,
        page_bound: int | None = None,
    ) -> dict[str, Any]:
        input_payload: dict[str, Any] = {"ref": ref}
        if page_bound is not None:
            input_payload["page_bound"] = page_bound
        children: list[dict[str, Any]] = [
            {
                "ref": child_ref,
                "maturity": rec["maturity"],
                "lifecycle": rec["lifecycle"],
            }
            for child_ref, rec in sorted(self._records.items())
            if rec.get("parent") == ref
        ]
        partial = False
        if page_bound is not None and len(children) > page_bound:
            children = children[:page_bound]
            partial = True
        output_payload: dict[str, Any] = {"children": children, "partial": partial}
        self.calls.append(
            {
                "operation": "list_children",
                "input": input_payload,
                "output": copy.deepcopy(output_payload),
            }
        )
        return copy.deepcopy(output_payload)

    def record_change(
        self,
        metadata: Mapping[str, Any],
        body: str,
    ) -> dict[str, Any]:
        self._validate_metadata_values(metadata)
        if len(body.encode("utf-8")) > self._body_size_limit:
            raise ChangeStoreError(
                "invalid_state",
                f"body exceeds store size limit of {self._body_size_limit} bytes",
                detail={"size_limit": self._body_size_limit},
            )
        ref = f"{self.repository}#{self._next_number}"
        self._next_number += 1
        revision = "rev-1"
        self._revisions[ref] = 1
        record: dict[str, Any] = {
            "ref": ref,
            "revision": revision,
            "title": str(metadata["title"]),
            "product": str(metadata["product"]),
            "maturity": str(metadata.get("maturity", "Proposed")),
            "lifecycle": str(metadata.get("lifecycle", "Submitted")),
            "holder": None,
            "parent": metadata.get("parent"),
            "predecessors": list(metadata.get("predecessors", [])),
            "blockers": list(metadata.get("blockers", [])),
            "base": metadata.get("base"),
            "priority": metadata.get("priority"),
            "primary_value": metadata.get("primary_value"),
            "investment": metadata.get("investment"),
            "design": metadata.get("design"),
            "body": body,
        }
        self._records[ref] = record
        self._history[ref] = [
            {"edited_at": _now_iso(), "editor": self.actor, "diff": None}
        ]
        self._transitions[ref] = []
        self._handoffs[ref] = []
        output_payload = {"record": copy.deepcopy(record)}
        self.calls.append(
            {
                "operation": "record_change",
                "input": {"metadata": dict(metadata), "body": body},
                "output": copy.deepcopy(output_payload),
            }
        )
        return output_payload

    def publish_revision(
        self,
        ref: str,
        expected_revision: str,
        *,
        metadata_patch: Mapping[str, Any] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        if ref not in self._records:
            raise ChangeStoreError(
                "invalid_state",
                f"change record not found: {ref}",
                detail={"ref": ref},
            )
        current = self._records[ref]
        if current["revision"] != expected_revision:
            raise ChangeStoreError(
                "stale_revision",
                f"stored revision {current['revision']!r} differs from expected {expected_revision!r}",
                detail={
                    "ref": ref,
                    "expected_revision": expected_revision,
                    "stored_revision": current["revision"],
                },
            )
        patch = dict(metadata_patch) if metadata_patch is not None else {}
        self._validate_metadata_values(patch)
        if body is not None and len(body.encode("utf-8")) > self._body_size_limit:
            raise ChangeStoreError(
                "invalid_state",
                f"body exceeds store size limit of {self._body_size_limit} bytes",
                detail={"size_limit": self._body_size_limit},
            )

        updated = copy.deepcopy(current)
        for key, value in patch.items():
            if key in updated and key not in ("ref", "revision", "holder", "body"):
                updated[key] = copy.deepcopy(value)
        if body is not None:
            updated["body"] = body

        next_rev_num = self._revisions[ref] + 1
        self._revisions[ref] = next_rev_num
        updated["revision"] = f"rev-{next_rev_num}"
        self._records[ref] = updated
        if body is not None:
            self._history[ref].append(
                {"edited_at": _now_iso(), "editor": self.actor, "diff": "body updated"}
            )
        output_payload = {"record": copy.deepcopy(updated)}
        input_payload: dict[str, Any] = {
            "ref": ref,
            "expected_revision": expected_revision,
            "metadata_patch": patch,
            "body": body,
        }
        self.calls.append(
            {
                "operation": "publish_revision",
                "input": input_payload,
                "output": copy.deepcopy(output_payload),
            }
        )
        return output_payload

    def write_transition(
        self,
        ref: str,
        transition: str,
        maturity: str,
        harness: str,
        session: str,
        *,
        position: str | None = None,
        machine: str | None = None,
        worktree: str | None = None,
        reason: str | None = None,
        handoff: Mapping[str, Any] | None = None,
        changeset: str | None = None,
        audit_run: str | None = None,
        reviewed: str | None = None,
        audited: str | None = None,
        lifecycle: str | None = None,
    ) -> dict[str, Any]:
        if ref not in self._records:
            raise ChangeStoreError(
                "invalid_state",
                f"change record not found: {ref}",
                detail={"ref": ref},
            )
        if transition not in TRANSITION_KINDS:
            raise ChangeStoreError(
                "invalid_state",
                f"unsupported transition kind: {transition!r}",
            )
        if maturity not in MATURITIES:
            raise ChangeStoreError(
                "invalid_state",
                f"unsupported maturity: {maturity!r}",
            )
        if lifecycle is not None and lifecycle not in LIFECYCLES:
            raise ChangeStoreError(
                "invalid_state",
                f"unsupported lifecycle: {lifecycle!r}",
            )
        for commit_key, commit_val in (("reviewed", reviewed), ("audited", audited)):
            if commit_val is not None and not COMMIT_SHA_RE.fullmatch(commit_val):
                raise ChangeStoreError(
                    "invalid_state",
                    f"{commit_key} must be a 40-hex commit SHA, got {commit_val!r}",
                )

        updated = copy.deepcopy(self._records[ref])
        if transition == "claim":
            updated["holder"] = {
                "account": self.actor,
                "position": position,
                "session": session,
                "worktree": worktree,
            }
            if lifecycle is not None:
                updated["lifecycle"] = lifecycle
        elif transition == "release":
            updated["holder"] = None
            if lifecycle is not None:
                updated["lifecycle"] = lifecycle
            elif updated["lifecycle"] in ("Submitted", "Refining", "Applying"):
                updated["lifecycle"] = "Available"
        elif transition == "submit":
            updated["lifecycle"] = lifecycle if lifecycle is not None else "Submitted"
        elif transition in ("advance", "lower"):
            updated["maturity"] = maturity
            if lifecycle is not None:
                updated["lifecycle"] = lifecycle
        elif transition == "applied":
            updated["holder"] = None
            updated["lifecycle"] = lifecycle if lifecycle is not None else "Applied"
        elif transition == "abandoned":
            updated["holder"] = None
            updated["lifecycle"] = lifecycle if lifecycle is not None else "Abandoned"

        next_rev_num = self._revisions[ref] + 1
        self._revisions[ref] = next_rev_num
        updated["revision"] = f"rev-{next_rev_num}"
        self._records[ref] = updated

        comment_index = len(self._transitions[ref]) + 1
        comment_ref = f"{ref}#transition-{comment_index}"
        entry: dict[str, Any] = {
            "comment_ref": comment_ref,
            "created_at": _now_iso(),
            "transition": transition,
            "maturity": maturity,
            "harness": harness,
            "session": session,
            "position": position,
            "machine": machine,
            "worktree": worktree,
            "reason": reason,
            "handoff": copy.deepcopy(dict(handoff)) if handoff is not None else None,
            "changeset": changeset,
            "audit_run": audit_run,
            "reviewed": reviewed,
            "audited": audited,
        }
        self._transitions[ref].append(entry)

        input_payload: dict[str, Any] = {
            "ref": ref,
            "transition": transition,
            "maturity": maturity,
            "harness": harness,
            "session": session,
            "position": position,
            "machine": machine,
            "worktree": worktree,
            "reason": reason,
            "handoff": copy.deepcopy(dict(handoff)) if handoff is not None else None,
            "changeset": changeset,
            "audit_run": audit_run,
            "reviewed": reviewed,
            "audited": audited,
            "lifecycle": lifecycle,
        }
        output_payload = {
            "record": copy.deepcopy(updated),
            "comment_ref": comment_ref,
        }
        self.calls.append(
            {
                "operation": "write_transition",
                "input": input_payload,
                "output": copy.deepcopy(output_payload),
            }
        )
        return output_payload

    def write_handoff(
        self,
        ref: str,
        handoff: Mapping[str, Any],
    ) -> dict[str, Any]:
        if ref not in self._records:
            raise ChangeStoreError(
                "invalid_state",
                f"change record not found: {ref}",
                detail={"ref": ref},
            )
        handoff_dict = copy.deepcopy(dict(handoff))
        self._handoffs[ref].append(handoff_dict)
        handoff_ref = f"{ref}#handoff-{len(self._handoffs[ref])}"

        updated = copy.deepcopy(self._records[ref])
        next_rev_num = self._revisions[ref] + 1
        self._revisions[ref] = next_rev_num
        updated["revision"] = f"rev-{next_rev_num}"
        self._records[ref] = updated

        output_payload = {
            "record": copy.deepcopy(updated),
            "handoff_ref": handoff_ref,
        }
        self.calls.append(
            {
                "operation": "write_handoff",
                "input": {"ref": ref, "handoff": handoff_dict},
                "output": copy.deepcopy(output_payload),
            }
        )
        return output_payload
