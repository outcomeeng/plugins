"""GitHub Change Store adapter over issues, organization issue fields, and comments."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TypeVar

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
    from runtime import (
        CommandRunner,
        default_runner,
        exec_command,
        write_payload_file,
    )
    from store import (
        CHANGE_REF_RE,
        DEFAULT_BODY_SIZE_LIMIT,
        INVESTMENTS,
        LIFECYCLES,
        MATURITIES,
        PRIMARY_VALUES,
        PRIORITIES,
        REPO_SLUG_RE,
        TRANSITION_KINDS,
        ChangeStoreError,
        is_valid_uri,
    )
else:
    _rt = _load_sibling("runtime")
    CommandRunner = _rt.CommandRunner
    default_runner = _rt.default_runner
    exec_command = _rt.exec_command
    write_payload_file = _rt.write_payload_file
    _st = _load_sibling("store")
    CHANGE_REF_RE = _st.CHANGE_REF_RE
    DEFAULT_BODY_SIZE_LIMIT = _st.DEFAULT_BODY_SIZE_LIMIT
    INVESTMENTS = _st.INVESTMENTS
    LIFECYCLES = _st.LIFECYCLES
    MATURITIES = _st.MATURITIES
    PRIMARY_VALUES = _st.PRIMARY_VALUES
    PRIORITIES = _st.PRIORITIES
    REPO_SLUG_RE = _st.REPO_SLUG_RE
    TRANSITION_KINDS = _st.TRANSITION_KINDS
    ChangeStoreError = _st.ChangeStoreError
    is_valid_uri = _st.is_valid_uri

DEFAULT_PAGE_BOUND: Final = 10
ORG_FIELDS_PAGE_LIMIT: Final = 50
ISSUE_FIELD_VALUES_LIMIT: Final = 50
BLOCKERS_PAGE_LIMIT: Final = 100
EDITS_PAGE_LIMIT: Final = 100
COMMENTS_PAGE_SIZE: Final = 100

# The options change-graph writes into each single-select field. A field may hold
# further options; only a missing written option fails the check.
EXPECTED_FIELD_OPTIONS: Final[dict[str, frozenset[str]]] = {
    "Priority": frozenset(PRIORITIES),
    "Maturity": frozenset(MATURITIES),
    "Lifecycle": frozenset(LIFECYCLES),
    "Value": frozenset(PRIMARY_VALUES),
    "Investment": frozenset(INVESTMENTS),
}

KEY_TO_SINGLE_SELECT_FIELD: Final[dict[str, str]] = {
    "product": "Product",
    "maturity": "Maturity",
    "lifecycle": "Lifecycle",
    "priority": "Priority",
    "primary_value": "Value",
    "investment": "Investment",
}
KEY_TO_TEXT_FIELD: Final[dict[str, str]] = {
    "predecessors": "Predecessors",
    "base": "Base",
    "design": "Design",
}
PARENT_FIELD_NAME: Final = "Parent"

_QUERY_ORG_FIELDS: Final = (
    "query($l:String!){organization(login:$l){issueFields(first:50){nodes{"
    "... on IssueFieldSingleSelect{id name options{id name}}"
    " ... on IssueFieldText{id name}"
    " ... on IssueFieldNumber{id name}"
    "}}}}"
)
_QUERY_ISSUE: Final = (
    "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){"
    "id number title body state createdAt lastEditedAt assignees(first:10){nodes{login}}"
    " issueFieldValues(first:50){pageInfo{hasNextPage} nodes{"
    "... on IssueFieldSingleSelectValue{name field{... on IssueFieldSingleSelect{name}}}"
    " ... on IssueFieldTextValue{value field{... on IssueFieldText{name}}}"
    " ... on IssueFieldNumberValue{value field{... on IssueFieldNumber{name}}}"
    "}}}}}"
)
_QUERY_EDITS: Final = (
    "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){"
    "userContentEdits(first:100){totalCount nodes{editedAt editor{login} diff}}"
    "}}}"
)
_QUERY_COMMENTS: Final = (
    "query($o:String!,$r:String!,$n:Int!,$after:String){repository(owner:$o,name:$r){"
    "issue(number:$n){comments(first:100,after:$after){pageInfo{hasNextPage endCursor}"
    " nodes{id url createdAt body}}}}}"
)
_CLOSED_LIFECYCLES: Final[frozenset[str]] = frozenset({"Applied", "Abandoned"})
_QUERY_LIST_ISSUES: Final = (
    "query($o:String!,$r:String!,$after:String,$f:IssueFilters){repository(owner:$o,name:$r){"
    "issues(first:100,after:$after,filterBy:$f){pageInfo{hasNextPage endCursor} nodes{"
    "id number title body state createdAt lastEditedAt assignees(first:10){nodes{login}}"
    " comments(first:100){pageInfo{hasNextPage} nodes{id url createdAt body}}"
    " blockedBy(first:100){pageInfo{hasNextPage} nodes{number repository{nameWithOwner}}}"
    " issueFieldValues(first:50){pageInfo{hasNextPage} nodes{"
    "... on IssueFieldSingleSelectValue{name field{... on IssueFieldSingleSelect{name}}}"
    " ... on IssueFieldTextValue{value field{... on IssueFieldText{name}}}"
    " ... on IssueFieldNumberValue{value field{... on IssueFieldNumber{name}}}"
    "}}}}}}"
)
_QUERY_CHILDREN: Final = (
    "query($o:String!,$r:String!,$p:Float!,$after:String){repository(owner:$o,name:$r){"
    "issues(first:100,after:$after,filterBy:{states:[OPEN,CLOSED],"
    'issueFieldValues:[{fieldName:"Parent",numberValue:$p}]}){'
    "pageInfo{hasNextPage endCursor} nodes{number state"
    " issueFieldValues(first:50){pageInfo{hasNextPage} nodes{"
    "... on IssueFieldSingleSelectValue{name field{... on IssueFieldSingleSelect{name}}}"
    "}}}}}}"
)
_MUTATION_SET_FIELDS: Final = (
    "mutation($i:ID!,$fields:[IssueFieldCreateOrUpdateInput!]!){"
    "setIssueFieldValue(input:{issueId:$i,issueFields:$fields}){clientMutationId}}"
)

_YAML_BLOCK_RE: Final = re.compile(
    r"^\s*```yaml\s*\r?\n(?P<body>.*?)\r?\n```\s*$",
    re.DOTALL,
)
_ISO_PREFIX_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def _build_list_records_filter(
    product: str | None,
    lifecycle: Sequence[str] | None,
) -> dict[str, Any]:
    unique_lifecycles = list(dict.fromkeys(lifecycle)) if lifecycle else []
    if unique_lifecycles and all(
        val not in _CLOSED_LIFECYCLES for val in unique_lifecycles
    ):
        states = ["OPEN"]
    elif unique_lifecycles and all(
        val in _CLOSED_LIFECYCLES for val in unique_lifecycles
    ):
        states = ["CLOSED"]
    else:
        states = ["OPEN", "CLOSED"]

    issue_field_values: list[dict[str, str]] = []
    if product is not None:
        issue_field_values.append(
            {"fieldName": "Product", "singleSelectOptionValue": product}
        )
    if len(unique_lifecycles) == 1:
        issue_field_values.append(
            {
                "fieldName": "Lifecycle",
                "singleSelectOptionValue": unique_lifecycles[0],
            }
        )

    issue_filter: dict[str, Any] = {"states": states}
    if issue_field_values:
        issue_filter["issueFieldValues"] = issue_field_values
    return issue_filter


def _parse_change_ref(ref: str, declared_repo: str) -> tuple[str, str, int]:
    if not CHANGE_REF_RE.fullmatch(ref):
        raise ChangeStoreError(
            "invalid_state",
            f"malformed change reference: {ref!r}",
            detail={"ref": ref},
        )
    repo_part, num_part = ref.rsplit("#", 1)
    if repo_part != declared_repo:
        raise ChangeStoreError(
            "invalid_state",
            f"change reference {ref!r} does not belong to declared store {declared_repo!r}",
            detail={"ref": ref, "declared_repository": declared_repo},
        )
    owner, repo = repo_part.split("/", 1)
    return owner, repo, int(num_part)


def _unquote_yaml_scalar(raw: str) -> str | None:
    text = raw.strip()
    if text in ("", "null", "~"):
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _parse_yaml_comment_block(body: str) -> dict[str, Any] | None:
    match = _YAML_BLOCK_RE.match(body)
    if match is None:
        return None
    lines = match.group("body").splitlines()
    data: dict[str, Any] = {}
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            idx += 1
            continue
        if ":" not in line or line.startswith(" "):
            return None
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val_stripped = raw_val.strip()
        if key == "handoff" and val_stripped == "":
            handoff: dict[str, Any] = {}
            idx += 1
            while idx < len(lines) and (
                lines[idx].startswith("  ") or not lines[idx].strip()
            ):
                sub = lines[idx]
                if not sub.strip():
                    idx += 1
                    continue
                if sub.startswith("  ") and not sub.startswith("    ") and ":" in sub:
                    sub_key, sub_raw = sub.strip().split(":", 1)
                    sub_key = sub_key.strip()
                    sub_val = sub_raw.strip()
                    if sub_val.startswith("[") and sub_val.endswith("]"):
                        inner = sub_val[1:-1].strip()
                        if not inner:
                            handoff[sub_key] = []
                        else:
                            handoff[sub_key] = [
                                _unquote_yaml_scalar(part) or ""
                                for part in inner.split(",")
                            ]
                        idx += 1
                    elif sub_val == "":
                        items: list[str] = []
                        idx += 1
                        while idx < len(lines) and lines[idx].startswith("    - "):
                            item = _unquote_yaml_scalar(lines[idx][6:])
                            items.append(item or "")
                            idx += 1
                        handoff[sub_key] = items
                    else:
                        handoff[sub_key] = _unquote_yaml_scalar(sub_val)
                        idx += 1
                else:
                    idx += 1
            data["handoff"] = handoff
        else:
            data[key] = _unquote_yaml_scalar(val_stripped)
            idx += 1
    return data


def _format_yaml_scalar(value: str) -> str:
    if any(ch in value for ch in (":", "#", '"', "'", "\n", "[", "]", "{", "}")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _render_yaml_comment_block(payload: Mapping[str, Any]) -> str:
    lines: list[str] = ["```yaml"]
    for key, value in payload.items():
        if value is None:
            continue
        if key == "handoff" and isinstance(value, Mapping):
            lines.append("handoff:")
            for h_key, h_val in value.items():
                if h_val is None:
                    continue
                if isinstance(h_val, list):
                    if not h_val:
                        lines.append(f"  {h_key}: []")
                    else:
                        lines.append(f"  {h_key}:")
                        for entry in h_val:
                            lines.append(f"    - {_format_yaml_scalar(str(entry))}")
                else:
                    lines.append(f"  {h_key}: {_format_yaml_scalar(str(h_val))}")
        else:
            lines.append(f"{key}: {_format_yaml_scalar(str(value))}")
    lines.append("```")
    return "\n".join(lines) + "\n"


def _field_value_nodes(issue: Mapping[str, Any], ref: str) -> list[Any]:
    """The issue field values an issue query read, refusing a read that reached past its page."""
    conn = issue.get("issueFieldValues") or {}
    if (conn.get("pageInfo") or {}).get("hasNextPage"):
        raise ChangeStoreError(
            "partial_read",
            f"issueFieldValues for {ref} reached past the page of {ISSUE_FIELD_VALUES_LIMIT}",
            detail={"limit": ISSUE_FIELD_VALUES_LIMIT},
        )
    return list(conn.get("nodes") or [])


def _extract_transition_comments(
    comment_nodes: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    transitions: list[dict[str, Any]] = []
    for node in comment_nodes:
        body = node.get("body")
        if not isinstance(body, str):
            continue
        parsed = _parse_yaml_comment_block(body)
        if not parsed:
            continue
        t_kind = parsed.get("transition")
        maturity = parsed.get("maturity")
        harness = parsed.get("harness")
        session = parsed.get("session")
        if (
            t_kind not in TRANSITION_KINDS
            or maturity not in MATURITIES
            or not isinstance(harness, str)
            or not isinstance(session, str)
        ):
            continue
        comment_ref = str(node.get("url") or node.get("id") or "")
        created_at = str(node.get("createdAt") or "")
        if not comment_ref or not _ISO_PREFIX_RE.match(created_at):
            continue
        handoff_val = parsed.get("handoff")
        entry: dict[str, Any] = {
            "comment_ref": comment_ref,
            "created_at": created_at,
            "transition": t_kind,
            "maturity": maturity,
            "harness": harness,
            "session": session,
            "position": parsed.get("position"),
            "machine": parsed.get("machine"),
            "worktree": parsed.get("worktree"),
            "reason": parsed.get("reason"),
            "handoff": dict(handoff_val) if isinstance(handoff_val, Mapping) else None,
            "changeset": parsed.get("changeset"),
            "audit_run": parsed.get("audit_run"),
            "reviewed": parsed.get("reviewed"),
            "audited": parsed.get("audited"),
        }
        transitions.append(entry)
    return transitions


_T = TypeVar("_T")


class GitHubChangeStore:
    """Change Store implementation backed by one GitHub repository."""

    def __init__(
        self,
        *,
        repository: str,
        runner: CommandRunner = default_runner,
        scratch_dir: Path | None = None,
        page_bound: int = DEFAULT_PAGE_BOUND,
        body_size_limit: int = DEFAULT_BODY_SIZE_LIMIT,
    ) -> None:
        if not REPO_SLUG_RE.fullmatch(repository):
            raise ChangeStoreError(
                "invalid_state",
                f"invalid GitHub repository slug: {repository!r}",
                detail={"repository": repository},
            )
        if page_bound < 1:
            raise ValueError("page_bound must be at least 1")
        self.repository = repository
        self.owner, self.repo_name = repository.split("/", 1)
        self._runner = runner
        self._scratch_dir = scratch_dir
        self._page_bound = page_bound
        self._body_size_limit = body_size_limit
        self._payload_counter = 0

    @property
    def body_size_limit(self) -> int:
        return self._body_size_limit

    def _next_payload_name(self, prefix: str, suffix: str) -> str:
        self._payload_counter += 1
        return f"{prefix}-{self._payload_counter}{suffix}"

    def _run_with_scratch(self, fn: Callable[[Path], _T]) -> _T:
        if self._scratch_dir is not None:
            return fn(self._scratch_dir)
        with tempfile.TemporaryDirectory(prefix="change-store-gh-") as tmp:
            return fn(Path(tmp))

    def _graphql(
        self,
        query: str,
        variables: Mapping[str, Any],
        *,
        scratch_dir: Path,
    ) -> dict[str, Any]:
        payload_path = write_payload_file(
            scratch_dir,
            self._next_payload_name("graphql", ".json"),
            {"query": query, "variables": dict(variables)},
        )
        proc = exec_command(
            ["gh", "api", "graphql", "--input", str(payload_path)],
            runner=self._runner,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise ChangeStoreError(
                "invalid_state",
                f"GitHub GraphQL command failed: {detail}",
            )
        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise ChangeStoreError(
                "invalid_state",
                f"GitHub GraphQL returned invalid JSON: {exc}",
            ) from exc
        if not isinstance(parsed, dict):
            raise ChangeStoreError(
                "invalid_state",
                "GitHub GraphQL returned a non-object JSON payload",
            )
        if parsed.get("errors"):
            raise ChangeStoreError(
                "invalid_state",
                f"GitHub GraphQL reported errors: {parsed['errors']}",
            )
        data = parsed.get("data")
        if not isinstance(data, dict):
            raise ChangeStoreError(
                "invalid_state",
                "GitHub GraphQL response missing data object",
            )
        return data

    def _read_org_fields(self, *, scratch_dir: Path) -> dict[str, dict[str, Any]]:
        data = self._graphql(
            _QUERY_ORG_FIELDS,
            {"l": self.owner},
            scratch_dir=scratch_dir,
        )
        org = data.get("organization") or {}
        nodes = ((org.get("issueFields") or {}).get("nodes")) or []
        if len(nodes) >= ORG_FIELDS_PAGE_LIMIT:
            raise ChangeStoreError(
                "partial_read",
                f"organization issueFields reached page limit of {ORG_FIELDS_PAGE_LIMIT}",
                detail={"limit": ORG_FIELDS_PAGE_LIMIT},
            )
        by_name: dict[str, dict[str, Any]] = {}
        for node in nodes:
            if isinstance(node, dict) and node.get("name"):
                by_name[str(node["name"])] = node
        return by_name

    def _check_field_options(
        self,
        org_fields: Mapping[str, Mapping[str, Any]],
        field_names: Sequence[str],
    ) -> None:
        for field_name in field_names:
            expected = EXPECTED_FIELD_OPTIONS.get(field_name)
            if expected is None:
                continue
            field_def = org_fields.get(field_name)
            if field_def is None:
                raise ChangeStoreError(
                    "store_option_mismatch",
                    f"organization issue field {field_name!r} is missing",
                    detail={"field": field_name, "expected": sorted(expected)},
                )
            raw_options = field_def.get("options") or []
            actual = frozenset(
                str(opt["name"])
                for opt in raw_options
                if isinstance(opt, Mapping) and opt.get("name")
            )
            missing = expected - actual
            if missing:
                raise ChangeStoreError(
                    "store_option_mismatch",
                    f"organization issue field {field_name!r} lacks the options "
                    f"{sorted(missing)} that change-graph writes",
                    detail={
                        "field": field_name,
                        "missing": sorted(missing),
                        "actual": sorted(actual),
                        "expected": sorted(expected),
                    },
                )

    def _read_blockers(self, issue_number: int) -> list[str]:
        proc = exec_command(
            [
                "gh",
                "api",
                f"repos/{self.repository}/issues/{issue_number}/dependencies/blocked_by",
                "--method",
                "GET",
                "-F",
                f"per_page={BLOCKERS_PAGE_LIMIT}",
            ],
            runner=self._runner,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise ChangeStoreError(
                "invalid_state",
                f"reading blockers for {self.repository}#{issue_number} failed: {detail}",
            )
        try:
            items = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise ChangeStoreError(
                "invalid_state",
                f"blockers response was not valid JSON: {exc}",
            ) from exc
        if not isinstance(items, list):
            raise ChangeStoreError(
                "invalid_state",
                "blockers response was not a JSON list",
            )
        if len(items) >= BLOCKERS_PAGE_LIMIT:
            raise ChangeStoreError(
                "partial_read",
                f"blockers listing for {self.repository}#{issue_number} reached limit of {BLOCKERS_PAGE_LIMIT}",
                detail={"limit": BLOCKERS_PAGE_LIMIT},
            )
        refs: list[str] = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            num = item.get("number")
            repo_url = str(item.get("repository_url") or "")
            if repo_url and "/repos/" in repo_url:
                repo_slug = repo_url.split("/repos/", 1)[1].strip("/")
            else:
                repo_slug = self.repository
            if isinstance(num, int):
                refs.append(f"{repo_slug}#{num}")
        return refs

    def _read_all_comments(
        self,
        issue_number: int,
        *,
        scratch_dir: Path,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        after: str | None = None
        pages = 0
        while pages < self._page_bound:
            pages += 1
            variables: dict[str, Any] = {
                "o": self.owner,
                "r": self.repo_name,
                "n": issue_number,
                "after": after,
            }
            data = self._graphql(_QUERY_COMMENTS, variables, scratch_dir=scratch_dir)
            issue = (data.get("repository") or {}).get("issue") or {}
            conn = issue.get("comments") or {}
            nodes = conn.get("nodes") or []
            for node in nodes:
                if isinstance(node, dict):
                    collected.append(node)
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                return collected
            after = page_info.get("endCursor")
            if not after:
                break
        raise ChangeStoreError(
            "partial_read",
            f"comments listing for {self.repository}#{issue_number} exceeded page bound {self._page_bound}",
            detail={"page_bound": self._page_bound},
        )

    def _read_edit_history(
        self,
        issue_number: int,
        *,
        scratch_dir: Path,
    ) -> list[dict[str, Any]]:
        data = self._graphql(
            _QUERY_EDITS,
            {"o": self.owner, "r": self.repo_name, "n": issue_number},
            scratch_dir=scratch_dir,
        )
        issue = (data.get("repository") or {}).get("issue") or {}
        edits_conn = issue.get("userContentEdits") or {}
        total_count = int(edits_conn.get("totalCount") or 0)
        if total_count > EDITS_PAGE_LIMIT:
            raise ChangeStoreError(
                "partial_read",
                f"edit history for {self.repository}#{issue_number} exceeded limit of {EDITS_PAGE_LIMIT}",
                detail={"limit": EDITS_PAGE_LIMIT, "total_count": total_count},
            )
        entries: list[dict[str, Any]] = []
        for node in edits_conn.get("nodes") or []:
            if not isinstance(node, Mapping):
                continue
            edited_at = node.get("editedAt")
            editor = (node.get("editor") or {}).get("login")
            if isinstance(edited_at, str) and isinstance(editor, str):
                entries.append(
                    {
                        "edited_at": edited_at,
                        "editor": editor,
                        "diff": node.get("diff")
                        if isinstance(node.get("diff"), str)
                        else None,
                    }
                )
        return entries

    def _map_issue_to_record(
        self,
        issue: Mapping[str, Any],
        *,
        blockers: Sequence[str],
        transitions: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        issue_number = int(issue["number"])
        ref = f"{self.repository}#{issue_number}"
        revision = str(issue.get("lastEditedAt") or issue.get("createdAt") or "")
        if not revision:
            raise ChangeStoreError(
                "invalid_state",
                f"issue {ref} has neither lastEditedAt nor createdAt",
            )

        field_nodes = _field_value_nodes(issue, ref)
        fields: dict[str, Any] = {}
        for f_node in field_nodes:
            if not isinstance(f_node, Mapping):
                continue
            field_meta = f_node.get("field")
            if not isinstance(field_meta, Mapping) or not field_meta.get("name"):
                continue
            f_name = str(field_meta["name"])
            if "name" in f_node:
                fields[f_name] = f_node["name"]
            elif "value" in f_node:
                fields[f_name] = f_node["value"]

        assignee_nodes = ((issue.get("assignees") or {}).get("nodes")) or []
        if len(assignee_nodes) > 1:
            raise ChangeStoreError(
                "invalid_state",
                f"issue {ref} has multiple assignees; at most one holder is allowed",
            )
        holder: dict[str, Any] | None = None
        if len(assignee_nodes) == 1:
            account = str(assignee_nodes[0]["login"])
            latest_claim: Mapping[str, Any] | None = None
            for entry in transitions:
                if entry.get("transition") == "claim":
                    latest_claim = entry
            holder = {
                "account": account,
                "position": latest_claim.get("position") if latest_claim else None,
                "session": latest_claim.get("session") if latest_claim else None,
                "worktree": latest_claim.get("worktree") if latest_claim else None,
            }

        raw_parent = fields.get(PARENT_FIELD_NAME)
        parent_ref: str | None = None
        if raw_parent is not None and raw_parent != "":
            parent_num = int(raw_parent)
            if parent_num < 1:
                raise ChangeStoreError(
                    "invalid_state",
                    f"issue {ref} has invalid Parent number: {raw_parent!r}",
                )
            parent_ref = f"{self.repository}#{parent_num}"

        raw_preds = fields.get("Predecessors")
        predecessors: list[str] = []
        if isinstance(raw_preds, str) and raw_preds.strip():
            predecessors = [
                part.strip() for part in raw_preds.split(",") if part.strip()
            ]

        raw_base = fields.get("Base")
        base_val = (
            raw_base.strip() if isinstance(raw_base, str) and raw_base.strip() else None
        )

        raw_design = fields.get("Design")
        design_val = (
            raw_design.strip()
            if isinstance(raw_design, str) and raw_design.strip()
            else None
        )

        return {
            "ref": ref,
            "revision": revision,
            "title": str(issue.get("title") or ""),
            "product": str(fields.get("Product") or ""),
            "maturity": str(fields.get("Maturity") or ""),
            "lifecycle": str(fields.get("Lifecycle") or ""),
            "holder": holder,
            "parent": parent_ref,
            "predecessors": predecessors,
            "blockers": list(blockers),
            "base": base_val,
            "priority": fields.get("Priority"),
            "primary_value": fields.get("Value"),
            "investment": fields.get("Investment"),
            "design": design_val,
            "body": str(issue.get("body") or ""),
        }

    @staticmethod
    def _extract_issue_fields(issue: Mapping[str, Any], ref: str) -> dict[str, Any]:
        field_nodes = _field_value_nodes(issue, ref)
        fields: dict[str, Any] = {}
        for f_node in field_nodes:
            if not isinstance(f_node, Mapping):
                continue
            field_meta = f_node.get("field")
            if not isinstance(field_meta, Mapping) or not field_meta.get("name"):
                continue
            f_name = str(field_meta["name"])
            if "name" in f_node:
                fields[f_name] = f_node["name"]
            elif "value" in f_node:
                fields[f_name] = f_node["value"]
        return fields

    def _build_field_mutation_inputs(
        self,
        metadata: Mapping[str, Any],
        org_fields: Mapping[str, Mapping[str, Any]],
        *,
        existing_fields: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        fields_to_check: list[str] = []
        for key, gh_name in KEY_TO_SINGLE_SELECT_FIELD.items():
            if (
                key in metadata
                and metadata[key] is not None
                and gh_name in EXPECTED_FIELD_OPTIONS
            ):
                fields_to_check.append(gh_name)
        self._check_field_options(org_fields, fields_to_check)

        inputs: list[dict[str, Any]] = []
        for key, gh_name in KEY_TO_SINGLE_SELECT_FIELD.items():
            if key not in metadata or metadata[key] is None:
                continue
            target_val = str(metadata[key])
            field_def = org_fields.get(gh_name)
            if field_def is None:
                raise ChangeStoreError(
                    "store_option_mismatch",
                    f"organization issue field {gh_name!r} is missing",
                )
            opt_id: str | None = None
            for opt in field_def.get("options") or []:
                if isinstance(opt, Mapping) and str(opt.get("name")) == target_val:
                    opt_id = str(opt["id"])
                    break
            if opt_id is None:
                raise ChangeStoreError(
                    "store_option_mismatch",
                    f"value {target_val!r} is not an option of {gh_name!r}",
                    detail={"field": gh_name, "value": target_val},
                )
            inputs.append(
                {"fieldId": str(field_def["id"]), "singleSelectOptionId": opt_id}
            )

        if "parent" in metadata:
            if metadata["parent"] is not None:
                parent_ref = str(metadata["parent"])
                _, _, parent_num = _parse_change_ref(parent_ref, self.repository)
                parent_def = org_fields.get(PARENT_FIELD_NAME)
                if parent_def is None:
                    raise ChangeStoreError(
                        "store_option_mismatch",
                        f"organization issue field {PARENT_FIELD_NAME!r} is missing",
                    )
                inputs.append(
                    {"fieldId": str(parent_def["id"]), "numberValue": float(parent_num)}
                )
            elif existing_fields is not None:
                cur_parent = existing_fields.get(PARENT_FIELD_NAME)
                if cur_parent is not None and cur_parent != "":
                    parent_def = org_fields.get(PARENT_FIELD_NAME)
                    if parent_def is None:
                        raise ChangeStoreError(
                            "store_option_mismatch",
                            f"organization issue field {PARENT_FIELD_NAME!r} is missing",
                        )
                    inputs.append({"fieldId": str(parent_def["id"]), "delete": True})

        for key, gh_name in KEY_TO_TEXT_FIELD.items():
            if key not in metadata:
                continue
            val = metadata[key]
            if (
                key == "design"
                and val is not None
                and (not isinstance(val, str) or not is_valid_uri(val))
            ):
                raise ChangeStoreError(
                    "invalid_state",
                    f"design must be a valid URI or null, got {val!r}",
                )
            if key == "predecessors":
                if not isinstance(val, list):
                    raise ChangeStoreError(
                        "invalid_state",
                        "predecessors must be a list of change references",
                    )
                text_val = ", ".join(str(item) for item in val)
            else:
                text_val = "" if val is None else str(val)
            if text_val:
                field_def = org_fields.get(gh_name)
                if field_def is None:
                    raise ChangeStoreError(
                        "store_option_mismatch",
                        f"organization issue field {gh_name!r} is missing",
                    )
                inputs.append({"fieldId": str(field_def["id"]), "textValue": text_val})
            elif existing_fields is not None:
                cur_val = existing_fields.get(gh_name)
                if isinstance(cur_val, str) and cur_val.strip():
                    field_def = org_fields.get(gh_name)
                    if field_def is None:
                        raise ChangeStoreError(
                            "store_option_mismatch",
                            f"organization issue field {gh_name!r} is missing",
                        )
                    inputs.append({"fieldId": str(field_def["id"]), "delete": True})

        return inputs

    def _sync_blockers(
        self,
        issue_number: int,
        desired_blockers: Sequence[str],
        *,
        scratch_dir: Path,
    ) -> None:
        current = set(self._read_blockers(issue_number))
        desired = set(desired_blockers)
        for to_add in sorted(desired - current):
            b_owner, b_repo, b_num = _parse_change_ref(to_add, self.repository)
            id_proc = exec_command(
                [
                    "gh",
                    "api",
                    f"repos/{b_owner}/{b_repo}/issues/{b_num}",
                    "--jq",
                    ".id",
                ],
                runner=self._runner,
            )
            if id_proc.returncode != 0:
                raise ChangeStoreError(
                    "invalid_state",
                    f"cannot resolve numeric issue id for blocker {to_add}",
                )
            numeric_id = int(id_proc.stdout.strip())
            payload_file = write_payload_file(
                scratch_dir,
                self._next_payload_name("blocker-add", ".json"),
                {"issue_id": numeric_id},
            )
            add_proc = exec_command(
                [
                    "gh",
                    "api",
                    f"repos/{self.repository}/issues/{issue_number}/dependencies/blocked_by",
                    "--method",
                    "POST",
                    "--input",
                    str(payload_file),
                ],
                runner=self._runner,
            )
            if add_proc.returncode != 0:
                raise ChangeStoreError(
                    "invalid_state",
                    f"failed to add blocker {to_add} to {self.repository}#{issue_number}",
                )
        for to_remove in sorted(current - desired):
            b_owner, b_repo, b_num = _parse_change_ref(to_remove, self.repository)
            id_proc = exec_command(
                [
                    "gh",
                    "api",
                    f"repos/{b_owner}/{b_repo}/issues/{b_num}",
                    "--jq",
                    ".id",
                ],
                runner=self._runner,
            )
            if id_proc.returncode != 0:
                raise ChangeStoreError(
                    "invalid_state",
                    f"cannot resolve numeric issue id for blocker {to_remove}",
                )
            numeric_id = int(id_proc.stdout.strip())
            del_proc = exec_command(
                [
                    "gh",
                    "api",
                    f"repos/{self.repository}/issues/{issue_number}/dependencies/blocked_by/{numeric_id}",
                    "--method",
                    "DELETE",
                ],
                runner=self._runner,
            )
            if del_proc.returncode != 0:
                raise ChangeStoreError(
                    "invalid_state",
                    f"failed to remove blocker {to_remove} from {self.repository}#{issue_number}",
                )

    def read_record(
        self,
        ref: str,
        *,
        include_history: bool = True,
        include_transitions: bool = True,
    ) -> dict[str, Any]:
        owner, repo_name, issue_number = _parse_change_ref(ref, self.repository)

        def _do(scratch_dir: Path) -> dict[str, Any]:
            data = self._graphql(
                _QUERY_ISSUE,
                {"o": owner, "r": repo_name, "n": issue_number},
                scratch_dir=scratch_dir,
            )
            issue = (data.get("repository") or {}).get("issue")
            if not isinstance(issue, Mapping):
                raise ChangeStoreError(
                    "invalid_state",
                    f"change record not found: {ref}",
                    detail={"ref": ref},
                )
            blockers = self._read_blockers(issue_number)
            comment_nodes = self._read_all_comments(
                issue_number, scratch_dir=scratch_dir
            )
            transitions = _extract_transition_comments(comment_nodes)
            edit_history = (
                self._read_edit_history(issue_number, scratch_dir=scratch_dir)
                if include_history
                else []
            )
            record = self._map_issue_to_record(
                issue,
                blockers=blockers,
                transitions=transitions,
            )
            return {
                "record": record,
                "edit_history": edit_history,
                "transitions": transitions if include_transitions else [],
            }

        return self._run_with_scratch(_do)

    def _exec_checked(
        self,
        args: Sequence[str],
        action: str,
    ) -> Any:
        proc = exec_command(args, runner=self._runner)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise ChangeStoreError(
                "invalid_state",
                f"{action} failed: {detail}",
            )
        return proc

    def list_records(
        self,
        *,
        product: str | None = None,
        lifecycle: Sequence[str] | None = None,
        page_bound: int | None = None,
    ) -> dict[str, Any]:
        limit = page_bound if page_bound is not None else self._page_bound
        if limit < 1:
            raise ValueError("page_bound must be at least 1")
        allowed_lifecycles = set(lifecycle) if lifecycle else None
        issue_filter = _build_list_records_filter(product, lifecycle)

        def _do(scratch_dir: Path) -> dict[str, Any]:
            records: list[dict[str, Any]] = []
            after: str | None = None
            pages = 0
            has_next = False
            any_partial = False
            while pages < limit:
                pages += 1
                data = self._graphql(
                    _QUERY_LIST_ISSUES,
                    {
                        "o": self.owner,
                        "r": self.repo_name,
                        "after": after,
                        "f": issue_filter,
                    },
                    scratch_dir=scratch_dir,
                )
                conn = (data.get("repository") or {}).get("issues") or {}
                for issue in conn.get("nodes") or []:
                    if not isinstance(issue, Mapping):
                        continue
                    comments_conn = issue.get("comments") or {}
                    comment_nodes = comments_conn.get("nodes") or []
                    issue_number = issue.get("number")
                    if (comments_conn.get("pageInfo") or {}).get(
                        "hasNextPage"
                    ) and isinstance(issue_number, int):
                        try:
                            comment_nodes = self._read_all_comments(
                                issue_number, scratch_dir=scratch_dir
                            )
                        except ChangeStoreError as error:
                            if error.code != "partial_read":
                                raise
                            any_partial = True
                    transitions = _extract_transition_comments(comment_nodes)
                    blocked_conn = issue.get("blockedBy") or {}
                    blocked_page_info = blocked_conn.get("pageInfo") or {}
                    if blocked_page_info.get("hasNextPage"):
                        any_partial = True
                    blockers: list[str] = []
                    for b_node in blocked_conn.get("nodes") or []:
                        if not isinstance(b_node, Mapping):
                            continue
                        b_num = b_node.get("number")
                        b_repo = (b_node.get("repository") or {}).get("nameWithOwner")
                        repo_slug = (
                            str(b_repo)
                            if isinstance(b_repo, str) and b_repo
                            else self.repository
                        )
                        if isinstance(b_num, int):
                            blockers.append(f"{repo_slug}#{b_num}")
                    try:
                        rec = self._map_issue_to_record(
                            issue,
                            blockers=blockers,
                            transitions=transitions,
                        )
                    except ChangeStoreError as error:
                        if error.code != "partial_read":
                            raise
                        any_partial = True
                        continue
                    if product is not None and rec["product"] != product:
                        continue
                    if (
                        allowed_lifecycles is not None
                        and rec["lifecycle"] not in allowed_lifecycles
                    ):
                        continue
                    records.append(rec)
                page_info = conn.get("pageInfo") or {}
                has_next = bool(page_info.get("hasNextPage"))
                if not has_next:
                    return {"records": records, "partial": any_partial}
                after = page_info.get("endCursor")
                if not after:
                    return {"records": records, "partial": True}
            return {"records": records, "partial": any_partial or has_next}

        return self._run_with_scratch(_do)

    def list_children(
        self,
        ref: str,
        *,
        page_bound: int | None = None,
    ) -> dict[str, Any]:
        _, _, parent_number = _parse_change_ref(ref, self.repository)
        limit = page_bound if page_bound is not None else self._page_bound
        if limit < 1:
            raise ValueError("page_bound must be at least 1")

        def _do(scratch_dir: Path) -> dict[str, Any]:
            children: list[dict[str, Any]] = []
            after: str | None = None
            pages = 0
            while pages < limit:
                pages += 1
                data = self._graphql(
                    _QUERY_CHILDREN,
                    {
                        "o": self.owner,
                        "r": self.repo_name,
                        "p": parent_number,
                        "after": after,
                    },
                    scratch_dir=scratch_dir,
                )
                conn = (data.get("repository") or {}).get("issues") or {}
                for issue in conn.get("nodes") or []:
                    if not isinstance(issue, Mapping):
                        continue
                    number = issue.get("number")
                    if not isinstance(number, int):
                        continue
                    child_ref = f"{self.repository}#{number}"
                    fields = self._extract_issue_fields(issue, child_ref)
                    children.append(
                        {
                            "ref": child_ref,
                            "maturity": str(fields.get("Maturity") or ""),
                            "lifecycle": str(fields.get("Lifecycle") or ""),
                        }
                    )
                page_info = conn.get("pageInfo") or {}
                if not page_info.get("hasNextPage"):
                    return {"children": children, "partial": False}
                after = page_info.get("endCursor")
                if not after:
                    return {"children": children, "partial": True}
            return {"children": children, "partial": True}

        return self._run_with_scratch(_do)

    def record_change(
        self,
        metadata: Mapping[str, Any],
        body: str,
    ) -> dict[str, Any]:
        if len(body.encode("utf-8")) > self._body_size_limit:
            raise ChangeStoreError(
                "invalid_state",
                f"body exceeds store size limit of {self._body_size_limit} bytes",
                detail={"size_limit": self._body_size_limit},
            )
        if "parent" in metadata and metadata["parent"] is not None:
            _parse_change_ref(str(metadata["parent"]), self.repository)

        def _do(scratch_dir: Path) -> dict[str, Any]:
            org_fields = self._read_org_fields(scratch_dir=scratch_dir)
            field_inputs = self._build_field_mutation_inputs(metadata, org_fields)

            payload_file = write_payload_file(
                scratch_dir,
                self._next_payload_name("record-issue", ".json"),
                {"title": str(metadata["title"]), "body": body},
            )
            create_proc = self._exec_checked(
                [
                    "gh",
                    "api",
                    f"repos/{self.repository}/issues",
                    "--method",
                    "POST",
                    "--input",
                    str(payload_file),
                ],
                f"creating issue in {self.repository}",
            )
            try:
                created_json = json.loads(create_proc.stdout)
            except json.JSONDecodeError as exc:
                raise ChangeStoreError(
                    "invalid_state",
                    f"issue create response was not valid JSON: {exc}",
                ) from exc
            if not isinstance(created_json, Mapping) or not isinstance(
                created_json.get("number"), int
            ):
                raise ChangeStoreError(
                    "invalid_state",
                    "issue create response missing integer number",
                )
            issue_number = int(created_json["number"])
            ref = f"{self.repository}#{issue_number}"

            issue_data = self._graphql(
                _QUERY_ISSUE,
                {"o": self.owner, "r": self.repo_name, "n": issue_number},
                scratch_dir=scratch_dir,
            )
            issue_node = (issue_data.get("repository") or {}).get("issue") or {}
            issue_id = str(issue_node["id"])
            if field_inputs:
                self._graphql(
                    _MUTATION_SET_FIELDS,
                    {"i": issue_id, "fields": field_inputs},
                    scratch_dir=scratch_dir,
                )
            if metadata.get("blockers"):
                self._sync_blockers(
                    issue_number,
                    list(metadata["blockers"]),
                    scratch_dir=scratch_dir,
                )
            read_back = self.read_record(
                ref,
                include_history=False,
                include_transitions=False,
            )
            return {"record": read_back["record"]}

        return self._run_with_scratch(_do)

    def publish_revision(
        self,
        ref: str,
        expected_revision: str,
        *,
        metadata_patch: Mapping[str, Any] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        _, _, issue_number = _parse_change_ref(ref, self.repository)
        patch = dict(metadata_patch) if metadata_patch is not None else {}
        if body is not None and len(body.encode("utf-8")) > self._body_size_limit:
            raise ChangeStoreError(
                "invalid_state",
                f"body exceeds store size limit of {self._body_size_limit} bytes",
                detail={"size_limit": self._body_size_limit},
            )
        if "parent" in patch and patch["parent"] is not None:
            _parse_change_ref(str(patch["parent"]), self.repository)

        def _do(scratch_dir: Path) -> dict[str, Any]:
            current_data = self._graphql(
                _QUERY_ISSUE,
                {"o": self.owner, "r": self.repo_name, "n": issue_number},
                scratch_dir=scratch_dir,
            )
            issue_node = (current_data.get("repository") or {}).get("issue")
            if not isinstance(issue_node, Mapping):
                raise ChangeStoreError(
                    "invalid_state",
                    f"change record not found: {ref}",
                    detail={"ref": ref},
                )
            current_revision = str(
                issue_node.get("lastEditedAt") or issue_node.get("createdAt") or ""
            )
            if current_revision != expected_revision:
                raise ChangeStoreError(
                    "stale_revision",
                    f"stored revision {current_revision!r} differs from expected {expected_revision!r}",
                    detail={
                        "ref": ref,
                        "expected_revision": expected_revision,
                        "stored_revision": current_revision,
                    },
                )

            org_fields = self._read_org_fields(scratch_dir=scratch_dir)
            existing_fields = self._extract_issue_fields(issue_node, ref)
            field_inputs = self._build_field_mutation_inputs(
                patch, org_fields, existing_fields=existing_fields
            )

            rest_patch: dict[str, Any] = {}
            if "title" in patch and patch["title"] is not None:
                rest_patch["title"] = str(patch["title"])
            if body is not None:
                rest_patch["body"] = body
            if rest_patch:
                patch_file = write_payload_file(
                    scratch_dir,
                    self._next_payload_name("publish-issue", ".json"),
                    rest_patch,
                )
                self._exec_checked(
                    [
                        "gh",
                        "api",
                        f"repos/{self.repository}/issues/{issue_number}",
                        "--method",
                        "PATCH",
                        "--input",
                        str(patch_file),
                    ],
                    f"patching issue {ref}",
                )
            if field_inputs:
                self._graphql(
                    _MUTATION_SET_FIELDS,
                    {"i": str(issue_node["id"]), "fields": field_inputs},
                    scratch_dir=scratch_dir,
                )
            if "blockers" in patch and isinstance(patch["blockers"], list):
                self._sync_blockers(
                    issue_number,
                    list(patch["blockers"]),
                    scratch_dir=scratch_dir,
                )
            read_back = self.read_record(
                ref,
                include_history=False,
                include_transitions=False,
            )
            return {"record": read_back["record"]}

        return self._run_with_scratch(_do)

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
        _, _, issue_number = _parse_change_ref(ref, self.repository)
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

        def _do(scratch_dir: Path) -> dict[str, Any]:
            issue_data = self._graphql(
                _QUERY_ISSUE,
                {"o": self.owner, "r": self.repo_name, "n": issue_number},
                scratch_dir=scratch_dir,
            )
            issue_node = (issue_data.get("repository") or {}).get("issue")
            if not isinstance(issue_node, Mapping):
                raise ChangeStoreError(
                    "invalid_state",
                    f"change record not found: {ref}",
                    detail={"ref": ref},
                )
            issue_id = str(issue_node["id"])
            org_fields = self._read_org_fields(scratch_dir=scratch_dir)

            comment_payload: dict[str, Any] = {
                "transition": transition,
                "maturity": maturity,
                "harness": harness,
                "session": session,
                "machine": machine,
                "worktree": worktree,
                "position": position,
                "reason": reason,
                "handoff": dict(handoff) if handoff is not None else None,
                "changeset": changeset,
                "audit_run": audit_run,
                "reviewed": reviewed,
                "audited": audited,
            }
            comment_file = write_payload_file(
                scratch_dir,
                self._next_payload_name("transition", ".md"),
                _render_yaml_comment_block(comment_payload),
            )

            current_lifecycle: str | None = None
            for fv in _field_value_nodes(issue_node, ref):
                if (
                    isinstance(fv, Mapping)
                    and isinstance(fv.get("field"), Mapping)
                    and fv["field"].get("name") == "Lifecycle"
                    and isinstance(fv.get("name"), str)
                ):
                    current_lifecycle = fv["name"]

            field_patch: dict[str, Any] = {}
            if transition in ("advance", "lower"):
                field_patch["maturity"] = maturity
                if lifecycle is not None:
                    field_patch["lifecycle"] = lifecycle
            elif transition == "claim":
                if lifecycle is not None:
                    field_patch["lifecycle"] = lifecycle
            elif transition == "submit":
                field_patch["lifecycle"] = (
                    lifecycle if lifecycle is not None else "Submitted"
                )
            elif transition == "release":
                if lifecycle is not None:
                    field_patch["lifecycle"] = lifecycle
                elif current_lifecycle in ("Submitted", "Refining", "Applying"):
                    field_patch["lifecycle"] = "Available"
            elif transition == "applied":
                field_patch["lifecycle"] = (
                    lifecycle if lifecycle is not None else "Applied"
                )
            elif transition == "abandoned":
                field_patch["lifecycle"] = (
                    lifecycle if lifecycle is not None else "Abandoned"
                )
            field_inputs = self._build_field_mutation_inputs(field_patch, org_fields)

            if transition == "claim":
                self._exec_checked(
                    [
                        "gh",
                        "issue",
                        "edit",
                        str(issue_number),
                        "--repo",
                        self.repository,
                        "--add-assignee",
                        "@me",
                    ],
                    f"adding assignee on {ref}",
                )
                if field_inputs:
                    self._graphql(
                        _MUTATION_SET_FIELDS,
                        {"i": issue_id, "fields": field_inputs},
                        scratch_dir=scratch_dir,
                    )
                comment_proc = self._exec_checked(
                    [
                        "gh",
                        "issue",
                        "comment",
                        str(issue_number),
                        "--repo",
                        self.repository,
                        "--body-file",
                        str(comment_file),
                    ],
                    f"posting transition comment on {ref}",
                )
            else:
                if field_inputs and transition in ("submit", "advance", "lower"):
                    self._graphql(
                        _MUTATION_SET_FIELDS,
                        {"i": issue_id, "fields": field_inputs},
                        scratch_dir=scratch_dir,
                    )
                comment_proc = self._exec_checked(
                    [
                        "gh",
                        "issue",
                        "comment",
                        str(issue_number),
                        "--repo",
                        self.repository,
                        "--body-file",
                        str(comment_file),
                    ],
                    f"posting transition comment on {ref}",
                )
                if transition in ("release", "applied", "abandoned"):
                    self._exec_checked(
                        [
                            "gh",
                            "issue",
                            "edit",
                            str(issue_number),
                            "--repo",
                            self.repository,
                            "--remove-assignee",
                            "@me",
                        ],
                        f"removing assignee on {ref}",
                    )
                if field_inputs and transition in ("release", "applied", "abandoned"):
                    self._graphql(
                        _MUTATION_SET_FIELDS,
                        {"i": issue_id, "fields": field_inputs},
                        scratch_dir=scratch_dir,
                    )
                if transition == "applied":
                    self._exec_checked(
                        [
                            "gh",
                            "issue",
                            "close",
                            str(issue_number),
                            "--repo",
                            self.repository,
                            "--reason",
                            "completed",
                        ],
                        f"closing {ref} completed",
                    )
                elif transition == "abandoned":
                    self._exec_checked(
                        [
                            "gh",
                            "issue",
                            "close",
                            str(issue_number),
                            "--repo",
                            self.repository,
                            "--reason",
                            "not planned",
                        ],
                        f"closing {ref} not planned",
                    )

            comment_ref = comment_proc.stdout.strip().splitlines()[-1].strip()
            read_back = self.read_record(
                ref,
                include_history=False,
                include_transitions=False,
            )
            return {"record": read_back["record"], "comment_ref": comment_ref}

        return self._run_with_scratch(_do)

    def write_handoff(
        self,
        ref: str,
        handoff: Mapping[str, Any],
    ) -> dict[str, Any]:
        _, _, issue_number = _parse_change_ref(ref, self.repository)

        def _do(scratch_dir: Path) -> dict[str, Any]:
            handoff_file = write_payload_file(
                scratch_dir,
                self._next_payload_name("handoff", ".md"),
                _render_yaml_comment_block({"handoff": dict(handoff)}),
            )
            proc = exec_command(
                [
                    "gh",
                    "issue",
                    "comment",
                    str(issue_number),
                    "--repo",
                    self.repository,
                    "--body-file",
                    str(handoff_file),
                ],
                runner=self._runner,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()
                raise ChangeStoreError(
                    "invalid_state",
                    f"posting handoff comment on {ref} failed: {detail}",
                )
            handoff_ref = proc.stdout.strip().splitlines()[-1].strip()
            read_back = self.read_record(
                ref,
                include_history=False,
                include_transitions=False,
            )
            return {"record": read_back["record"], "handoff_ref": handoff_ref}

        return self._run_with_scratch(_do)
