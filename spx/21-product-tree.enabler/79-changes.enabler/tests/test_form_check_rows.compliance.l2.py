"""Compliance test for the form check's row forms and its merged-Leaf Base.

Covers ``form-check-merged-base``, ``form-check-bound-file``,
``form-check-first-id``, ``form-check-linked-heading`` and
``form-check-scenario-steps`` in ``../changes.md``. Once the default branch
holds a commit whose ``Refs:`` trailer names the Leaf's issue, the check reads
every Declarations subsection, each ``-`` and context line of an edit
included, at the Base of the stored Sliced record and refuses no publish on a
new base. Before such a merge, a bound replacement fails ``operator-bound-base``
only when the new base changes the file it writes, and a bound deletion of a
Node only when the new base changes its branch's Nodes or a spec in them. A
``yaml`` ``id`` passes for a Node whose Base spec holds none and fails for one
whose Base spec holds an ``id``. A commit whose trailer names no issue or
another issue, a commit that names the issue only in prose, and a stored Base
that resolves to no commit leave the ``operator-bound-base`` failure standing.
A Mapping heading whose subject is a slug link names that slug, so the
infrastructure line keyed by the slug satisfies the check. The indented
Given, When, Then and And lines after a ``+`` Scenario row belong to that row, so
the check asks no slug of them. Each case builds a synthetic repository with one
implementation-malleable Node, commits it as the Base, and checks one Draft. The
test is ``l2`` because it spawns ``git`` against synthetic repositories under
``tmp_path``.
"""

from __future__ import annotations

import pathlib

import pytest

from outcomeeng_testing.harnesses.form_check import (
    Intent,
    StoreStampRunner,
    commit_base,
    findings,
    git,
    write_draft,
    write_record,
)

NODE = "spx/21-thing.capability"
BASE_FILES = {
    "spx/example.spec.md": (
        "---\nid: 01a1e000-0000-7000-8000-000000000001\nkind: product\n---\n\n"
        "# Example\n"
    ),
    f"{NODE}/thing.spec.md": (
        "---\nid: 01a1e000-0000-7000-8000-000000000003\n---\n\n# Thing\n\n"
        "PROVIDES things\nSO THAT readers\nCAN read them\n\n## Assertions\n"
    ),
    f"{NODE}/tests/test_thing.mapping.l1.py": (
        "def test_thing() -> None:\n    assert True\n"
    ),
}
INTENT = Intent(
    title="The thing reads things",
    output="The thing reads things.",
    why="Readers need things.",
    verification="A test reads a thing.",
)


def draft_on_base(tmp_path: pathlib.Path, payload: list[str]) -> pathlib.Path:
    """Commit the one-Node Base under ``tmp_path`` and write a Draft holding ``payload``."""
    base = commit_base(tmp_path / "repo", BASE_FILES)
    return write_draft(tmp_path, base, INTENT, NODE, payload)


LINKED_MAPPING = [
    "```diff",
    "  ## Assertions",
    "+ ### Test.Mapping: [thing-kinds](tests/test_thing.mapping.l1.py)",
    "+ Each kind of thing maps to its reader.",
    "+ | Case | Kind | Reader |",
    "+ | ---- | ---- | ------ |",
    "+ | small | small | quick reader |",
    "```",
    "",
    "Infrastructure: thing-kinds none",
]

MULTI_LINE_SCENARIO = [
    "```diff",
    "  ## Assertions",
    "+ ### Test.Scenario: reading",
    "+ - read-one:",
    "+   - Given one thing",
    "+   - When a reader reads it",
    "+   - Then the reader holds exactly one thing",
    "+   - And the thing stays unchanged",
    "```",
    "",
    "Infrastructure: read-one none",
]

UNSLUGGED_ROW = [
    "```diff",
    "  ## Assertions",
    "+ ### Test.Scenario: reading",
    "+ - a reader reads a thing",
    "```",
    "",
    "Infrastructure: read-one none",
]


def test_linked_mapping_heading_takes_its_slugs_infrastructure_line(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    draft = draft_on_base(tmp_path, LINKED_MAPPING)
    rules = [finding["rule"] for finding in findings(repo, draft, capsys)]
    assert "infrastructure-line" not in rules


def test_linked_mapping_heading_without_its_line_still_fails(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    draft = draft_on_base(tmp_path, LINKED_MAPPING[:-2])
    details = [
        finding["detail"]
        for finding in findings(repo, draft, capsys)
        if finding["rule"] == "infrastructure-line"
    ]
    assert any("thing-kinds" in detail for detail in details)


def test_scenario_step_lines_belong_to_their_row(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    draft = draft_on_base(tmp_path, MULTI_LINE_SCENARIO)
    rules = [finding["rule"] for finding in findings(repo, draft, capsys)]
    assert "body-lines-only" not in rules


def test_unslugged_row_still_fails(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    draft = draft_on_base(tmp_path, UNSLUGGED_ROW)
    rules = [finding["rule"] for finding in findings(repo, draft, capsys)]
    assert "body-lines-only" in rules


ISSUE = "outcomeeng/changes#7"
STAMP = "2026-01-01T00:00:00Z"
RECORD = f"{NODE}/21-reading.adr.md"
MOVED = f"{NODE}/22-reading.adr.md"
RECORD_TEXT = "# Reading\n\nThe thing reads one thing.\n"
REPLACED_TEXT = "# Reading\n\nThe thing reads every thing.\n"


def delete_record(repo: pathlib.Path) -> None:
    git(repo, "rm", "-q", RECORD)


def move_record(repo: pathlib.Path) -> None:
    git(repo, "mv", RECORD, MOVED)


def replace_record(repo: pathlib.Path) -> None:
    (repo / RECORD).write_text(REPLACED_TEXT, encoding="utf-8")
    git(repo, "add", RECORD)


OPERATIONS = {
    "delete": (["```diff", "deleted file", "```"], delete_record),
    "move": (
        ["```diff", f"rename from {RECORD}", f"rename to {MOVED}", "```"],
        move_record,
    ),
    "replace": (["```markdown", *REPLACED_TEXT.splitlines(), "```"], replace_record),
}


def merged_record_fix(
    tmp_path: pathlib.Path,
    operation: str,
    message: str,
    stored_base: str | None = None,
) -> tuple[pathlib.Path, list[str]]:
    """Merge ``operation`` with ``message`` and write the fix Draft and its stored record.

    The Base holds a Decision Record. The stored Sliced record deletes, moves or
    replaces it on that Base. A commit on the default branch carries ``message``
    and applies the operation, and the fix Draft states the same operation on
    the new head. ``stored_base`` replaces the stored record's Base when given.
    Returns the fix Draft and the publish arguments.
    """
    payload, apply = OPERATIONS[operation]
    repo = tmp_path / "repo"
    sliced = commit_base(repo, {**BASE_FILES, RECORD: RECORD_TEXT})
    apply(repo)
    git(repo, "commit", "-q", "-m", message)
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    published = write_draft(
        tmp_path,
        stored_base or sliced,
        INTENT,
        RECORD,
        payload,
        maturity="Sliced",
        name="stored.md",
    )
    draft = write_draft(tmp_path, head, INTENT, RECORD, payload, maturity="Sliced")
    extra = ["--issue", ISSUE, "--read-edited-at", STAMP, "--published", str(published)]
    return draft, extra


def record_findings(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    draft: pathlib.Path,
    extra: list[str],
) -> list[dict[str, str]]:
    """Run the publish check and return the findings located at the record."""
    reported = findings(
        tmp_path / "repo", draft, capsys, extra, StoreStampRunner(STAMP)
    )
    return [f for f in reported if f["location"] == RECORD]


@pytest.mark.parametrize(
    ("operation", "message"),
    [
        ("delete", f"spec: change reading\n\nRefs: {ISSUE}"),
        ("move", f"spec: change reading\n\nRefs: {ISSUE}"),
        ("replace", f"spec: change reading\n\nRefs: {ISSUE}"),
        (
            "delete",
            "spec: change reading\n\nRefs: https://github.com/outcomeeng/changes/issues/7",
        ),
    ],
)
def test_merged_leaf_reads_its_operation_at_the_sliced_base(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    message: str,
) -> None:
    draft, extra = merged_record_fix(tmp_path, operation, message)
    assert record_findings(tmp_path, capsys, draft, extra) == []


@pytest.mark.parametrize(
    ("operation", "message"),
    [
        ("delete", "spec: change reading"),
        ("move", "spec: change reading"),
        ("replace", "spec: change reading"),
        ("delete", "spec: change reading\n\nRefs: outcomeeng/changes#70"),
        (
            "delete",
            f"docs: file the audits of {ISSUE}\n\nTwo audits of {ISSUE} differ.",
        ),
    ],
)
def test_unmerged_leaf_keeps_the_operator_bound_base_failure(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    message: str,
) -> None:
    draft, extra = merged_record_fix(tmp_path, operation, message)
    rules = [f["rule"] for f in record_findings(tmp_path, capsys, draft, extra)]
    assert "operator-bound-base" in rules


def test_merged_leaf_with_an_unresolvable_stored_base_keeps_the_failure(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    draft, extra = merged_record_fix(
        tmp_path, "delete", f"spec: change reading\n\nRefs: {ISSUE}", "f" * 40
    )
    rules = [f["rule"] for f in record_findings(tmp_path, capsys, draft, extra)]
    assert "operator-bound-base" in rules


INTENT_BODY = {
    "output": "- Output: The thing reads things.",
    "why": "- Why: Readers need things.",
    "verification": "- Verification: Test: a test reads a thing.",
}


def stored_body(parts: tuple[str, ...]) -> str:
    """Return a stored body whose Statement of Intent holds ``parts``."""
    lines = ["## Statement of Intent", "", *(INTENT_BODY[part] for part in parts), ""]
    return "\n".join(lines)


@pytest.mark.parametrize(
    "body",
    [
        "https://artifacts.outcome.engineering/a/someDesignPage\n",
        stored_body(("why", "verification")),
        stored_body(("output", "verification")),
        stored_body(("output", "why")),
    ],
)
def test_stored_body_without_its_statement_of_intent_fails(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], body: str
) -> None:
    base = commit_base(tmp_path / "repo", BASE_FILES)
    record = write_record(tmp_path, base, body)
    rules = {f["rule"] for f in findings(tmp_path / "repo", record, capsys)}
    assert rules & {"record-body", "statement-of-intent"}


def test_stored_body_with_its_statement_of_intent_passes(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = commit_base(tmp_path / "repo", BASE_FILES)
    record = write_record(
        tmp_path, base, stored_body(("output", "why", "verification"))
    )
    rules = {f["rule"] for f in findings(tmp_path / "repo", record, capsys)}
    assert not rules & {"record-body", "statement-of-intent"}


FOREIGN_BASE = "b" * 40


def test_foreign_proposed_intent_only_draft_reads_no_checkout(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit_base(tmp_path / "repo", BASE_FILES)
    record = write_record(
        tmp_path, FOREIGN_BASE, stored_body(("output", "why", "verification"))
    )
    assert findings(tmp_path / "repo", record, capsys) == []


def test_foreign_draft_with_declarations_keeps_draft_base(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit_base(tmp_path / "repo", BASE_FILES)
    draft = write_draft(tmp_path, FOREIGN_BASE, INTENT, NODE, MULTI_LINE_SCENARIO)
    rules = [f["rule"] for f in findings(tmp_path / "repo", draft, capsys)]
    assert "draft-base" in rules


SPEC = f"{NODE}/thing.spec.md"
ROW_AT_SLICED = "- reads-one: ALWAYS: the thing reads one thing."
ROW_AFTER_MERGE = "- reads-one: ALWAYS: the thing reads one thing, and only one."
ROW_AFTER_CHANGE = "- reads-one: ALWAYS: the thing reads one thing at a time."
SPEC_WITH_ROW = (
    BASE_FILES[SPEC] + "\n### Test.Compliance: reading\n\n" + ROW_AT_SLICED + "\n"
)
ROW_EDIT = [
    "```diff",
    "  ## Assertions",
    "  ### Test.Compliance: reading",
    f"- {ROW_AT_SLICED}",
    f"+ {ROW_AFTER_CHANGE}",
    "```",
    "",
    "Infrastructure: reads-one none",
]


def merged_row_edit(
    tmp_path: pathlib.Path, message: str
) -> tuple[pathlib.Path, list[str]]:
    """Rewrite the row on the default branch with ``message``; return the fix Draft and its publish arguments.

    The Sliced Base holds ``ROW_AT_SLICED``. A commit on the default branch
    rewrites it to ``ROW_AFTER_MERGE``, and the fix Draft on the new head still
    holds the edit whose ``-`` line reads the row as the Sliced Base holds it.
    """
    repo = tmp_path / "repo"
    sliced = commit_base(repo, {**BASE_FILES, SPEC: SPEC_WITH_ROW})
    (repo / SPEC).write_text(
        SPEC_WITH_ROW.replace(ROW_AT_SLICED, ROW_AFTER_MERGE), encoding="utf-8"
    )
    git(repo, "add", SPEC)
    git(repo, "commit", "-q", "-m", message)
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    published = write_draft(
        tmp_path, sliced, INTENT, NODE, ROW_EDIT, maturity="Sliced", name="stored.md"
    )
    draft = write_draft(tmp_path, head, INTENT, NODE, ROW_EDIT, maturity="Sliced")
    extra = ["--issue", ISSUE, "--read-edited-at", STAMP, "--published", str(published)]
    return draft, extra


def node_rules(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    draft: pathlib.Path,
    extra: list[str],
) -> list[str]:
    """Run the publish check and return the rule of each finding located at the Node."""
    reported = findings(
        tmp_path / "repo", draft, capsys, extra, StoreStampRunner(STAMP)
    )
    return [f["rule"] for f in reported if f["location"] == NODE]


def test_merged_leaf_reads_its_edit_lines_at_the_sliced_base(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    draft, extra = merged_row_edit(tmp_path, f"spec: change reading\n\nRefs: {ISSUE}")
    assert node_rules(tmp_path, capsys, draft, extra) == []


def test_unmerged_leaf_reads_its_edit_lines_at_the_new_base(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    draft, extra = merged_row_edit(tmp_path, "spec: change reading")
    assert "diff-lines" in node_rules(tmp_path, capsys, draft, extra)


ISSUES_FILE = f"{NODE}/ISSUES.md"
STATUS_FILE = f"{NODE}/spx.status.json"
TEST_FILE = f"{NODE}/tests/test_thing.mapping.l1.py"
CHILD_SPEC = f"{NODE}/31-part.capability/part.spec.md"
CHILD_TEXT = (
    "---\nid: 01a1e000-0000-7000-8000-000000000005\n---\n\n# Part\n\n"
    "PROVIDES parts\nSO THAT readers\nCAN read them\n"
)
REPLACED_SPEC = BASE_FILES[SPEC].replace("CAN read them", "CAN read every one")
NODE_OPERATIONS = {
    "replace": ["````markdown", *REPLACED_SPEC.splitlines(), "````"],
    "delete": ["```diff", "deleted file", "```"],
}
BASE_CHANGES = {
    "test": (TEST_FILE, "def test_thing() -> None:\n    assert 1 == 1\n"),
    "status claim": (STATUS_FILE, '{"state": "specified"}\n'),
    "issues": (ISSUES_FILE, "# Issues\n\nA known gap.\n"),
    "spec": (SPEC, BASE_FILES[SPEC].replace("CAN read them", "CAN read some")),
    "child spec": (CHILD_SPEC, CHILD_TEXT.replace("CAN read them", "CAN read all")),
    "new child": (f"{NODE}/32-other.capability/other.spec.md", CHILD_TEXT),
}


def bound_node_publish(
    tmp_path: pathlib.Path, operation: str, change: str
) -> tuple[pathlib.Path, list[str]]:
    """Move the default branch by ``change``; return the Draft that rebases a bound Node operation onto it.

    The Base holds the implementation-malleable Node with a child Node. The
    stored Sliced record replaces the Node's spec or deletes the Node on that
    Base, and the new head changes one file the ``BASE_CHANGES`` entry names
    in a commit that references no Change, so no Changeset of the Leaf merged.
    """
    repo = tmp_path / "repo"
    sliced = commit_base(repo, {**BASE_FILES, CHILD_SPEC: CHILD_TEXT})
    path, text = BASE_CHANGES[change]
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text, encoding="utf-8")
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "spec: move the thing")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    payload = NODE_OPERATIONS[operation]
    published = write_draft(
        tmp_path, sliced, INTENT, NODE, payload, maturity="Sliced", name="stored.md"
    )
    draft = write_draft(tmp_path, head, INTENT, NODE, payload, maturity="Sliced")
    extra = ["--issue", ISSUE, "--read-edited-at", STAMP, "--published", str(published)]
    return draft, extra


@pytest.mark.parametrize(
    ("operation", "change"),
    [
        ("replace", "test"),
        ("replace", "status claim"),
        ("replace", "issues"),
        ("replace", "child spec"),
        ("delete", "test"),
        ("delete", "status claim"),
        ("delete", "issues"),
    ],
)
def test_bound_operation_passes_a_base_that_changes_another_file(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    change: str,
) -> None:
    draft, extra = bound_node_publish(tmp_path, operation, change)
    assert "operator-bound-base" not in node_rules(tmp_path, capsys, draft, extra)


@pytest.mark.parametrize(
    ("operation", "change"),
    [
        ("replace", "spec"),
        ("delete", "spec"),
        ("delete", "child spec"),
        ("delete", "new child"),
    ],
)
def test_bound_operation_fails_a_base_that_changes_what_it_reads(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    change: str,
) -> None:
    draft, extra = bound_node_publish(tmp_path, operation, change)
    assert "operator-bound-base" in node_rules(tmp_path, capsys, draft, extra)


BARE_NODE = "spx/22-bare.capability"
BARE_SPEC = (
    "---\nmalleability: spec\n---\n\n# Bare\n\n"
    "PROVIDES bare things\nSO THAT readers\nCAN read them\n\n## Assertions\n"
)
FIRST_ID = "01a1e000-0000-7000-8000-000000000009"


def id_payload(value: str) -> list[str]:
    """Return line edits whose yaml block sets ``id`` to ``value``."""
    return [
        "```yaml",
        f"id: {value}",
        "```",
        "",
        "```diff",
        "  ## Assertions",
        "+ ### Probe: reading",
        "+ - reads-bare: a reader reads one bare thing and sees its title.",
        "```",
    ]


def id_rules(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    heading: str,
    value: str,
) -> list[str]:
    """Check a Draft that sets ``id`` under ``heading``; return the rules at that heading."""
    repo = tmp_path / "repo"
    base = commit_base(repo, {**BASE_FILES, f"{BARE_NODE}/bare.spec.md": BARE_SPEC})
    draft = write_draft(tmp_path, base, INTENT, heading, id_payload(value))
    return [
        f["rule"] for f in findings(repo, draft, capsys) if f["location"] == heading
    ]


def test_first_id_passes_for_a_node_whose_base_spec_holds_none(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert "front-matter-block" not in id_rules(tmp_path, capsys, BARE_NODE, FIRST_ID)


def test_changed_id_fails_for_a_node_whose_base_spec_holds_one(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert "front-matter-block" in id_rules(tmp_path, capsys, NODE, FIRST_ID)
