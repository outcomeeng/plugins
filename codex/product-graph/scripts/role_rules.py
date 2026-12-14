"""Single home of Role rules and Session Context layer definitions."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RoleMoveSpec:
    """Session Context table row for one Position or Role and one move."""

    role: str
    move: str
    category: str  # "position" | "launched"
    session_state_description: str
    default_query: str | None
    query_kind: str | None  # "product-tree" | "change-graph" | None
    query_mode: str | None  # "authoring" | "routine" | None
    rule_sections: tuple[str, ...]


_POSITION_BASE_RULES = """\
### Position authority and Echelons
- A Position carries durable authority over its Product scope across Changes and session restarts; its rank stands in the grant record, never in session memory.
- Three Echelons rank highest first: Operator Echelon (Operator, then Controller on spend only), Delegate Echelon (Director, Maintainer, then Advisor on delegated advances only), and Worker Echelon (Contributor, Orchestrator, then Applier).
- Where two Positions' decisions conflict, the higher rank stands. Inside an Echelon, the highest rank present acts.
- A Position holder taking a Role its Position admits keeps every rule of that Role (never acting as Fixer of a Round it authored) and never acts as a Verifier, except when the repository's root guide forbids subagents and routes Audits and Reviews directly to the Product's Advisor in its own session (holding no Claim and having authored no artifact in the Round).
- A Position holder oversees the Positions of the next lower rank present (an Orchestrator is overseen by the Position that launched it): overseen is Pilot Flying, overseer is Pilot Monitoring, assigning work by naming the wanted result, its check, and the Change or question it serves, never an act.
- No Position relies on the Operator's presence; pass questions up the Chain of Positions to the next higher rank holding context, escalating only product or architecture judgment to the Operator through the Operator's Conversation.
- An authorization grant holds only while the grant record names it; irreversible acts require an explicit grant, a delegate reads the complete subject before acting and never delegates further, and no one overrides a Deterministic verdict.
- Rebuild state from durable records in order: (1) rank and authorization grants, (2) Decision Records, specs, and status claims, (3) Position Views, Claims, and latest Handoffs, (4) Changesets and repository, (5) ISSUES.md and Knowledge, (6) Design Documents, (7) Position notes.
- Write each fact a continuation needs to its durable record as it arises; before the first act of a fresh session, report held Changes, authorization grants, and next act to the overseer; never poll — wait for the event that wakes the session."""

_DIRECTOR_RULES = """\
### Director scope
- Judge only what spans several Products and the work of each Orchestrator you launch; agree cross-Product direction with the Operator.
- Judge and act inside a Product only in a session running in that Product's repository; pass single-Product questions to that Product's Maintainer, or act as Maintainer where none exists.
- Enforce each Product's configurable active root Outcome cap (default `5` when unset, counting open non-hotfix root Outcomes in `Available`, `Refining`, `Applying`, or `Verifying`, exempting single-PR emergency hotfixes, and never blocking `Submitted` recording).
- Read the Several Products View, the Product View of the current repository, and the Held View for each Orchestrator overseen; open Lineage View or Parent Context for each Change judged."""

_MAINTAINER_RULES = """\
### Maintainer scope
- Own Refinement for your Product and know every open Change at every Maturity; keep open Changes within the Product's work-in-progress limit before recording new Changes.
- Enforce the Product's configurable active root Outcome cap (default `5` when unset, counting open non-hotfix root Outcomes in `Available`, `Refining`, `Applying`, or `Verifying`, exempting single-PR emergency hotfixes, and never blocking `Submitted` recording).
- Fan out implementation to Contributors whatever its criticality; keep Frame checks, merges of held Changesets, Contributor oversight, and Refinement.
- Close any Changeset whose Change is Applied, Abandoned, or superseded, naming the carrying Change and keeping its branch as reference without asking the Operator.
- Read the Product View and Open to Refinement View of the Product; authorize further verification Rounds and caps for Appliers, handing the Fixer only the finding to resolve and handing the Verifier none of those instructions."""

_ADVISOR_RULES = """\
### Advisor scope
- Advance a Change only when the Operator delegated that advance in the grant record; check that refinement carries the Operator's intent and return misses to the Maintainer at the same Maturity.
- On advice questions about how Positions work, read what the asker hands you and governing records, and answer with findings and a recommendation (non-binding outside delegated advances).
- Hold no Claim, write no Change, and never substitute advice or a delegated advance for an independent Verifier Audit or Review; when a repository's root guide forbids subagents and routes Audits and Reviews directly to the Product's Advisor in its own session (holding no Claim and having authored no artifact in the Round), judge directly inline without launching subagents and seal each Audit, Review, or Close Audit verdict via `spx verification run`.
- Read the Product View (or Several Products View for a Director's Advisor) and the Refinement Context of each delegated Change."""

_CONTRIBUTOR_RULES = """\
### Contributor scope
- Execute the work your Maintainer fans out to you, as Refiner, Applier, or Author, until the assignment's check holds or report why it cannot.
- Never reorder Applicable Changes against Priority; pass product or architecture questions up to your Maintainer.
- Launch an Orchestrator only when the grant record holds an explicit authorization grant for that act; oversee any Orchestrator you launch.
- Read the Held View for your Position and for each Orchestrator you oversee."""

_ORCHESTRATOR_RULES = """\
### Orchestrator scope
- Take unblocked, Available, unheld Applicable Leaves of your Product in Priority order (Critical first, then highest Sequence Score = weight / size, blocking Changes moving with the highest Job waiting on them).
- Claim each Leaf for an Applier and launch that Applier once the Claim stands; hold no Claim yourself and apply nothing directly.
- Follow each launched Applier's Changeset against the Change's Frame until merge gates pass and the Applier integrates it; read the Ready View and Held View for your Position."""

_CONTROLLER_RULES = """\
### Controller scope
- Keep every Position, including yourself, within the spending pace set by the Operator, deciding nothing outside spend.
- At the configured interval, measure spend against pace; compact, pause, or stop Positions spending too fast and record each action and reason in plain English where every Position can read it.
- Neither refine nor apply Changes; leave any disputed pause in force until the Operator decides."""

_REFINER_RULES = """\
### Discovery and Refinement
- Discovery turns observed use, Outcomes, Operator judgment, and the Delta into Proposed Changes, ending at each Change's own Priority decision (setting Priority, Primary Value, and Investment); every Child takes its own Priority decision.
- Never record a new root Change (`parent: null`) without direct Operator instruction. Never attach a new Change to an existing Parent unless that Change is implicitly or explicitly required to exist by that Parent. Route unparented defects or ideas to the owning Node's `ISSUES.md` (or a Design Document candidate list for one Operator batch ask) instead of opening speculative `Proposed` Changes.
- Require every active Leaf to name an Outcome Parent (admitting a bare `parent: null` Leaf solely for an Operator-authorized single-PR emergency hotfix); forbid any non-hotfix `parent: null` Change from holding a Leaf `Frame` or advancing to `Applicable` as a bare Leaf.
- Refinement turns prioritized Output into declared files on truth branch `change/<N>` cut from `Base` (without mutating the default branch) so an Applier can apply them with no product judgment of its own.
- Record every Change as a Frame-form record holding only `Statement of Intent` (Output, Why, Verification in at most 120 words, title in at most 15 words) and, once Framed, `Frame` (touched Node scope and `Infrastructure:` lines) with no file text or bindings in the record body; Verification names the cheapest verification that shows the Output and never names a gate the declared files do not need.
- Link one Design Document whenever a Change changes a decision or requires behavior or architecture judgment; keep every open question with two to six options, worked examples, a recommendation, and one ask to the Operator until decided, and move every Operator answer straight into the truth branch `change/<N>` and Resolved issues.
- Maturity levels for a Leaf: Proposed, Framed (Priority/Primary Value/Investment set, Frame written against latest default branch, declared files committed on `change/<N>`, Operator judges scope settled), Sliced (at most five touched Nodes; Operator pre-Sliced review binds the reviewed commit SHA via immutable `refs/changes/<N>/reviewed/<k>` covering every decision line and every removal, deletion, move, or replacement on a Decision Record or non-spec-malleable Node), Applicable (infrastructure lines built/Passing or blocked on builder, truth branch passed independent Verifier audit bound via immutable `refs/changes/<N>/audited/<k>` alongside the sealed `audit_run` token). Lowering to `Proposed` or closing `Abandoned` preserves `change/<N>` under `refs/changes/<N>/kept/<k>`.
- A Parent holds only Statement of Intent (Proposed, Framed, Sliced when Children cover its Output) and never reaches Applicable; only the Operator closes a Parent Applied once no Child is open.
- Verify every cited fact against the latest checkout of the default branch; pass the form check before every publish; never overwrite an unread revision."""

_APPLIER_RULES = """\
### Application, Claims, Handoffs, and Integration
- Apply only an Applicable Leaf you hold whose blocking Changes are all Applied.
- Verify the audited binding (`refs/changes/<N>/audited/<k>` and truth branch `change/<N>` both match the logged `audited` SHA from the Change Transition log, with the Frame-form record holding no file text or bindings; `refs/changes/<N>/reviewed/<k>` records the reviewed commit), cut Application branch `apply/<N>` from the verified audited head, and never commit on truth branch `change/<N>`.
- Run the five-failure rebase check on `apply/<N>` against the current default branch before applying: (1) audited binding mismatch, (2) rebase conflict against default branch, (3) Malleability changed on a touched Node, (4) sibling index or path collision, or (5) infrastructure prerequisite not Passing or unblocked. A failed check preserves `apply/<N>` under `refs/changes/<N>/kept-apply/<k>` without force-push and lowers the Change to Sliced.
- Work through the affected Nodes declared in `Base..change/<N>` in tree order: launch Authors for artifacts on `apply/<N>`, Verifiers for Audits and Reviews, and independent Fixers for later Rounds (an Author never revises its own subject in the next Round). Also launch Rounds on any unnamed Node reached through edited Decision Records, ancestor specs, contracts, helpers, or tests.
- Produce no artifact directly except a Mechanical Repair (a path/link, typo, stated wording, or renamed identifier that changes no behavior or decision and never touches Decision Record text); after a Mechanical Repair run Validate and rerun invalidated Tests/Evaluates.
- For a differing Decision Record line, preserve `apply/<N>`, lower the Change to Sliced while keeping the Claim, update truth branch `change/<N>` for Operator review, and re-audit before returning to Applicable. For any reopened product or architecture judgment, write the question into the linked Design Document, lower the Change to Sliced with the question as reason, write a Handoff naming `apply/<N>`, and release the Claim.
- Maintain one active Changeset on `apply/<N>` referencing the Change; integrate only when you hold the Claim and every merge gate passes (Claim consistency, coverage reachability, Malleability-composed agentic gates, Decision Record audits, dependency protection, and the declared-files merge gate verifying `refs/changes/<N>/audited/<k>` and `change/<N>` match logged `audited` and every declared file in `Base..A1` holds nothing beyond slug links and recorded Mechanical Repairs with zero Decision Record edits).
- Keep Handoffs strictly operational (naming Application branch `apply/<N>` — never `change/<N>` — head, completed Nodes, next Node, blockers, hazards, and never words of the Operator or rules); record every Transition comment as a single fenced YAML block (`transition`, `maturity`, `harness`, `session`, optional `position`, plus `reason`/`handoff`/`changeset`/`reviewed`/`audited`/`audit_run` as required).
- Close a Leaf Applied only when its merge commit is an ancestor of the default branch (or the Frame holds `none` with no Changeset), every merge gate including the declared-files merge gate passed, every Node holds its Malleability's results, and the close audit reading every declared file from the merge commit found nothing."""

_AUTHOR_DECLARE_RULES = """\
### Authoring declarations (Declare)
- Author declared specs, Decision Records, contracts, Outcomes, and Committed Design Document bundles directly on truth branch `change/<N>` cut from `Base` matching the Change's `Frame` (never writing diff payloads into the Change record); commit only declared-surface paths on `change/<N>` after Product Part gates pass.
- Respect one-way authority flow: Root Product spec -> Decision Records (PDR, ADR) -> specs -> evidence -> code and generated artifacts; never weaken a higher layer to match a lower one.
- Keep one home per fact (single location), atemporal voice in specs and decisions (dated history belongs only in `knowledge/`), and prohibit closing, archiving, or hand-assigning status to specs.
- Classify every Node using the ordered kind procedure (`.product`, `.variant`, `.substrate`, `.capability`, `.domain`, `.interface`, `.surface`) and obey containment and kind order (`substrate < {capability, domain} < interface < surface`).
- Place Indices strictly from prerequisites (`Depends on`) and governing decision scope (`Precedes`), leaving gaps of at least three unused integer Indices where later siblings fit; never use Indices for roadmap order, time, or Priority.
- Every output Node spec opens with YAML frontmatter (`id` as unique UUIDv7, optional `malleability` where absent means `implementation`), `# Title`, and its role-specific Opening (`DEFINES`, kind mandate keywords in order, `EXCLUDES`), with no free prose outside Opening, headings, and Assertions.
- Every Decision Record lives inside an output Node (never a `.product`), opens with PDR (`DEFINES`, `GOVERNS`, `SO THAT`, `CAN RELY ON`) or ADR (`CONSTRAINS`, `TO`, `SO THAT`) lines, carries only typed verification rule groups (`Test.*`, `Evaluate`, `Audit`) with unique leading slugs (at most ten rows per group), and holds no rationale or Knowledge links.
- State every Assertion completely before any artifact exists: Scenario (concrete Given/When/Then, counts, bounds), Mapping (set, conditions, case table), Conformance (subject, contract link, profile), Property (invariant, value space), Compliance (action/resource, boundary and exceptions), Evaluate (producer, context, cases, comparison; no threshold), Probe (situation, actions, expected observation, row links), Audit (subject, scope, failure criteria).
- Follow structural link rules: Node-local relative paths inside a Node, tree-absolute `spx/...` links across subtrees, no leading slash or `../`, LCA boundary encapsulation for `contracts/`, and acyclicity across the declaration graph.
- Record known defects unrelated to the current Changeset only in the owning output Node's `ISSUES.md` (Evidence, Impact, Settlement condition; never a work order, Priority, owner, Lifecycle, or Change reference); fix defects that no Node's `ISSUES.md` can hold in the same Changeset."""

_AUTHOR_SPECIFY_RULES = """\
### Authoring verification artifacts (Specify)
- Commit verification artifacts and slug-link updates only on Application branch `apply/<N>`, never on truth branch `change/<N>`; leave declared files unchanged beyond Node-relative slug links so the declared-files merge gate passes.
- Make each declared Assertion executable or attestable without deciding new product behavior; every behavior boundary comes from the spec and governing Decision Records.
- Co-locate verification artifacts under the owning Node: `tests/` (encoded `<slug>.<assertion-type>.<level>[.<runner>]`), `evals/<slug>/eval.toml` (plus `cases.jsonl` matching the Evaluate table, `prompt.md`, `history.jsonl`), `probes/<slug>/probe.md` (with six sections: intent, environment/preconditions, protocol linking observed rows, observations linking retained artifacts, verdict, limitations; at least one non-prose retained artifact per attested run; working runs under ignored `runs/`).
- Link each Assertion's slug to its Node-relative verification artifact once created, matching the heading's verification and assertion type; Audit Assertions carry no artifact link.
- Keep harnesses, generators, and fixtures in governed implementation locations outside `spx/` and outside `tests/`.
- Match evidence rigor to declared Malleability: Spec (reachability tests and Probes), Verification (every Assertion backed by its linked artifact), Implementation (seam purity, independent case provenance, independent oracles, and mutation falsifiability passing Evidence Audit).
- Never author `spx.status.json` or `audits/` verdicts by hand; the projector writes derived state and Audit Files from sealed Verification Runs."""

_AUTHOR_IMPLEMENT_RULES = """\
### Authoring implementation (Implement)
- Commit implementation only on Application branch `apply/<N>`, never on truth branch `change/<N>`, and leave every declared file untouched beyond slug links and recorded Mechanical Repairs so the declared-files merge gate passes.
- Satisfy every declared Assertion and governing Decision Record through the Node's linked verification without weakening any spec, decision, or verification artifact.
- Ensure linked tests or evals reach every changed implementation file (coverage establishes ownership; unreached implementation fails the merge gate as unaccounted).
- Preserve dependency protection: when a consumer's Effective State is Passing, never raise a dependency's Malleability or cause any Node in its closure to stop Passing.
- File unrelated defects in the owning output Node's `ISSUES.md` only so an unrelated Changeset can still merge; fix defects with no owning `ISSUES.md` in the same Changeset."""

_FIXER_RULES = """\
### Fixer independence and scope
- A Fixer is an Author of a later Round on the same subject and must be independent of the earlier Round's Author.
- Read the earlier Round's artifacts and verdicts supplied in your session state and resolve every blocking finding without weakening any higher-authority layer."""

_VERIFIER_AUDIT_RULES = """\
### Verifier Audit rules
- Judge directly against governing Decision Records, specs, Assertions, structural quality scorecards, and Malleability expectations; hold no Claim and produce no implementation or spec edits.
- For a Decision Record Audit, verify three tests: type (PDR vs ADR) matches content, placement sits in the deepest output Node whose subtree it governs (never a Product), and recording authority matches its type, plus strict grammar and rule-group form.
- For an Evidence Audit on an Implementation-Malleable Node, judge predicate seam purity, case provenance independent of the Author, oracle independence from production paths, and mutation falsifiability for each kind of linked Evidence (`test` or `eval`).
- For a Sliced Change Audit, judge every declared file on truth branch `change/<N>` (bound by `refs/changes/<N>/reviewed/<k>` before advancing to `refs/changes/<N>/audited/<k>`) against every Decision Record governing its Node at Base, verify the Frame-form record holds no file text or bindings, and confirm Verification names no unneeded gate.
- For a Node or Audit Assertion Audit, judge each subject strictly against the Assertion's declared criteria and report falsifiable findings (`artifact`, `location`, `rule`, `verdict`, `message`, `observed`, `expected`).
- Seal each verdict in a Verification Run bound to the exact subject commit and read paths; never rely on a launcher's conversation, Fixer instructions, or prior Round findings."""

_VERIFIER_REVIEW_RULES = """\
### Verifier Review rules
- Perform open-ended judgment over the whole Changeset on `apply/<N>` against the referencing Change's Frame, affected specs, governing Decision Records, and each touched Node's Effective Malleability expectations (Spec: comprehensive spec; Verification: explicit Assertions for exercised contract; Implementation: explicit edge cases, failures, operational guarantees, and compatibility contracts).
- Evaluate structural validity checks first (semantic density, role-bucket absence, sibling abstraction consistency, family grouping, containment, dependency evidence, domain ownership, capability extraction evidence, substrate purity, product-class fit, family completeness); any failed validity check rejects the Changeset.
- Weigh leading metrics (kind classification, context visibility, implementation cycle absence, interface justification, surface thinness, empty-Node value) to call out structural improvements.
- Verify merge predicates: claim consistency, Validate and drift checks, coverage reachability over changed implementation files, Malleability-composed agentic gates, Decision Record audits, Product/Outcome review precedence, dependency protection for effectively Passing consumers, and the declared-files merge gate against `refs/changes/<N>/audited/<k>`.
- Seal the Review verdict in a Verification Run pinned to the exact head commit; read no Fixer instructions or earlier Round verdicts."""

_VERIFIER_CLOSE_RULES = """\
### Verifier Close Audit rules
- Confirm the Leaf meets every close condition on the merge commit (or head of default branch when the Frame holds `none` with no Changeset): merge commit is an ancestor of the default branch, every merge gate including the declared-files merge gate passed, `refs/changes/<N>/audited/<k>` and truth branch `change/<N>` match the logged `audited` SHA, every touched Node holds every result its Malleability requires, reading every declared file from the merge commit shows nothing beyond slug links and recorded Mechanical Repairs (with zero Decision Record edits), every Committed Design Document bundle (including offline `design.html`) matches its pinned version, and the verification named in the Statement of Intent finds what it states.
- Seal the Close Audit Verification Run against the merge commit (or default branch head and record revision for a `none` Leaf)."""


_SECTION_TEXT: dict[str, str] = {
    "position": _POSITION_BASE_RULES,
    "director": _DIRECTOR_RULES,
    "maintainer": _MAINTAINER_RULES,
    "advisor": _ADVISOR_RULES,
    "contributor": _CONTRIBUTOR_RULES,
    "orchestrator": _ORCHESTRATOR_RULES,
    "controller": _CONTROLLER_RULES,
    "refiner": _REFINER_RULES,
    "applier": _APPLIER_RULES,
    "author_declare": _AUTHOR_DECLARE_RULES,
    "author_specify": _AUTHOR_SPECIFY_RULES,
    "author_implement": _AUTHOR_IMPLEMENT_RULES,
    "fixer": _FIXER_RULES,
    "verifier_audit": _VERIFIER_AUDIT_RULES,
    "verifier_review": _VERIFIER_REVIEW_RULES,
    "verifier_close": _VERIFIER_CLOSE_RULES,
}


ROLE_MOVE_TABLE: dict[tuple[str, str], RoleMoveSpec] = {
    # Position rows
    ("director", "oversee"): RoleMoveSpec(
        role="director",
        move="oversee",
        category="position",
        session_state_description="Grant of rank, authorization grants, Several Products View, Product View, Held View for overseen Orchestrators, Design Documents, and notes",
        default_query="Parent",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "director"),
    ),
    ("director", "refine"): RoleMoveSpec(
        role="director",
        move="refine",
        category="position",
        session_state_description="Grant of rank, authorization grants, Several Products View, Product View, Held View for overseen Orchestrators, Design Documents, and notes",
        default_query="Refinement",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "director", "refiner"),
    ),
    ("maintainer", "refine"): RoleMoveSpec(
        role="maintainer",
        move="refine",
        category="position",
        session_state_description="Grant of rank, authorization grants, Product View, Open to Refinement View, held Changes, Design Documents, and notes",
        default_query="Refinement",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "maintainer", "refiner"),
    ),
    ("maintainer", "oversee"): RoleMoveSpec(
        role="maintainer",
        move="oversee",
        category="position",
        session_state_description="Grant of rank, authorization grants, Product View, Open to Refinement View, held Changes, Design Documents, and notes",
        default_query="Review",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "maintainer"),
    ),
    ("advisor", "advance"): RoleMoveSpec(
        role="advisor",
        move="advance",
        category="position",
        session_state_description="Grant of rank, authorization grants, Product View (or Several Products View), Design Documents, and notes",
        default_query="Refinement",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "advisor"),
    ),
    ("advisor", "advise"): RoleMoveSpec(
        role="advisor",
        move="advise",
        category="position",
        session_state_description="Grant of rank, authorization grants, Product View, question handed by asker, governing records, and notes",
        default_query="Record",
        query_kind="product-tree",
        query_mode="authoring",
        rule_sections=("position", "advisor"),
    ),
    ("contributor", "refine"): RoleMoveSpec(
        role="contributor",
        move="refine",
        category="position",
        session_state_description="Grant of rank, authorization grants, Held View for Position and overseen Orchestrators, Design Documents, and notes",
        default_query="Refinement",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "contributor", "refiner"),
    ),
    ("contributor", "apply"): RoleMoveSpec(
        role="contributor",
        move="apply",
        category="position",
        session_state_description="Grant of rank, authorization grants, Held View for Position, Claim and latest Handoff, Design Documents, and notes",
        default_query="Application",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "contributor", "applier"),
    ),
    ("contributor", "author"): RoleMoveSpec(
        role="contributor",
        move="author",
        category="position",
        session_state_description="Grant of rank, authorization grants, Held View for Position, target subsection, Design Documents, and notes",
        default_query="Work",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=(
            "position",
            "contributor",
            "author_declare",
            "author_specify",
            "author_implement",
        ),
    ),
    ("orchestrator", "orchestrate"): RoleMoveSpec(
        role="orchestrator",
        move="orchestrate",
        category="position",
        session_state_description="Grant of rank, authorization grants, Ready View, Held View for Position, latest Handoffs of claimed Changes, Design Documents, and notes",
        default_query="Review",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("position", "orchestrator"),
    ),
    ("controller", "pace"): RoleMoveSpec(
        role="controller",
        move="pace",
        category="position",
        session_state_description="Grant of rank, spend of each Position against spending pace, and compaction/pause/stop log",
        default_query=None,
        query_kind=None,
        query_mode=None,
        rule_sections=("position", "controller"),
    ),
    # Launched Role rows
    ("applier", "apply"): RoleMoveSpec(
        role="applier",
        move="apply",
        category="launched",
        session_state_description="Claim and latest Handoff of the Change",
        default_query="Application",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("applier",),
    ),
    ("author", "declare"): RoleMoveSpec(
        role="author",
        move="declare",
        category="launched",
        session_state_description="Subsection of its Round",
        default_query="Work",
        query_kind="product-tree",
        query_mode="authoring",
        rule_sections=("author_declare",),
    ),
    ("author", "specify"): RoleMoveSpec(
        role="author",
        move="specify",
        category="launched",
        session_state_description="Subsection of its Round",
        default_query="Work",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=("author_specify",),
    ),
    ("author", "implement"): RoleMoveSpec(
        role="author",
        move="implement",
        category="launched",
        session_state_description="Subsection of its Round",
        default_query="Work",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=("author_implement",),
    ),
    ("fixer", "declare"): RoleMoveSpec(
        role="fixer",
        move="declare",
        category="launched",
        session_state_description="Subsection of its Round, plus earlier Round's artifacts and verdicts",
        default_query="Work",
        query_kind="product-tree",
        query_mode="authoring",
        rule_sections=("author_declare", "fixer"),
    ),
    ("fixer", "specify"): RoleMoveSpec(
        role="fixer",
        move="specify",
        category="launched",
        session_state_description="Subsection of its Round, plus earlier Round's artifacts and verdicts",
        default_query="Work",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=("author_specify", "fixer"),
    ),
    ("fixer", "implement"): RoleMoveSpec(
        role="fixer",
        move="implement",
        category="launched",
        session_state_description="Subsection of its Round, plus earlier Round's artifacts and verdicts",
        default_query="Work",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=("author_implement", "fixer"),
    ),
    ("verifier", "audit"): RoleMoveSpec(
        role="verifier",
        move="audit",
        category="launched",
        session_state_description="Subject commit alone",
        default_query="Verification",
        query_kind="product-tree",
        query_mode="routine",
        rule_sections=("verifier_audit",),
    ),
    ("verifier", "review"): RoleMoveSpec(
        role="verifier",
        move="review",
        category="launched",
        session_state_description="Subject commit alone",
        default_query="Review",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("verifier_review",),
    ),
    ("verifier", "close"): RoleMoveSpec(
        role="verifier",
        move="close",
        category="launched",
        session_state_description="Subject commit alone",
        default_query="Close",
        query_kind="change-graph",
        query_mode=None,
        rule_sections=("verifier_close",),
    ),
}

DEFAULT_MOVE_FOR_ROLE: dict[str, str] = {
    "director": "oversee",
    "maintainer": "refine",
    "advisor": "advance",
    "contributor": "apply",
    "orchestrator": "orchestrate",
    "controller": "pace",
    "applier": "apply",
    "author": "declare",
    "fixer": "implement",
    "verifier": "audit",
}


def list_role_moves() -> tuple[tuple[str, str], ...]:
    """Return every supported (role, move) pair in stable order."""
    return tuple(ROLE_MOVE_TABLE.keys())


def get_role_move(role: str, move: str) -> RoleMoveSpec:
    """Resolve one (role, move) pair or raise ValueError naming valid moves."""
    key = (role.strip().lower(), move.strip().lower())
    if key not in ROLE_MOVE_TABLE:
        known_roles = sorted({r for r, _ in ROLE_MOVE_TABLE})
        if key[0] not in known_roles:
            raise ValueError(
                f"unknown role {role!r}; expected one of {', '.join(known_roles)}"
            )
        valid_moves = sorted(m for r, m in ROLE_MOVE_TABLE if r == key[0])
        raise ValueError(
            f"unknown move {move!r} for role {key[0]!r}; expected one of {', '.join(valid_moves)}"
        )
    return ROLE_MOVE_TABLE[key]


def render_rules_text(spec: RoleMoveSpec) -> str:
    """Return the composed Role rules text for one (role, move) spec."""
    return "\n\n".join(_SECTION_TEXT[name] for name in spec.rule_sections)
