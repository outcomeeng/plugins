"""Change Transitions, one-block YAML Transition comments, non-Transition decide writes, and execution-lifecycle moves."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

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
    from record import has_emergency_hotfix_marker, is_shell_parent_restated_output
    from runtime import CommandRunner, default_runner
    from store import (
        INVESTMENTS,
        LIFECYCLES,
        MATURITIES,
        PRIMARY_VALUES,
        PRIORITIES,
        TRANSITION_KINDS,
        ChangeStore,
        ChangeStoreError,
        open_store,
    )
else:
    _rec = _load_sibling("record")
    has_emergency_hotfix_marker = _rec.has_emergency_hotfix_marker
    is_shell_parent_restated_output = _rec.is_shell_parent_restated_output
    _rt = _load_sibling("runtime")
    CommandRunner = _rt.CommandRunner
    default_runner = _rt.default_runner
    _st = _load_sibling("store")
    INVESTMENTS = _st.INVESTMENTS
    LIFECYCLES = _st.LIFECYCLES
    MATURITIES = _st.MATURITIES
    PRIMARY_VALUES = _st.PRIMARY_VALUES
    PRIORITIES = _st.PRIORITIES
    TRANSITION_KINDS = _st.TRANSITION_KINDS
    ChangeStore = _st.ChangeStore
    ChangeStoreError = _st.ChangeStoreError
    open_store = _st.open_store

TERMINAL_LIFECYCLES: Final[frozenset[str]] = frozenset({"Applied", "Abandoned"})
ACTIVE_ROOT_OUTCOME_LIFECYCLES: Final[frozenset[str]] = frozenset(
    {"Available", "Refining", "Applying", "Verifying"}
)
DEFAULT_ACTIVE_ROOT_OUTCOMES_LIMIT: Final = 5
FORBIDDEN_DELEGATE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "delegate",
        "delegated_by",
        "acting_for",
        "acted_for",
        "on_behalf_of",
        "party",
        "party_acted_for",
    }
)
HANDOFF_REQUIRED_KEYS: Final[tuple[str, ...]] = ("branch", "head", "next", "location")
HANDOFF_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"branch", "head", "next", "location", "completed", "blockers", "hazards"}
)
COMMON_COMMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"transition", "maturity", "harness", "session", "position", "machine", "worktree"}
)
MOVE_SPECIFIC_KEYS: Final[dict[str, frozenset[str]]] = {
    "claim": frozenset(),
    "release": frozenset({"handoff"}),
    "submit": frozenset(),
    "advance": frozenset({"reviewed", "audited", "audit_run"}),
    "lower": frozenset({"reason"}),
    "applied": frozenset({"changeset", "audit_run"}),
    "abandoned": frozenset(),
}

_SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
_CHANGE_NUM_RE: Final = re.compile(r"^[1-9][0-9]*$")
_OPERATOR_QUOTE_RE: Final = re.compile(
    r"(?:\boperator\s+(?:said|wrote|replied|asked|instructed|told)\b"
    r"|^\s*(?:User|Human|Assistant|Operator)\s*:"
    r"|transcript\s+excerpt)",
    re.IGNORECASE | re.MULTILINE,
)
_FENCED_YAML_RE: Final = re.compile(r"^```yaml\n(?P<body>.*?)\n```\s*$", re.DOTALL)
_DECLARATIONS_HEADING_RE: Final = re.compile(
    r"^##\s+(?:Frame|Declarations)\s*$", re.MULTILINE
)
_NEXT_H2_RE: Final = re.compile(r"^##\s+", re.MULTILINE)
_H3_RE: Final = re.compile(r"^###\s+", re.MULTILINE)
_NONE_LINE_RE: Final = re.compile(r"^(?:-\s*)?`?none`?(?:\b|:|\s|$)", re.IGNORECASE)


class TransitionOperationError(RuntimeError):
    """Structured error raised when a Transition or decide precondition fails."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = dict(detail) if detail is not None else None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail is not None:
            payload["detail"] = dict(self.detail)
        return payload


def _reject_forbidden_keys(mapping: Mapping[str, Any] | None, *, context: str) -> None:
    if mapping is None:
        return
    for key in mapping:
        if key.strip().lower() in FORBIDDEN_DELEGATE_KEYS:
            raise TransitionOperationError(
                "forbidden_delegate_key",
                f"{context} must not carry delegate or party-acted-for key {key!r}",
                detail={"key": key, "context": context},
            )


def validate_no_operator_words(text: str, *, field_name: str) -> None:
    """Reject Operator quotes or conversation transcript excerpts in persisted writes."""
    if _OPERATOR_QUOTE_RE.search(text):
        raise TransitionOperationError(
            "forbidden_operator_words",
            f"{field_name} must not hold Operator quotes or transcript excerpts",
            detail={"field": field_name},
        )


def validate_handoff(handoff: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a release Handoff mapping."""
    _reject_forbidden_keys(handoff, context="handoff")
    unknown = sorted(set(handoff) - HANDOFF_ALLOWED_KEYS)
    if unknown:
        raise TransitionOperationError(
            "invalid_handoff",
            f"handoff contains unsupported keys: {', '.join(unknown)}",
            detail={"unknown_keys": unknown},
        )
    normalized: dict[str, Any] = {}
    for req in HANDOFF_REQUIRED_KEYS:
        raw = handoff.get(req)
        if not isinstance(raw, str) or not raw.strip():
            raise TransitionOperationError(
                "invalid_handoff",
                f"handoff requires non-empty string key {req!r}",
                detail={"missing_key": req},
            )
        val = raw.strip()
        validate_no_operator_words(val, field_name=f"handoff.{req}")
        normalized[req] = val
    for list_key in ("completed", "blockers", "hazards"):
        if list_key in handoff and handoff[list_key] is not None:
            raw_list = handoff[list_key]
            if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
                raise TransitionOperationError(
                    "invalid_handoff",
                    f"handoff.{list_key} must be a list of strings",
                    detail={"key": list_key},
                )
            items: list[str] = []
            for entry in raw_list:
                text = str(entry).strip()
                validate_no_operator_words(text, field_name=f"handoff.{list_key}")
                items.append(text)
            normalized[list_key] = items
    return normalized


def is_none_declarations_leaf(body: str) -> bool:
    """Return True when a Change body's Declarations section holds `none` and no subsections."""
    match = _DECLARATIONS_HEADING_RE.search(body)
    if match is None:
        return False
    rest = body[match.end() :]
    next_h2 = _NEXT_H2_RE.search(rest)
    section = rest[: next_h2.start()] if next_h2 is not None else rest
    if _H3_RE.search(section):
        return False
    non_empty = [line.strip() for line in section.splitlines() if line.strip()]
    if not non_empty:
        return False
    return _NONE_LINE_RE.match(non_empty[0]) is not None


def _load_toml_config(path: Path | None, *, layer: str) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise TransitionOperationError(
            "invalid_orchestration_config",
            f"failed to parse {layer} orchestration.toml ({path}): {exc}",
            detail={"layer": layer, "path": str(path)},
        ) from exc
    if not isinstance(parsed, dict):
        raise TransitionOperationError(
            "invalid_orchestration_config",
            f"{layer} orchestration.toml ({path}) must parse to a TOML table",
            detail={"layer": layer, "path": str(path)},
        )
    return parsed


def _validate_positive_limit(value: Any, *, layer: str, path: Path) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise TransitionOperationError(
            "invalid_orchestration_config",
            f"active_root_outcomes_limit in {layer} ({path}) must be a positive integer >= 1, got {value!r}",
            detail={"layer": layer, "path": str(path), "value": value},
        )
    return int(value)


def _product_entry_matches(entry: Mapping[str, Any], product: str) -> bool:
    target = product.strip().lower()
    if not target:
        return False
    for key in ("name", "directory", "repository"):
        raw = entry.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        cand = raw.strip().lower()
        if cand == target:
            return True
        if key == "repository" and "/" in cand and cand.rsplit("/", 1)[1] == target:
            return True
        if key == "directory" and Path(cand).name.lower() == target:
            return True
    return False


def resolve_active_root_outcomes_limit(
    product: str,
    *,
    shared_config_path: Path | None = None,
    org_config_path: Path | None = None,
) -> dict[str, Any]:
    """Resolve active_root_outcomes_limit across layered orchestration.toml files with built-in default 5."""
    limit = DEFAULT_ACTIVE_ROOT_OUTCOMES_LIMIT
    source = "default"
    config_path: str | None = None

    shared_data = _load_toml_config(shared_config_path, layer="shared")
    if shared_data is not None and shared_config_path is not None:
        cg = shared_data.get("change_graph")
        if cg is not None:
            if not isinstance(cg, Mapping):
                raise TransitionOperationError(
                    "invalid_orchestration_config",
                    f"[change_graph] in shared ({shared_config_path}) must be a table",
                    detail={"layer": "shared", "path": str(shared_config_path)},
                )
            if "active_root_outcomes_limit" in cg:
                limit = _validate_positive_limit(
                    cg["active_root_outcomes_limit"],
                    layer="shared",
                    path=shared_config_path,
                )
                source = "shared"
                config_path = str(shared_config_path)

    org_data = _load_toml_config(org_config_path, layer="org")
    if org_data is not None and org_config_path is not None:
        cg = org_data.get("change_graph")
        if cg is not None:
            if not isinstance(cg, Mapping):
                raise TransitionOperationError(
                    "invalid_orchestration_config",
                    f"[change_graph] in org ({org_config_path}) must be a table",
                    detail={"layer": "org", "path": str(org_config_path)},
                )
            if "active_root_outcomes_limit" in cg:
                limit = _validate_positive_limit(
                    cg["active_root_outcomes_limit"],
                    layer="org",
                    path=org_config_path,
                )
                source = "org"
                config_path = str(org_config_path)
        products = org_data.get("products")
        if products is not None:
            if not isinstance(products, list):
                raise TransitionOperationError(
                    "invalid_orchestration_config",
                    f"[[products]] in org ({org_config_path}) must be an array of tables",
                    detail={"layer": "org", "path": str(org_config_path)},
                )
            matched_product_limits = 0
            for entry in products:
                if (
                    isinstance(entry, Mapping)
                    and _product_entry_matches(entry, product)
                    and "active_root_outcomes_limit" in entry
                ):
                    matched_product_limits += 1
                    if matched_product_limits > 1:
                        raise TransitionOperationError(
                            "invalid_orchestration_config",
                            f"multiple [[products]] entries match {product!r} in {org_config_path}",
                            detail={"layer": "product", "path": str(org_config_path)},
                        )
                    limit = _validate_positive_limit(
                        entry["active_root_outcomes_limit"],
                        layer="product",
                        path=org_config_path,
                    )
                    source = "product"
                    config_path = str(org_config_path)

    return {
        "limit": limit,
        "source": source,
        "config_path": config_path,
    }


def _discover_org_config_path(repo: Path | None, store: ChangeStore) -> Path | None:
    if repo is not None:
        resolved = repo.resolve()
        for parent in (resolved, *resolved.parents):
            candidate = parent / "changes" / "orchestration.toml"
            if candidate.is_file():
                return candidate
    repo_slug = getattr(store, "repository", None)
    if isinstance(repo_slug, str) and "/" in repo_slug:
        org = repo_slug.split("/", 1)[0].strip()
        if org:
            home_org = (
                Path.home()
                / ".config"
                / "engineering.outcome"
                / org
                / "orchestration.toml"
            )
            if home_org.is_file():
                return home_org
    return None


def _format_yaml_scalar(value: str) -> str:
    if any(ch in value for ch in (":", "#", '"', "'", "\n", "[", "]", "{", "}")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return value


def _unquote_yaml_scalar(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        inner = text[1:-1]
        return inner.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1]
    return text


def render_transition_comment(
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
) -> str:
    """Render one fenced YAML Transition comment block carrying only allowed keys."""
    if transition not in TRANSITION_KINDS:
        raise TransitionOperationError(
            "invalid_transition",
            f"unsupported transition: {transition!r}",
        )
    if maturity not in MATURITIES:
        raise TransitionOperationError(
            "invalid_transition",
            f"unsupported maturity: {maturity!r}",
        )
    if not harness.strip() or not session.strip():
        raise TransitionOperationError(
            "invalid_transition",
            "harness and session must be non-empty strings",
        )

    allowed_extra = MOVE_SPECIFIC_KEYS[transition]
    provided_extras = {
        "reason": reason,
        "handoff": handoff,
        "changeset": changeset,
        "audit_run": audit_run,
        "reviewed": reviewed,
        "audited": audited,
    }
    for key, val in provided_extras.items():
        if val is not None and key not in allowed_extra:
            raise TransitionOperationError(
                "invalid_transition",
                f"key {key!r} is not admitted on {transition!r} Transition comments",
                detail={"transition": transition, "key": key},
            )
    if transition == "advance":
        if reviewed is not None and maturity != "Sliced":
            raise TransitionOperationError(
                "invalid_transition",
                "reviewed is admitted only on advance to Sliced",
                detail={"maturity": maturity},
            )
        if (audited is not None or audit_run is not None) and maturity != "Applicable":
            raise TransitionOperationError(
                "invalid_transition",
                "audited and audit_run are admitted only on advance to Applicable",
                detail={"maturity": maturity},
            )
    for sha_key, sha_val in (("reviewed", reviewed), ("audited", audited)):
        if sha_val is not None and not _SHA_RE.fullmatch(sha_val.strip()):
            raise TransitionOperationError(
                "invalid_transition",
                f"{sha_key} must be a 40-character lowercase hexadecimal commit",
                detail={"key": sha_key, "value": sha_val},
            )
    if transition == "applied" and changeset is not None and audit_run is not None:
        raise TransitionOperationError(
            "invalid_none_leaf_applied",
            "applied Transition carries either changeset or audit_run, never both",
        )

    lines: list[str] = [
        "```yaml",
        f"transition: {_format_yaml_scalar(transition)}",
        f"maturity: {_format_yaml_scalar(maturity)}",
        f"harness: {_format_yaml_scalar(harness.strip())}",
        f"session: {_format_yaml_scalar(session.strip())}",
    ]
    if position is not None and position.strip():
        validate_no_operator_words(position, field_name="position")
        lines.append(f"position: {_format_yaml_scalar(position.strip())}")
    if machine is not None and machine.strip():
        lines.append(f"machine: {_format_yaml_scalar(machine.strip())}")
    if worktree is not None and worktree.strip():
        lines.append(f"worktree: {_format_yaml_scalar(worktree.strip())}")
    if reason is not None:
        validate_no_operator_words(reason, field_name="reason")
        lines.append(f"reason: {_format_yaml_scalar(reason.strip())}")
    if handoff is not None:
        clean_handoff = validate_handoff(handoff)
        lines.append("handoff:")
        for h_key, h_val in clean_handoff.items():
            if isinstance(h_val, list):
                if not h_val:
                    lines.append(f"  {h_key}: []")
                else:
                    lines.append(f"  {h_key}:")
                    for item in h_val:
                        lines.append(f"    - {_format_yaml_scalar(str(item))}")
            else:
                lines.append(f"  {h_key}: {_format_yaml_scalar(str(h_val))}")
    if changeset is not None:
        validate_no_operator_words(changeset, field_name="changeset")
        lines.append(f"changeset: {_format_yaml_scalar(changeset.strip())}")
    if audit_run is not None:
        validate_no_operator_words(audit_run, field_name="audit_run")
        lines.append(f"audit_run: {_format_yaml_scalar(audit_run.strip())}")
    if reviewed is not None:
        lines.append(f"reviewed: {_format_yaml_scalar(reviewed.strip())}")
    if audited is not None:
        lines.append(f"audited: {_format_yaml_scalar(audited.strip())}")
    lines.append("```")
    return "\n".join(lines) + "\n"


def parse_and_validate_transition_comment(comment_text: str) -> dict[str, Any]:
    """Parse one Transition comment and verify it holds one fenced YAML block and valid keys."""
    if comment_text.count("```") != 2:
        raise TransitionOperationError(
            "invalid_comment",
            "Transition comment must contain exactly one fenced YAML block",
        )
    match = _FENCED_YAML_RE.match(comment_text)
    if match is None:
        raise TransitionOperationError(
            "invalid_comment",
            "Transition comment must hold one fenced yaml block and no prose outside it",
        )
    raw_lines = match.group("body").splitlines()
    parsed: dict[str, Any] = {}
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        if not line.strip():
            idx += 1
            continue
        if line.startswith(" ") or ":" not in line:
            raise TransitionOperationError(
                "invalid_comment", f"malformed YAML line: {line!r}"
            )
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if key in parsed:
            raise TransitionOperationError(
                "invalid_comment", f"duplicate YAML key: {key!r}"
            )
        if key.lower() in FORBIDDEN_DELEGATE_KEYS:
            raise TransitionOperationError(
                "forbidden_delegate_key",
                f"Transition comment must not carry delegate key {key!r}",
            )
        if key == "handoff" and val == "":
            handoff: dict[str, Any] = {}
            idx += 1
            while idx < len(raw_lines) and (
                raw_lines[idx].startswith("  ") or not raw_lines[idx].strip()
            ):
                sub = raw_lines[idx]
                if not sub.strip():
                    idx += 1
                    continue
                if sub.startswith("  ") and not sub.startswith("    ") and ":" in sub:
                    sk, sv = sub.strip().split(":", 1)
                    sk = sk.strip()
                    sv = sv.strip()
                    if sv == "[]":
                        handoff[sk] = []
                        idx += 1
                    elif sv == "":
                        items: list[str] = []
                        idx += 1
                        while idx < len(raw_lines) and raw_lines[idx].startswith(
                            "    - "
                        ):
                            items.append(_unquote_yaml_scalar(raw_lines[idx][6:]))
                            idx += 1
                        handoff[sk] = items
                    else:
                        handoff[sk] = _unquote_yaml_scalar(sv)
                        idx += 1
                else:
                    raise TransitionOperationError(
                        "invalid_comment", f"malformed handoff line: {sub!r}"
                    )
            parsed["handoff"] = handoff
        else:
            parsed[key] = _unquote_yaml_scalar(val)
            idx += 1

    transition = parsed.get("transition")
    maturity = parsed.get("maturity")
    harness = parsed.get("harness")
    session = parsed.get("session")
    if (
        transition not in TRANSITION_KINDS
        or maturity not in MATURITIES
        or not isinstance(harness, str)
        or not harness
        or not isinstance(session, str)
        or not session
    ):
        raise TransitionOperationError(
            "invalid_comment",
            "Transition comment lacks valid transition, maturity, harness, or session",
        )
    allowed_keys = COMMON_COMMENT_KEYS | MOVE_SPECIFIC_KEYS[str(transition)]
    extra = sorted(set(parsed) - allowed_keys)
    if extra:
        raise TransitionOperationError(
            "invalid_comment",
            f"Transition comment carries disallowed keys for {transition!r}: {', '.join(extra)}",
        )
    if transition == "applied" and "changeset" in parsed and "audit_run" in parsed:
        raise TransitionOperationError(
            "invalid_comment",
            "applied Transition comment cannot carry both changeset and audit_run",
        )
    if transition == "advance":
        if "reviewed" in parsed and maturity != "Sliced":
            raise TransitionOperationError(
                "invalid_comment",
                "reviewed is admitted only on advance to Sliced",
            )
        if ("audited" in parsed or "audit_run" in parsed) and maturity != "Applicable":
            raise TransitionOperationError(
                "invalid_comment",
                "audited and audit_run are admitted only on advance to Applicable",
            )
    for sha_key in ("reviewed", "audited"):
        if sha_key in parsed:
            sha_val = parsed[sha_key]
            if not isinstance(sha_val, str) or not _SHA_RE.fullmatch(sha_val):
                raise TransitionOperationError(
                    "invalid_comment",
                    f"{sha_key} must be a 40-character lowercase hexadecimal commit",
                )
    return parsed


_MERGE_COMMIT_RE: Final = re.compile(r"(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])")


def _children_of(store: ChangeStore, ref: str) -> list[dict[str, Any]]:
    """The Children of a Change, from the Parent-scoped store query, refusing a partial answer."""
    listed = store.list_children(ref)
    if listed.get("partial"):
        raise TransitionOperationError(
            "partial_read",
            f"the Children of {ref} were read only in part; refusing the move",
            detail={"ref": ref},
        )
    return [
        dict(item) for item in listed.get("children", []) if isinstance(item, Mapping)
    ]


def _is_holder(
    holder: Mapping[str, Any] | None,
    *,
    position: str | None,
    session: str,
) -> bool:
    """A caller holds the Change when it names the holder's Position, or runs in its session when the holder names none."""
    if not holder:
        return False
    held_position = holder.get("position")
    if isinstance(held_position, str) and held_position.strip():
        return position is not None and position.strip() == held_position.strip()
    held_session = holder.get("session")
    return isinstance(held_session, str) and held_session.strip() == session.strip()


def _require_approved_audit(
    ref: str,
    audit_run: str,
    *,
    runner: CommandRunner,
    repo: Path | None,
) -> None:
    """Refuse unless `spx verification run list` lists the run sealed, approved, with 0 findings."""
    proc = runner(
        ["spx", "verification", "run", "list", "--change", ref],
        cwd=repo,
        check=False,
    )
    listed: Any = None
    if proc.returncode == 0:
        try:
            listed = json.loads(proc.stdout)
        except json.JSONDecodeError:
            listed = None
    runs = (
        ((listed.get("runs") or {}).get("audit") or [])
        if isinstance(listed, Mapping)
        else []
    )
    for run in runs:
        if not isinstance(run, Mapping) or run.get("runToken") != audit_run:
            continue
        if (
            run.get("sealed") is True
            and run.get("terminalStatus") == "approved"
            and run.get("findingCount") == 0
        ):
            return
        break
    raise TransitionOperationError(
        "audit_not_approved",
        f"audit run {audit_run!r} is not listed for {ref} as sealed, approved and with 0 findings",
        detail={"ref": ref, "audit_run": audit_run},
    )


def _require_merge_on_default_branch(
    ref: str,
    changeset: str,
    *,
    runner: CommandRunner,
    repo: Path | None,
) -> None:
    """Refuse unless the changeset names one merge commit that the default branch's head holds."""
    shas = sorted(set(_MERGE_COMMIT_RE.findall(changeset)))
    if len(shas) != 1:
        raise TransitionOperationError(
            "missing_changeset",
            "Changeset Leaf requires changeset naming exactly one 40-hex merge commit",
            detail={"ref": ref, "commits_named": len(shas)},
        )
    merge_commit = shas[0]
    runner(["git", "fetch", "--quiet", "origin"], cwd=repo, check=False)
    default_head = runner(
        ["git", "rev-parse", "--abbrev-ref", "origin/HEAD"], cwd=repo, check=False
    )
    default_ref = default_head.stdout.strip() if default_head.returncode == 0 else ""
    if not default_ref:
        raise TransitionOperationError(
            "merge_not_on_default_branch",
            "the head of origin's default branch cannot be resolved",
            detail={"ref": ref, "merge_commit": merge_commit},
        )
    ancestor = runner(
        ["git", "merge-base", "--is-ancestor", merge_commit, default_ref],
        cwd=repo,
        check=False,
    )
    if ancestor.returncode != 0:
        raise TransitionOperationError(
            "merge_not_on_default_branch",
            f"merge commit {merge_commit} is not an ancestor of {default_ref}",
            detail={"ref": ref, "merge_commit": merge_commit, "default": default_ref},
        )


def _change_number(ref: str) -> str:
    if "#" not in ref:
        raise TransitionOperationError(
            "invalid_transition",
            f"malformed Change reference: {ref!r}",
            detail={"ref": ref},
        )
    num = ref.rsplit("#", 1)[1].strip()
    if not _CHANGE_NUM_RE.fullmatch(num):
        raise TransitionOperationError(
            "invalid_transition",
            f"malformed Change number in reference: {ref!r}",
            detail={"ref": ref},
        )
    return num


def _parse_ls_remote(stdout: str) -> dict[str, str]:
    refs: dict[str, str] = {}
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            refs[parts[1].strip()] = parts[0].strip()
    return refs


def _list_origin_change_refs(
    num: str,
    *,
    runner: CommandRunner,
    repo: Path | None,
) -> dict[str, str]:
    proc = runner(
        [
            "git",
            "ls-remote",
            "origin",
            f"refs/heads/refine/{num}",
            f"refs/heads/refine/{num}-*",
            f"refs/heads/change/{num}",
            f"refs/heads/change/{num}-*",
            f"refs/changes/{num}/*",
        ],
        cwd=repo,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise TransitionOperationError(
            "binding_read_failed",
            f"listing origin refs for refine/{num} failed: {detail}",
            detail={"change_number": num},
        )
    return _parse_ls_remote(proc.stdout)


def _latest_cut_for_family(
    origin_refs: Mapping[str, str], prefix: str
) -> tuple[str, str] | None:
    first = f"refs/heads/{prefix}"
    pat = re.compile(re.escape(first) + r"-([1-9][0-9]*)$")
    numbered: list[tuple[int, str, str]] = []
    for ref_name, sha in origin_refs.items():
        match = pat.fullmatch(ref_name)
        if match is not None:
            numbered.append((int(match.group(1)), ref_name, sha))
    if numbered:
        numbered.sort()
        _, latest_ref, latest_sha = numbered[-1]
        return latest_ref.removeprefix("refs/heads/"), latest_sha
    if first in origin_refs:
        return prefix, origin_refs[first]
    return None


def _resolve_truth_branch(
    origin_refs: Mapping[str, str], num: str
) -> tuple[str, str] | None:
    """Resolve (short_branch_name, tip_sha) for the latest truth-branch cut.

    Canonical refine/<N> cuts take precedence; legacy change/<N> cuts serve as read
    fallback during cutover when origin holds no refine/<N> cut.
    """
    canonical = _latest_cut_for_family(origin_refs, f"refine/{num}")
    if canonical is not None:
        return canonical
    return _latest_cut_for_family(origin_refs, f"change/{num}")


def _origin_ref_sha(
    ref_name: str,
    *,
    runner: CommandRunner,
    repo: Path | None,
) -> str | None:
    proc = runner(
        ["git", "ls-remote", "origin", ref_name],
        cwd=repo,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return _parse_ls_remote(proc.stdout).get(ref_name)


def _next_binding_index(
    existing_refs: Mapping[str, str],
    *,
    num: str,
    kind: str,
) -> int:
    prefix = f"refs/changes/{num}/{kind}/"
    highest = 0
    for ref_name in existing_refs:
        if not ref_name.startswith(prefix):
            continue
        suffix = ref_name[len(prefix) :]
        if suffix.isdigit():
            val = int(suffix)
            highest = max(highest, val)
    return highest + 1


def _push_immutable_binding(
    ref: str,
    *,
    num: str,
    kind: str,
    sha: str,
    existing_refs: Mapping[str, str],
    runner: CommandRunner,
    repo: Path | None,
) -> str:
    """Push one immutable binding ref under refs/changes/<N>/<kind>/<k> without force or delete."""
    clean_sha = sha.strip()
    if not _SHA_RE.fullmatch(clean_sha):
        raise TransitionOperationError(
            "invalid_transition",
            f"binding commit must be a 40-character lowercase hexadecimal SHA, got {sha!r}",
            detail={"ref": ref, "sha": sha},
        )
    next_k = _next_binding_index(existing_refs, num=num, kind=kind)
    target_ref = f"refs/changes/{num}/{kind}/{next_k}"
    if target_ref in existing_refs or (
        _origin_ref_sha(target_ref, runner=runner, repo=repo) is not None
    ):
        raise TransitionOperationError(
            "binding_exists",
            f"binding ref {target_ref} already exists on origin",
            detail={"ref": ref, "binding_ref": target_ref},
        )
    push_cmd = ["git", "push", "origin", f"{clean_sha}:{target_ref}"]
    proc = runner(push_cmd, cwd=repo, check=False)
    if proc.returncode != 0:
        combined = f"{proc.stderr}\n{proc.stdout}".strip()
        if (
            "already exists" in combined.lower()
            or _origin_ref_sha(target_ref, runner=runner, repo=repo) is not None
        ):
            raise TransitionOperationError(
                "binding_exists",
                f"binding ref {target_ref} already exists on origin",
                detail={"ref": ref, "binding_ref": target_ref},
            )
        raise TransitionOperationError(
            "binding_push_failed",
            f"pushing {clean_sha} to {target_ref} failed: {combined}",
            detail={"ref": ref, "binding_ref": target_ref, "sha": clean_sha},
        )
    return target_ref


def read_bindings(
    store: ChangeStore,
    ref: str,
    *,
    runner: CommandRunner = default_runner,
    repo: Path | None = None,
) -> dict[str, Any]:
    """Verify every logged reviewed/audited binding against origin and return current-cycle bindings."""
    loaded = store.read_record(ref, include_history=False, include_transitions=True)
    record: dict[str, Any] = dict(loaded["record"])
    transitions: list[dict[str, Any]] = [
        dict(item)
        for item in loaded.get("transitions", [])
        if isinstance(item, Mapping)
    ]
    num = _change_number(ref)
    origin_refs = _list_origin_change_refs(num, runner=runner, repo=repo)

    reviewed_k = 0
    audited_k = 0
    current_reviewed: str | None = None
    current_audited: str | None = None

    for entry in transitions:
        if entry.get("transition") == "lower" and entry.get("maturity") == "Proposed":
            current_reviewed = None
            current_audited = None
        rev_val = entry.get("reviewed")
        if isinstance(rev_val, str) and rev_val.strip():
            reviewed_k += 1
            expected = rev_val.strip()
            binding_ref = f"refs/changes/{num}/reviewed/{reviewed_k}"
            actual = origin_refs.get(binding_ref)
            if actual is None:
                raise TransitionOperationError(
                    "binding_missing",
                    f"{binding_ref} is missing on origin",
                    detail={
                        "ref": ref,
                        "binding_ref": binding_ref,
                        "expected": expected,
                    },
                )
            if actual != expected:
                raise TransitionOperationError(
                    "binding_moved",
                    f"{binding_ref} points to {actual}, expected {expected}",
                    detail={
                        "ref": ref,
                        "binding_ref": binding_ref,
                        "expected": expected,
                        "actual": actual,
                    },
                )
            current_reviewed = expected
        aud_val = entry.get("audited")
        if isinstance(aud_val, str) and aud_val.strip():
            audited_k += 1
            expected = aud_val.strip()
            binding_ref = f"refs/changes/{num}/audited/{audited_k}"
            actual = origin_refs.get(binding_ref)
            if actual is None:
                raise TransitionOperationError(
                    "binding_missing",
                    f"{binding_ref} is missing on origin",
                    detail={
                        "ref": ref,
                        "binding_ref": binding_ref,
                        "expected": expected,
                    },
                )
            if actual != expected:
                raise TransitionOperationError(
                    "binding_moved",
                    f"{binding_ref} points to {actual}, expected {expected}",
                    detail={
                        "ref": ref,
                        "binding_ref": binding_ref,
                        "expected": expected,
                        "actual": actual,
                    },
                )
            current_audited = expected

    if str(record.get("maturity")) == "Applicable" and current_audited is not None:
        resolved = _resolve_truth_branch(origin_refs, num)
        if resolved is None:
            branch_short = f"refine/{num}"
            raise TransitionOperationError(
                "binding_missing",
                f"{branch_short} is missing on origin",
                detail={
                    "ref": ref,
                    "binding_ref": branch_short,
                    "expected": current_audited,
                },
            )
        branch_short, branch_sha = resolved
        if branch_sha != current_audited:
            raise TransitionOperationError(
                "binding_moved",
                f"{branch_short} points to {branch_sha}, expected {current_audited}",
                detail={
                    "ref": ref,
                    "binding_ref": branch_short,
                    "expected": current_audited,
                    "actual": branch_sha,
                },
            )

    return {
        "ref": ref,
        "reviewed": current_reviewed,
        "audited": current_audited,
    }


def _is_maturity_lifecycle_valid(maturity: str, lifecycle: str) -> bool:
    if lifecycle == "Refining":
        return maturity != "Applicable"
    if lifecycle in ("Applying", "Verifying"):
        return maturity == "Applicable"
    return lifecycle in LIFECYCLES


def apply_transition(
    store: ChangeStore,
    ref: str,
    transition: str,
    *,
    harness: str,
    session: str,
    target_maturity: str | None = None,
    position: str | None = None,
    machine: str | None = None,
    worktree: str | None = None,
    reason: str | None = None,
    handoff: Mapping[str, Any] | None = None,
    changeset: str | None = None,
    audit_run: str | None = None,
    reviewed: str | None = None,
    audited: str | None = None,
    default_branch_head: str | None = None,
    audited_revision: str | None = None,
    extra_keys: Mapping[str, Any] | None = None,
    runner: CommandRunner = default_runner,
    repo: Path | None = None,
) -> dict[str, Any]:
    """Execute one of the seven Change Transitions strictly through ChangeStore operations."""
    if transition not in TRANSITION_KINDS:
        raise TransitionOperationError(
            "invalid_transition",
            f"unsupported transition: {transition!r}",
        )
    _reject_forbidden_keys(extra_keys, context=transition)
    if not harness.strip() or not session.strip():
        raise TransitionOperationError(
            "invalid_transition",
            "harness and session must be non-empty strings",
        )

    loaded = store.read_record(ref, include_history=False, include_transitions=True)
    record: dict[str, Any] = dict(loaded["record"])
    cur_maturity = str(record["maturity"])
    cur_lifecycle = str(record["lifecycle"])

    if cur_lifecycle in TERMINAL_LIFECYCLES:
        raise TransitionOperationError(
            "terminal_lifecycle",
            f"cannot run {transition!r} on terminal Change {ref} ({cur_lifecycle})",
            detail={"ref": ref, "lifecycle": cur_lifecycle},
        )

    effective_maturity = cur_maturity
    effective_lifecycle: str | None = None
    effective_reason: str | None = None
    effective_handoff: dict[str, Any] | None = None
    effective_changeset: str | None = None
    effective_audit_run: str | None = None
    effective_reviewed: str | None = None
    effective_audited: str | None = None

    holder = record.get("holder")
    caller_holds = _is_holder(holder, position=position, session=session)

    if transition == "claim":
        if cur_lifecycle == "Submitted":
            raise TransitionOperationError(
                "not_available",
                f"claim cannot run on a Submitted Change; {ref} is {cur_lifecycle}",
                detail={"ref": ref, "lifecycle": cur_lifecycle},
            )
        if holder and not caller_holds:
            raise TransitionOperationError(
                "held_change",
                f"{ref} is held by another holder",
                detail={"ref": ref, "holder": dict(holder)},
            )
        if not _is_maturity_lifecycle_valid(cur_maturity, cur_lifecycle):
            raise TransitionOperationError(
                "invalid_lifecycle_state",
                f"{ref} holds incompatible Maturity {cur_maturity!r} and Lifecycle {cur_lifecycle!r}",
                detail={
                    "ref": ref,
                    "maturity": cur_maturity,
                    "lifecycle": cur_lifecycle,
                },
            )
        if cur_lifecycle == "Available":
            effective_lifecycle = (
                "Applying" if cur_maturity == "Applicable" else "Refining"
            )
        elif cur_lifecycle == "Verifying":
            effective_lifecycle = "Verifying"
        elif holder and caller_holds:
            effective_lifecycle = cur_lifecycle
        else:
            raise TransitionOperationError(
                "not_available",
                f"claim runs only on an Available or Verifying Change; {ref} is {cur_lifecycle}",
                detail={"ref": ref, "lifecycle": cur_lifecycle},
            )
    elif transition in ("release", "submit") and not caller_holds:
        raise TransitionOperationError(
            "not_holder",
            f"only the holder of {ref} runs {transition!r}",
            detail={"ref": ref, "transition": transition},
        )
    if transition == "claim":
        pass
    elif transition == "release":
        if handoff is None:
            raise TransitionOperationError(
                "missing_handoff",
                "release Transition requires a handoff payload",
            )
        effective_handoff = validate_handoff(handoff)
        if not _is_maturity_lifecycle_valid(cur_maturity, cur_lifecycle):
            raise TransitionOperationError(
                "invalid_lifecycle_state",
                f"{ref} holds incompatible Maturity {cur_maturity!r} and Lifecycle {cur_lifecycle!r}",
                detail={
                    "ref": ref,
                    "maturity": cur_maturity,
                    "lifecycle": cur_lifecycle,
                },
            )
        effective_lifecycle = (
            "Verifying" if cur_lifecycle == "Verifying" else "Available"
        )
    elif transition == "submit":
        effective_lifecycle = "Submitted"
    elif transition == "advance":
        if not _is_maturity_lifecycle_valid(cur_maturity, cur_lifecycle):
            raise TransitionOperationError(
                "invalid_lifecycle_state",
                f"{ref} holds incompatible Maturity {cur_maturity!r} and Lifecycle {cur_lifecycle!r}",
                detail={
                    "ref": ref,
                    "maturity": cur_maturity,
                    "lifecycle": cur_lifecycle,
                },
            )
        if target_maturity not in MATURITIES:
            raise TransitionOperationError(
                "invalid_transition",
                f"advance requires valid target_maturity, got {target_maturity!r}",
            )
        cur_idx = MATURITIES.index(cur_maturity)
        tgt_idx = MATURITIES.index(target_maturity)
        if tgt_idx <= cur_idx:
            raise TransitionOperationError(
                "invalid_transition",
                f"advance requires target_maturity higher than {cur_maturity!r}, got {target_maturity!r}",
            )
        if cur_lifecycle in ("Refining", "Applying") and not holder:
            raise TransitionOperationError(
                "invalid_lifecycle_state",
                f"unheld {cur_lifecycle} Change {ref} cannot advance",
                detail={
                    "ref": ref,
                    "maturity": cur_maturity,
                    "lifecycle": cur_lifecycle,
                },
            )
        children = _children_of(store, ref)
        is_parent = len(children) > 0
        if target_maturity == "Applicable" and is_parent:
            raise TransitionOperationError(
                "parent_not_applicable",
                f"Parent Change {ref} never reaches Applicable",
                detail={"ref": ref, "children": [c["ref"] for c in children]},
            )
        if is_parent and (reviewed is not None or audited is not None):
            raise TransitionOperationError(
                "parent_binds_nothing",
                f"Parent Change {ref} binds no branch head",
                detail={"ref": ref},
            )
        is_bare_non_hotfix_root = (
            not is_parent
            and record.get("parent") is None
            and not has_emergency_hotfix_marker(str(record.get("body") or ""))
        )
        if target_maturity in ("Sliced", "Applicable") and is_bare_non_hotfix_root:
            raise TransitionOperationError(
                "outcome_parent_required",
                (
                    f"non-hotfix bare root Change {ref} cannot advance to {target_maturity} "
                    "without an Outcome Parent or Children; slice Children under it or "
                    "authorize a single-PR emergency hotfix"
                ),
                detail={"ref": ref, "target_maturity": target_maturity},
            )
        if (
            target_maturity == "Sliced"
            and is_parent
            and record.get("parent") is None
            and not has_emergency_hotfix_marker(str(record.get("body") or ""))
        ):
            active_children = [
                c for c in children if c.get("lifecycle") != "Abandoned"
            ]
            if len(active_children) == 1:
                try:
                    sole_child_rec = store.read_record(
                        str(active_children[0]["ref"]),
                        include_history=False,
                        include_transitions=False,
                    )["record"]
                except ChangeStoreError:
                    sole_child_rec = None
                if sole_child_rec is not None:
                    restated, detail = is_shell_parent_restated_output(
                        str(record.get("body") or ""),
                        str(sole_child_rec.get("body") or ""),
                    )
                    if restated:
                        raise TransitionOperationError(
                            "outcome_parent_required",
                            (
                                f"single-Child shell Parent {ref} cannot advance to Sliced "
                                f"because sole Child {active_children[0]['ref']} restates its Output ({detail})"
                            ),
                            detail={
                                "ref": ref,
                                "child": active_children[0]["ref"],
                                "target_maturity": target_maturity,
                            },
                        )
        if (
            target_maturity in ("Sliced", "Applicable")
            and not is_parent
            and isinstance(record.get("parent"), str)
            and str(record.get("parent")).strip()
        ):
            parent_ref = str(record["parent"]).strip()
            parent_rec: dict[str, Any] | None = None
            try:
                parent_rec = store.read_record(
                    parent_ref, include_history=False, include_transitions=False
                )["record"]
            except ChangeStoreError:
                parent_rec = None
            if (
                parent_rec is not None
                and parent_rec.get("parent") is None
                and not has_emergency_hotfix_marker(str(parent_rec.get("body") or ""))
            ):
                restated, detail = is_shell_parent_restated_output(
                    str(parent_rec.get("body") or ""),
                    str(record.get("body") or ""),
                )
                if restated:
                    parent_children = _children_of(store, parent_ref)
                    active_siblings = [
                        c for c in parent_children if c.get("lifecycle") != "Abandoned"
                    ]
                    if (
                        len(active_siblings) == 1
                        and active_siblings[0].get("ref") == ref
                    ):
                        raise TransitionOperationError(
                            "outcome_parent_required",
                            (
                                f"sole Child {ref} of single-Child shell Parent {parent_ref} "
                                f"cannot advance to {target_maturity} ({detail})"
                            ),
                            detail={
                                "ref": ref,
                                "parent": parent_ref,
                                "target_maturity": target_maturity,
                            },
                        )
        if tgt_idx >= MATURITIES.index("Framed"):
            missing_priority = [
                key
                for key in ("priority", "primary_value", "investment")
                if not record.get(key)
            ]
            if missing_priority:
                raise TransitionOperationError(
                    "missing_priority_decision",
                    f"advance to {target_maturity} requires priority, primary_value, and investment; missing: {', '.join(missing_priority)}",
                    detail={"missing": missing_priority},
                )
        if target_maturity == "Framed":
            if reviewed is not None or audited is not None or audit_run is not None:
                raise TransitionOperationError(
                    "invalid_transition",
                    "advance to Framed carries no reviewed, audited, or audit_run key",
                )
        elif target_maturity == "Sliced":
            if audited is not None or audit_run is not None:
                raise TransitionOperationError(
                    "invalid_transition",
                    "advance to Sliced carries no audited or audit_run key",
                )
            if not is_parent:
                if not reviewed or not reviewed.strip():
                    raise TransitionOperationError(
                        "missing_reviewed",
                        "advance of a Leaf to Sliced requires reviewed commit SHA",
                        detail={"ref": ref},
                    )
                effective_reviewed = reviewed.strip()
                if not _SHA_RE.fullmatch(effective_reviewed):
                    raise TransitionOperationError(
                        "invalid_transition",
                        f"reviewed must be a 40-character lowercase hexadecimal commit, got {reviewed!r}",
                        detail={"ref": ref, "reviewed": reviewed},
                    )
                num = _change_number(ref)
                origin_refs = _list_origin_change_refs(num, runner=runner, repo=repo)
                resolved = _resolve_truth_branch(origin_refs, num)
                branch_label = resolved[0] if resolved is not None else f"refine/{num}"
                branch_tip = resolved[1] if resolved is not None else None
                if branch_tip != effective_reviewed:
                    raise TransitionOperationError(
                        "reviewed_not_tip",
                        f"reviewed commit {effective_reviewed} is not the tip of {branch_label} on origin",
                        detail={
                            "ref": ref,
                            "reviewed": effective_reviewed,
                            "branch_tip": branch_tip,
                        },
                    )
                _push_immutable_binding(
                    ref,
                    num=num,
                    kind="reviewed",
                    sha=effective_reviewed,
                    existing_refs=origin_refs,
                    runner=runner,
                    repo=repo,
                )
        elif target_maturity == "Applicable":
            if cur_maturity != "Sliced":
                raise TransitionOperationError(
                    "invalid_transition",
                    f"advance to Applicable requires current Maturity Sliced, got {cur_maturity!r}",
                )
            if reviewed is not None:
                raise TransitionOperationError(
                    "invalid_transition",
                    "advance to Applicable carries no reviewed key",
                )
            if not audit_run or not audit_run.strip():
                raise TransitionOperationError(
                    "missing_audit_run",
                    "advance from Sliced to Applicable requires a sealed audit_run token",
                )
            validate_no_operator_words(audit_run, field_name="audit_run")
            effective_audit_run = audit_run.strip()
            _require_approved_audit(ref, effective_audit_run, runner=runner, repo=repo)
            if not audited or not audited.strip():
                raise TransitionOperationError(
                    "missing_audited",
                    "advance of a Leaf to Applicable requires audited commit SHA",
                    detail={"ref": ref},
                )
            effective_audited = audited.strip()
            if not _SHA_RE.fullmatch(effective_audited):
                raise TransitionOperationError(
                    "invalid_transition",
                    f"audited must be a 40-character lowercase hexadecimal commit, got {audited!r}",
                    detail={"ref": ref, "audited": audited},
                )
            num = _change_number(ref)
            origin_refs = _list_origin_change_refs(num, runner=runner, repo=repo)
            resolved = _resolve_truth_branch(origin_refs, num)
            branch_label = resolved[0] if resolved is not None else f"refine/{num}"
            branch_tip = resolved[1] if resolved is not None else None
            if branch_tip != effective_audited:
                raise TransitionOperationError(
                    "audited_not_tip",
                    f"audited commit {effective_audited} is not the tip of {branch_label} on origin",
                    detail={
                        "ref": ref,
                        "audited": effective_audited,
                        "branch_tip": branch_tip,
                    },
                )
            _push_immutable_binding(
                ref,
                num=num,
                kind="audited",
                sha=effective_audited,
                existing_refs=origin_refs,
                runner=runner,
                repo=repo,
            )
        effective_maturity = target_maturity
        if target_maturity == "Applicable" and cur_lifecycle == "Refining":
            effective_lifecycle = "Applying"
        else:
            effective_lifecycle = cur_lifecycle
    elif transition == "lower":
        if not _is_maturity_lifecycle_valid(cur_maturity, cur_lifecycle):
            raise TransitionOperationError(
                "invalid_lifecycle_state",
                f"{ref} holds incompatible Maturity {cur_maturity!r} and Lifecycle {cur_lifecycle!r}",
                detail={
                    "ref": ref,
                    "maturity": cur_maturity,
                    "lifecycle": cur_lifecycle,
                },
            )
        if target_maturity not in MATURITIES:
            raise TransitionOperationError(
                "invalid_transition",
                f"lower requires valid target_maturity, got {target_maturity!r}",
            )
        cur_idx = MATURITIES.index(cur_maturity)
        tgt_idx = MATURITIES.index(target_maturity)
        if tgt_idx >= cur_idx:
            raise TransitionOperationError(
                "invalid_transition",
                f"lower requires target_maturity lower than {cur_maturity!r}, got {target_maturity!r}",
            )
        if not reason or not reason.strip():
            raise TransitionOperationError(
                "missing_reason",
                "lower Transition requires a non-empty reason",
            )
        validate_no_operator_words(reason, field_name="reason")
        if target_maturity == "Proposed":
            num = _change_number(ref)
            origin_refs = _list_origin_change_refs(num, runner=runner, repo=repo)
            resolved = _resolve_truth_branch(origin_refs, num)
            if resolved is not None:
                _, branch_tip = resolved
                _push_immutable_binding(
                    ref,
                    num=num,
                    kind="kept",
                    sha=branch_tip,
                    existing_refs=origin_refs,
                    runner=runner,
                    repo=repo,
                )
        effective_maturity = target_maturity
        if cur_lifecycle in ("Applying", "Verifying"):
            effective_lifecycle = "Refining" if holder else "Available"
        elif cur_lifecycle == "Refining" and not holder:
            effective_lifecycle = "Available"
        else:
            effective_lifecycle = cur_lifecycle
        effective_reason = reason.strip()
    elif transition == "applied":
        children = _children_of(store, ref)
        if children:
            open_children = [
                c["ref"]
                for c in children
                if c.get("lifecycle") not in TERMINAL_LIFECYCLES
            ]
            if open_children:
                raise TransitionOperationError(
                    "open_children",
                    f"Parent Change {ref} cannot close Applied while Children remain open: {', '.join(open_children)}",
                    detail={"open_children": open_children},
                )
            if changeset is not None:
                raise TransitionOperationError(
                    "invalid_transition",
                    "Parent Change applied Transition carries no changeset key",
                )
            if audit_run is not None and audit_run.strip():
                validate_no_operator_words(audit_run, field_name="audit_run")
                effective_audit_run = audit_run.strip()
        elif is_none_declarations_leaf(str(record.get("body") or "")):
            if changeset is not None and changeset.strip():
                raise TransitionOperationError(
                    "invalid_none_leaf_applied",
                    "none-Declarations Leaf closes Applied with no changeset key",
                    detail={"ref": ref},
                )
            if not audit_run or not audit_run.strip():
                raise TransitionOperationError(
                    "missing_audit_run",
                    "none-Declarations Leaf requires a sealed audit_run binding default-branch head and record revision",
                    detail={"ref": ref},
                )
            if default_branch_head is not None and not _SHA_RE.fullmatch(
                default_branch_head.strip()
            ):
                raise TransitionOperationError(
                    "invalid_none_leaf_applied",
                    f"default_branch_head must be a 40-hex commit SHA, got {default_branch_head!r}",
                )
            if audited_revision is not None and audited_revision.strip() != str(
                record["revision"]
            ):
                raise TransitionOperationError(
                    "stale_revision",
                    f"audited revision {audited_revision!r} does not match stored revision {record['revision']!r}",
                )
            validate_no_operator_words(audit_run, field_name="audit_run")
            effective_audit_run = audit_run.strip()
        else:
            if not changeset or not changeset.strip():
                raise TransitionOperationError(
                    "missing_changeset",
                    "Changeset Leaf requires changeset naming the merged Changeset and merge commit",
                    detail={"ref": ref},
                )
            validate_no_operator_words(changeset, field_name="changeset")
            effective_changeset = changeset.strip()
            _require_merge_on_default_branch(
                ref, effective_changeset, runner=runner, repo=repo
            )
        effective_lifecycle = "Applied"
    elif transition == "abandoned":
        num = _change_number(ref)
        origin_refs = _list_origin_change_refs(num, runner=runner, repo=repo)
        resolved = _resolve_truth_branch(origin_refs, num)
        if resolved is not None:
            _, branch_tip = resolved
            _push_immutable_binding(
                ref,
                num=num,
                kind="kept",
                sha=branch_tip,
                existing_refs=origin_refs,
                runner=runner,
                repo=repo,
            )
        effective_lifecycle = "Abandoned"

    comment_yaml = render_transition_comment(
        transition,
        effective_maturity,
        harness,
        session,
        position=position,
        machine=machine,
        worktree=worktree,
        reason=effective_reason,
        handoff=effective_handoff,
        changeset=effective_changeset,
        audit_run=effective_audit_run,
        reviewed=effective_reviewed,
        audited=effective_audited,
    )
    parse_and_validate_transition_comment(comment_yaml)

    written = store.write_transition(
        ref,
        transition,
        effective_maturity,
        harness.strip(),
        session.strip(),
        position=position.strip() if position and position.strip() else None,
        machine=machine.strip() if machine and machine.strip() else None,
        worktree=worktree.strip() if worktree and worktree.strip() else None,
        reason=effective_reason,
        handoff=effective_handoff,
        changeset=effective_changeset,
        audit_run=effective_audit_run,
        reviewed=effective_reviewed,
        audited=effective_audited,
        lifecycle=effective_lifecycle,
    )
    return {
        "record": written["record"],
        "comment_ref": written["comment_ref"],
        "comment_yaml": comment_yaml,
    }


def decide_change(
    store: ChangeStore,
    ref: str,
    *,
    priority: str,
    primary_value: str,
    investment: str,
    shared_config_path: Path | None = None,
    org_config_path: Path | None = None,
    extra_keys: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a decision to work on a Submitted Change without writing a Transition comment."""
    _reject_forbidden_keys(extra_keys, context="decide")
    if priority not in PRIORITIES:
        raise TransitionOperationError(
            "invalid_decision_value",
            f"unsupported priority: {priority!r}",
            detail={"field": "priority", "value": priority},
        )
    if primary_value not in PRIMARY_VALUES:
        raise TransitionOperationError(
            "invalid_decision_value",
            f"unsupported primary_value: {primary_value!r}",
            detail={"field": "primary_value", "value": primary_value},
        )
    if investment not in INVESTMENTS:
        raise TransitionOperationError(
            "invalid_decision_value",
            f"unsupported investment: {investment!r}",
            detail={"field": "investment", "value": investment},
        )

    loaded = store.read_record(ref, include_history=False, include_transitions=False)
    record: dict[str, Any] = dict(loaded["record"])
    cur_maturity = str(record["maturity"])
    cur_lifecycle = str(record["lifecycle"])
    if cur_lifecycle != "Submitted":
        raise TransitionOperationError(
            "not_submitted",
            f"decide runs only on a Submitted Change, got Lifecycle {cur_lifecycle!r}",
            detail={"ref": ref, "lifecycle": cur_lifecycle},
        )

    is_non_hotfix_root = record.get(
        "parent"
    ) is None and not has_emergency_hotfix_marker(str(record.get("body") or ""))
    if is_non_hotfix_root:
        product = str(record.get("product") or "")
        cap = resolve_active_root_outcomes_limit(
            product,
            shared_config_path=shared_config_path,
            org_config_path=org_config_path,
        )
        listed = store.list_records(
            product=product,
            lifecycle=sorted(ACTIVE_ROOT_OUTCOME_LIFECYCLES),
        )
        if listed.get("partial"):
            raise TransitionOperationError(
                "partial_read",
                f"active root Outcome listing for {product!r} was partial; refusing decide on {ref}",
                detail={"ref": ref, "product": product},
            )
        active_roots = [
            str(item.get("ref") or "")
            for item in listed.get("records", [])
            if isinstance(item, Mapping)
            and str(item.get("ref") or "") != ref
            and item.get("product") == product
            and item.get("parent") is None
            and item.get("lifecycle") in ACTIVE_ROOT_OUTCOME_LIFECYCLES
            and not has_emergency_hotfix_marker(str(item.get("body") or ""))
        ]
        if len(active_roots) >= cap["limit"]:
            raise TransitionOperationError(
                "active_root_outcomes_limit_exceeded",
                (
                    f"Product {product!r} already has {len(active_roots)} active non-hotfix root "
                    f"Outcome(s) at limit {cap['limit']} (source: {cap['source']}): "
                    f"{', '.join(active_roots)}"
                ),
                detail={
                    "ref": ref,
                    "product": product,
                    "active_roots": active_roots,
                    "count": len(active_roots),
                    "limit": cap["limit"],
                    "source": cap["source"],
                    "config_path": cap["config_path"],
                },
            )

    if record.get("holder"):
        target_lifecycle = "Applying" if cur_maturity == "Applicable" else "Refining"
    else:
        target_lifecycle = "Available"

    published = store.publish_revision(
        ref,
        str(record["revision"]),
        metadata_patch={
            "priority": priority,
            "primary_value": primary_value,
            "investment": investment,
            "lifecycle": target_lifecycle,
        },
        body=None,
    )
    return {"record": published["record"]}


def set_lifecycle(
    store: ChangeStore,
    ref: str,
    *,
    target_lifecycle: str,
    extra_keys: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Move an Applicable Change between Applying and Verifying without writing a Transition comment."""
    _reject_forbidden_keys(extra_keys, context="lifecycle")
    loaded = store.read_record(ref, include_history=False, include_transitions=False)
    record: dict[str, Any] = dict(loaded["record"])
    cur_maturity = str(record["maturity"])
    cur_lifecycle = str(record["lifecycle"])

    valid_move = (
        cur_maturity == "Applicable"
        and bool(record.get("holder"))
        and (
            (cur_lifecycle == "Applying" and target_lifecycle == "Verifying")
            or (cur_lifecycle == "Verifying" and target_lifecycle == "Applying")
        )
    )
    if not valid_move:
        raise TransitionOperationError(
            "invalid_lifecycle_state",
            f"lifecycle move to {target_lifecycle!r} is refused on {ref} "
            f"(Maturity {cur_maturity!r}, Lifecycle {cur_lifecycle!r})",
            detail={
                "ref": ref,
                "maturity": cur_maturity,
                "lifecycle": cur_lifecycle,
                "target_lifecycle": target_lifecycle,
            },
        )

    published = store.publish_revision(
        ref,
        str(record["revision"]),
        metadata_patch={"lifecycle": target_lifecycle},
        body=None,
    )
    return {"record": published["record"]}


def _read_json_file(path: Path) -> dict[str, Any]:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TransitionOperationError(
            "invalid_input", f"cannot read JSON payload {path}: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise TransitionOperationError(
            "invalid_input", f"JSON payload {path} must be an object"
        )
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Execute Change Transitions and non-Transition decide writes over a Change Store."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--repo", type=Path, required=True)
        p.add_argument("--ref", required=True)
        p.add_argument("--scratch-dir", type=Path, default=None)

    def _add_provenance(p: argparse.ArgumentParser) -> None:
        p.add_argument("--harness", required=True)
        p.add_argument("--session", required=True)
        p.add_argument("--position", default=None)
        p.add_argument("--machine", default=None)
        p.add_argument("--worktree", default=None)

    for simple in ("claim", "submit", "abandoned"):
        sp = sub.add_parser(simple)
        _add_common(sp)
        _add_provenance(sp)

    p_release = sub.add_parser("release")
    _add_common(p_release)
    _add_provenance(p_release)
    p_release.add_argument("--handoff-file", type=Path, required=True)

    p_advance = sub.add_parser("advance")
    _add_common(p_advance)
    _add_provenance(p_advance)
    p_advance.add_argument("--to", dest="target_maturity", required=True)
    p_advance.add_argument("--audit-run", default=None)
    p_advance.add_argument("--reviewed", default=None)
    p_advance.add_argument("--audited", default=None)

    p_bindings = sub.add_parser("bindings")
    _add_common(p_bindings)

    p_lower = sub.add_parser("lower")
    _add_common(p_lower)
    _add_provenance(p_lower)
    p_lower.add_argument("--to", dest="target_maturity", required=True)
    p_lower.add_argument("--reason-file", type=Path, required=True)

    p_applied = sub.add_parser("applied")
    _add_common(p_applied)
    _add_provenance(p_applied)
    p_applied.add_argument("--changeset", default=None)
    p_applied.add_argument("--audit-run", default=None)
    p_applied.add_argument("--default-branch-head", default=None)
    p_applied.add_argument("--audited-revision", default=None)

    p_decide = sub.add_parser("decide")
    _add_common(p_decide)
    p_decide.add_argument("--priority", required=True)
    p_decide.add_argument("--primary-value", required=True)
    p_decide.add_argument("--investment", required=True)
    p_decide.add_argument("--shared-config", type=Path, default=None)
    p_decide.add_argument("--org-config", type=Path, default=None)

    p_lifecycle = sub.add_parser("lifecycle")
    _add_common(p_lifecycle)
    p_lifecycle.add_argument("--to", dest="target_lifecycle", required=True)

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
    store: ChangeStore | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    try:
        active_store = (
            store
            if store is not None
            else open_store(
                args.repo,
                runner=runner,
                scratch_dir=args.scratch_dir,
            )
        )
        cmd = str(args.command)
        if cmd == "decide":
            shared_cfg = (
                args.shared_config
                if args.shared_config is not None
                else (
                    Path.home()
                    / ".config"
                    / "engineering.outcome"
                    / "orchestration.toml"
                )
            )
            org_cfg = (
                args.org_config
                if args.org_config is not None
                else _discover_org_config_path(args.repo, active_store)
            )
            result = decide_change(
                active_store,
                args.ref,
                priority=args.priority,
                primary_value=args.primary_value,
                investment=args.investment,
                shared_config_path=shared_cfg,
                org_config_path=org_cfg,
            )
        elif cmd == "lifecycle":
            result = set_lifecycle(
                active_store,
                args.ref,
                target_lifecycle=args.target_lifecycle,
            )
        elif cmd == "bindings":
            result = read_bindings(
                active_store,
                args.ref,
                runner=runner,
                repo=args.repo,
            )
        else:
            handoff_data = (
                _read_json_file(args.handoff_file) if cmd == "release" else None
            )
            reason_text = (
                args.reason_file.read_text(encoding="utf-8").strip()
                if cmd == "lower"
                else None
            )
            result = apply_transition(
                active_store,
                args.ref,
                cmd,
                harness=args.harness,
                session=args.session,
                target_maturity=getattr(args, "target_maturity", None),
                position=args.position,
                machine=args.machine,
                worktree=args.worktree,
                reason=reason_text,
                handoff=handoff_data,
                changeset=getattr(args, "changeset", None),
                audit_run=getattr(args, "audit_run", None),
                reviewed=getattr(args, "reviewed", None),
                audited=getattr(args, "audited", None),
                default_branch_head=getattr(args, "default_branch_head", None),
                audited_revision=getattr(args, "audited_revision", None),
                runner=runner,
                repo=args.repo,
            )
    except Exception as exc:  # noqa: BLE001
        to_dict_fn = getattr(exc, "to_dict", None)
        if callable(to_dict_fn):
            payload = to_dict_fn()
        else:
            payload = {"code": "error", "message": str(exc)}
        print(json.dumps({"status": "failed", "error": payload}, indent=2))
        return 1

    print(json.dumps({"status": "succeeded", **result}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
