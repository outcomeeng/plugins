---
name: apply
description: >-
  ALWAYS invoke this skill before implementing any product-tree work item.
  NEVER write code, tests, or architecture for a product-tree node without this skill.
argument-hint: "[full-spx-node-path | plan-or-proposal]"
allowed-tools: Read, Edit, {{! tool('use_skill') !}},{!% if target == 'claude' %!} Agent,{!% else %!} {{! tool('spawn_agent') !}}, {{! tool('wait_agent') !}},{!% endif %!} {{! tool('ask_user') !}}, Bash(git status:*), Bash(git rev-parse:*), Bash(git diff:*), Bash(spx validation:*), Bash(spx spec status:*), Bash(spx test:*), Bash(just test:*), Bash(just check:*), Bash(just check-full:*), Bash(just verify:*), Bash(just validate:*), Bash(pnpm test:*), Bash(pnpm run test:*), Bash(pnpm run check:*), Bash(pnpm run lint:*), Bash(pnpm run typecheck:*), Bash(pnpm run validate:*), Bash(pnpm run verify:*), Bash(npm test:*), Bash(npm run test:*), Bash(npm run check:*), Bash(npm run lint:*), Bash(npm run typecheck:*), Bash(npm run validate:*), Bash(npm run verify:*), Bash(yarn test:*), Bash(yarn run test:*), Bash(yarn run check:*), Bash(yarn run lint:*), Bash(yarn run typecheck:*), Bash(yarn run validate:*), Bash(yarn run verify:*), Bash(bun test:*), Bash(bun run test:*), Bash(bun run check:*), Bash(bun run lint:*), Bash(bun run typecheck:*), Bash(bun run validate:*), Bash(bun run verify:*), Bash(uv run pytest:*), Bash(pytest:*), Bash(cargo test:*), Bash(cargo check:*), Bash(cargo clippy:*), Bash(cargo fmt --check:*), Bash(go test:*), Bash(go vet:*), Bash(make test:*), Bash(make check:*), Bash(make verify:*), Bash(make validate:*)
---

<objective>
A product-tree work item implemented, verified, and delivered to the boundary the user requested — the default branch on origin unless the request names a narrower one.

</objective>

<invocation_modes>

The raw invocation string `$ARGUMENTS` controls what runs before the per-node flow below. Parse it exactly once before Step 0:

- `$ARGUMENTS` containing a canonical full `spx/...` node path → the work queue is that single node.
- Empty `$ARGUMENTS` → determine the work from the conversation, as canonical full `spx/...` node paths. When the conversation names no work, report "Nothing to apply" and stop.

When the work is described as a plan or proposal rather than a specific node or queue, use skill `product-tree:slice` first: it selects the next executable observable slice and produces the node set that becomes this flow's work queue. Skip the preflight when the queue is already a specific node or node list.

Complete Step 1 before the queue loop in every mode. When the queue holds more than one node, order by numeric index prefix (lower first) — lower-indexed nodes constrain higher-indexed ones. For each node in order:

1. Run Steps 2–9 on the node, and Step 1 again first when a compaction has made the foundation marker absent.
2. Confirm the final gate subject is committed and the worktree is clean.
3. Proceed to the next node without stopping or asking, subject to the gate cap of two counted rejections in `<review_gates>`.

If a node's flow cannot reach its gate-specific passing state or a passing review within the gate cap of two counted rejections, stop the queue and report the failed node, the failed step, and every node remaining in the queue. Step 10 (`/merge`) runs once over the whole changeset after the queue completes.

</invocation_modes>

<language_detection>

Before starting Step 3, determine the product language:

- `tsconfig.json` exists -> **TypeScript**
- `pyproject.toml` or `setup.py` exists -> **Python**
- `Cargo.toml` or `rust-toolchain.toml` exists -> **Rust**
- `go.mod` exists -> **Go**
- Multiple supported language markers exist -> inspect the loaded spec node for a single applicable language; when ambiguity remains, ask the operator and stop before Step 3 until one language is selected
- No supported marker exists, or the selected language has no installed architecture, test, and code skills -> stop before Step 3 and report the exact marker state plus the missing language-plugin capability

Proceed to Step 3 only after exactly one supported language and its required skill surface resolve. Use that language for ALL Steps 3–8. Do not switch mid-flow.

</language_detection>

<scope_detection>

Before starting Step 3, determine the change's scope — this determination governs every later gate:

- **Node-local** — the entire diff stays within the target node's own directory (its spec, its `tests/`, and the implementation files that node governs).
- **Cross-node** — the work touches anything else: a refactor, a move, a consolidation, a cross-cutting rename, a shared enabler, a sibling spec, or any file outside the target node.

When the scope is cross-node, every audit gate — Steps 4, 8, and 8a — runs at **whole-changeset** scope, not only the target node, and Step 9 is REQUIRED before the flow may be declared complete. A per-node audit reads only the target node's files; it cannot see a regression the change introduced in a file the node does not own. Carry the determination through Steps 4, 8, and 8a — each gate step restates the scope requirement at its point of action.

</scope_detection>

<launch_contract>

Each audit or review step below requests exactly one native launch with its mapped subagent name and target-only prompt. Use the native tool schema and result-collection capabilities. A failed launch or unusable final result stops that invocation: analyze and report the exact failure without another launch, a substitute subagent or model, an alternative launch mechanism, or an audit in this conversation.

Persist accepted requirements in decisions and specs before dispatch. Start each Verifier without authoring history, following the root guide's isolation mechanics. Never append an author-written context packet, reasoning, summary, or suggested verdict. The invoked skill independently discovers its evidence from the target and configured instructions.

Completed structured verdicts follow the existing finding-repair workflow: repair the defect class, verify and checkpoint the changed subject, then make one launch for that new subject. Never use a repair loop to replace a failed launch or unusable result. While the native capability reports work still running, collect that same invocation; an observation timeout never authorizes a new launch.

</launch_contract>

<gate_verdicts>

The verdict of each artifact auditor this flow launches — `{{! subagent_name('product-tree', 'adr-auditor') !}}`, `{{! subagent_name('product-tree', 'test-evidence-auditor') !}}`, `{{! subagent_name('product-tree', 'eval-evidence-auditor') !}}`, and `{{! subagent_name('product-tree', 'implementation-auditor') !}}` — is the terminal status of the sealed run whose token its launch returns, read through the run's rendered projection:

- `approved` passes the gate.
- `rejected` rejects the subject whatever its finding count.
- A launch whose run `spx` refused a payload or the finish of is `blocked`.

No approval comes from a verdict object outside the run, a transcript, a task-output file, or prose. The run file the launch returns is the input of a Fixer under `<repair_routing>`.

</gate_verdicts>

<repair_routing>

The main conversation runs per-node authoring, implementation, and behavior-preserving simplification, and dispatches the auditors and reviewers its gates require. It repairs a finding only as this section states. This section covers a finding of an audit run sealed `rejected` and a valid `blocking` finding of the sealed whole-changeset review run.

- **Mechanical Repair.** A path or link, a typo, a wording the finding states, or a renamed identifier is a Mechanical Repair; Decision Record text never is. Make it in the main conversation, then run Validate and run again every Test and Evaluate result the repair invalidates. It adds no Verifier pass of its own; the next Verifier pass judges it.
- **Fixer handoff.** Hand every other repair to a Fixer in an agent session of its own, independent of the Round's Author, launched from the definition that produces the subject the finding cites, as the table below names. The Fixer's task message is exactly the run file, unchanged, followed by the instruction "attend to every rule the run names and sweep each named class across the whole target". Add no summary, remedy, class name, or other interpretation of the findings. The Fixer returns, for each repair, the clause it applies and the check that shows the class closed; the gate reads the next Verifier's verdict, never that check.
- **Decision line.** When a repair needs a Decision Record line that differs from the reviewed line, make no repair. Use skill `product-tree:manage-change` to return the Change this flow applies to Sliced, use skill `product-tree:author-change` to write the new line into the Change, and stop with the Change returned for the review of the Operator, or of the delegate of the advance to Sliced.
- **No other repair here.** Make no repair other than a Mechanical Repair in the main conversation. Where the harness supplies no definition that produces the subject the finding cites, stop with an unavailable result that names the run file and the missing definition.

| Subject the finding cites                                                                        | Definition                                                        |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------- |
| A Decision Record, a spec, or another artifact `/author` writes                                  | `{{! subagent_name('product-tree', 'change-author') !}}`          |
| Verification evidence for a Node's Assertions                                                    | `{{! subagent_name('product-tree', 'change-verifier') !}}`        |
| Tests for Assertions routed to test                                                              | `{{! subagent_name('product-tree', 'change-tester') !}}`          |
| Implementation of a Node in its language                                                         | `{{! subagent_name('product-tree', 'change-implementer') !}}`     |
| A skill surface: a `SKILL.md`, another file in a skill directory, or an authored shared fragment | `{{! subagent_name('product-tree', 'change-skill-author') !}}`    |
| A subagent definition                                                                            | `{{! subagent_name('product-tree', 'change-subagent-author') !}}` |

</repair_routing>

<stabilized_diff_rule>

Before any audit gate or whole-changeset review runs, self-converge the diff: read the changed specs, tests, and implementation together; confirm the design is coherent; and fix obvious contradictions before asking an auditor or reviewer to find them. Audit gates confirm a stabilized design. They are not the design loop.

When a gate seals a run `rejected` or returns `BLOCKED`, or when a review surfaces a valid `blocking` finding, treat it as evidence of a defect class and route its repair under `<repair_routing>`. The class is the rule the finding cites, as the cited standard defines that rule; the finding's examples are instances of the class, never its definition. Same-class means the same cited clause, the same source contract, evidence pattern, lifecycle step, generated-source relationship, or architectural boundary that clause governs. A repair fixes every instance the cited clause covers across the touched node(s) and changes nothing the clause does not require. A patch to the cited line alone is sufficient only when a sweep under that clause proves the defect isolated.

Record each repair with the clause it applies and the check that shows the class closed; a Fixer returns both. That record enters the next `VERIFICATION_DISPATCH_READY` record under `<verification_checkpoint>`.

Do not re-run a gate after every micro-edit. Batch the class repair, re-read the affected diff, then run the gate once on the stabilized tree.

A rejection whose defect class a prior repair already claimed to close invalidates that repair invariant. Stop localized patching, analyze why the class survived, widen the repair and the same-class scan, and amend the governing workflow, standard, or source contract before the next dispatch. The work queue stops at the node that raised the repeat until that amendment lands; a new line number, file, or example does not make it a new class.

</stabilized_diff_rule>

<verification_checkpoint>

Use skill `product-tree:merging-standards` and read its `merge-policy.md` reference before the first dispatch of the flow; `<verification_dispatch_readiness>` and `<verification_result_projection>` are its sections, and invoking the compact loader alone does not load them.

Before dispatching any persisted audit or review gate, bind its subject to an exact local commit:

1. Use skill `product-tree:sync-base` before every deterministic verification command and before every dispatch, and record the result it returns — `already_current` or `rebased` — for the exact head, read from the command and never from memory. Only origin knows the base moved; a result established on a head behind the fetched base tip is a verdict on a tree that cannot merge, and every verifier's resolver refuses that head as a `stale-base` block. A `rebased` result reopens the deterministic results and Verifier verdicts its preservation proof does not cover.
2. Changes may remain uncommitted until another agent session or human is expected or asked to read them. Before dispatching an audit or review, run the touched-scope deterministic verification required by the repository overlay when preparing a gate. Do not run an aggregate gate whose generated-output drift check requires committed generator sources and generated output before creating the checkpoint.
3. When the relevant tracked or untracked files differ from `HEAD`, use skill `product-tree:commit-changes` before dispatch to commit the exact current version regardless of whether the latest verification state is `passing`, `failing`, or `not-run`; preserve that state in the checkpoint result. After any further change, commit the new version before another audit or review.
4. Confirm the worktree is clean and record the checkpoint's full `HEAD` commit ID.
5. Dispatch the gate only when the required deterministic verification is `passing`, against the committed `<base>..<head>` scope. A `failing` or `not-run` checkpoint remains valid local history for recovery and collaboration while withholding gate dispatch. Do not supply a live file list for a gating run. The repository's declared full deterministic gate, when required, runs once against the clean checkpoint head as a later lifecycle step rather than before every checkpoint.
6. Emit the complete `VERIFICATION_DISPATCH_READY` record `/merging-standards` `<verification_dispatch_readiness>` defines, bound to that exact clean head, and dispatch only once it is complete. `VERIFICATION_DISPATCH_BLOCKED` withholds the dispatch until the named field, subject, result, writer, or defect class is resolved.

An audit or review over modified or untracked files is advisory. It may provide early feedback, but it never satisfies a Step 4, Step 8, Step 8a, Step 9, or merge-readiness predicate. Commit the exact version before dispatching any persisted gate or asking another agent session or human to read a reusable verification subject.

A Verifier that returns a `stale-base` block returned no verdict: use skill `product-tree:sync-base`, re-establish the deterministic results on the rebased head, checkpoint, and dispatch again. After a rejected audit or valid `blocking` review finding, have the defect class repaired under `<repair_routing>`, rerun deterministic verification, and create a new checkpoint commit before redispatch. Append the rejection to the record's `priorRejections` — Verifier, exact head, finding identifiers, defect classes, failed repair invariant, root cause, widened repair rule, and same-class scan — and record in the new head's `sameClassScans` the cited clause each repair applies and the check that shows its class closed. Redispatch only once the new head's record proves every rejection resolved. The next Verifier's verdict, never the recorded check, decides whether the class closed. Preserve the earlier checkpoint identity while its run remains prior context; do not amend the audited commit in place.

</verification_checkpoint>

<result_carryover>

Each Verifier result is preserved once where that Verifier's own skill records it — the `spx verification run` record for `changes-reviewer` and for `implementation-auditor`, the returned structured verdict for every Auditor that returns one. What the flow carries forward from there is the bounded projection `/merging-standards` `<verification_result_projection>` defines: the result reference or raw run token, exact head, verdict, finding identifiers, defect classes, and next required action.

Reopen the complete result by reference when a finding needs exact detail. Never re-paste a complete Verifier payload into a later step, a queue transition to the next node, or the closeout.

</result_carryover>

<evidence_auditor_gate>

After Step 8, run the applicable artifact-type evidence auditors over the stabilized diff. This gate applies to node-local and cross-node changes. It is the flow's only evidence audit, and it checks every evidence artifact the final changeset would publish. It runs after implementation because an agentic gate dispatches only once deterministic verification passes on its subject, and the evidence Step 5 establishes passes only after Step 7 implements what it verifies.

Run deterministic verification first. Bring local validation, tests, and required eval runs to passing for the touched scope before dispatching evidence auditors. An evidence auditor reads and judges evidence quality; it never runs deterministic verification.

Dispatch `{{! subagent_name('product-tree', 'test-evidence-auditor') !}}` during Step 8a when the diff creates or modifies any Test Assertion row under a `Test.*` group heading, the test file its slug links, or a test-infrastructure artifact imported by a linked test. For each affected governing node, pass only its canonical node path. The invoked audit discovers the assertions, linked tests, and complete evidence chain. If the run seals `rejected` or `blocked`, have the evidence defect class repaired under `<repair_routing>`, re-run deterministic verification, and re-dispatch Step 8a.

Dispatch `{{! subagent_name('product-tree', 'eval-evidence-auditor') !}}` during Step 8a when the diff creates or modifies any Evaluate Assertion row under an `Evaluate` group heading, the eval rule its slug links, `eval.toml`, `prompt.md`, `cases.jsonl`, `history.jsonl`, or a producer artifact for an eval-backed assertion. For each affected governing node, pass only its canonical node path. The invoked audit discovers the assertions, eval artifacts, and producers. If the run seals `rejected` or `blocked`, have the evidence defect class repaired under `<repair_routing>`, re-run the required eval evidence, and re-dispatch Step 8a.

Before dispatching an applicable evidence auditor, apply `<verification_checkpoint>`; carry each verdict forward under `<result_carryover>`. When both evidence classes changed, dispatch both auditors against the same checkpoint. When the scope is cross-node (see `<scope_detection>`), enumerate every governed node whose linked test or eval evidence the change creates, modifies, or invalidates, and dispatch each applicable auditor once per governed node and evidence type, in parallel when independent. Read each verdict under `<gate_verdicts>`. Step 8a completes only after every applicable evidence-auditor run is sealed `approved` on the exact committed diff it reviews.

</evidence_auditor_gate>

<skill_map>

Step 0 and Steps 1–2 are language-independent. Steps 3–8 use the detected language. Steps 9 and 10 are language-independent; Step 0 runs only when the work is described as a plan or proposal rather than a specific node or queue, Step 9 runs only when the change reaches beyond the target node, and Step 10 runs unless the work is explicitly scoped to a proposal, analysis, review, or local-only change.

| Step | Purpose                  | TypeScript                                                                                                                                | Python                                                    | Rust                                                  | Go                                                |
| ---- | ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- | ----------------------------------------------------- | ------------------------------------------------- |
| 0 §  | Select the slice         | {!% require_skill 'product-tree:slice' %!}                                                                                                | same                                                      | same                                                  | same                                              |
| 1    | Load methodology         | {!% require_skill 'product-tree:understand' %!}                                                                                           | same                                                      | same                                                  | same                                              |
| 2    | Load context             | Use skill `product-tree:contextualize` for `{full-spx-node-path}`.                                                                        | same                                                      | same                                                  | same                                              |
| 3    | Architect                | {!% require_skill 'typescript:author-typescript-architecture' %!}                                                                         | {!% require_skill 'python:author-python-architecture' %!} | {!% require_skill 'rust:author-rust-architecture' %!} | {!% require_skill 'go:author-go-architecture' %!} |
| 4    | Architecture audit       | `{{! subagent_name('product-tree', 'adr-auditor') !}}` agent                                                                              | same                                                      | same                                                  | same                                              |
| 5    | Establish evidence       | {!% require_skill 'product-tree:verify' %!}                                                                                               | same                                                      | same                                                  | same                                              |
| 6    | Confirm failing evidence | Run the evidence Step 5 established                                                                                                       | same                                                      | same                                                  | same                                              |
| 7    | Implement                | {!% require_skill 'typescript:author-typescript-code' %!}                                                                                 | {!% require_skill 'python:author-python-code' %!}         | {!% require_skill 'rust:author-rust-code' %!}         | {!% require_skill 'go:author-go-code' %!}         |
| 7a   | Simplify implementation  | {!% require_skill 'typescript:simplify-typescript-code' %!}                                                                               | no simplification skill                                   | {!% require_skill 'rust:simplify-rust-code' %!}       | {!% require_skill 'go:simplify-go-code' %!}       |
| 8    | Implementation audit     | `{{! subagent_name('product-tree', 'implementation-auditor') !}}` agent                                                                   | same                                                      | same                                                  | same                                              |
| 8a   | Evidence-auditor gates   | `{{! subagent_name('product-tree', 'test-evidence-auditor') !}}`, `{{! subagent_name('product-tree', 'eval-evidence-auditor') !}}` agents | same                                                      | same                                                  | same                                              |
| 9    | Whole-changeset review † | `{{! subagent_name('product-tree', 'changes-reviewer') !}}` agent                                                                         | same                                                      | same                                                  | same                                              |
| 10   | Merge ‡                  | {!% require_skill 'product-tree:merge' %!}                                                                                                | same                                                      | same                                                  | same                                              |

§ Step 0 runs only when the work is described as a plan or proposal rather than a specific node or queue; it selects the observable slice whose node set becomes the work queue (see `<invocation_modes>`).
† Step 9 runs only when the change touches files or specs beyond the target node (see the step for the condition).
‡ Step 10 runs for any change destined for the default branch — skip only when the user explicitly scoped the work to a proposal, analysis, review, or local-only change (see the step).

Invoke the exact skill or agent surface shown. Never substitute, skip, or reorder.

</skill_map>

<workflow>

<step number="0" name="Select the slice" frequency="only for a plan or proposal">

Use skill `product-tree:slice` when the work is described as a plan or proposal rather than a specific node or queue, per `<invocation_modes>`; its node set becomes the work queue. Skip this step for a specific node or node list.

</step>

<step number="1" name="Load methodology" frequency="once per session and after every compaction">

Use skill `product-tree:understand`.

This loads the product-tree methodology — node types, assertion formats, durable map rules. Skip only while a live `<PRODUCT_TREE_FOUNDATION>` marker is present: after a compaction the marker counts as absent until this step emits it again.

**Do not proceed until complete.**

</step>

<step number="2" name="Load work item context" frequency="every node and after every compaction">

Use skill `product-tree:contextualize` with the canonical full `spx/...` node path from the work queue.

Load the full context hierarchy for the specific node — parent chain, sibling nodes, applicable decisions, assertions.

**Repeat for every new node, and for the current node after every compaction**, which empties the set of contextualized nodes. Do not reuse context from a previous node.

**Do not proceed until complete.**

</step>

<step number="3" name="Architect">

Invoke the architecting skill for the detected language.

Produce the ADR(s) for the work item. The architecture must be complete before audit.

Before the architecture audit, use skill `product-tree:verify` separately for every new or changed ADR/PDR path. This moves each decision rule into its canonical verification subsection and supplies that subsection's tag before the auditor judges the decision. Keep target-node assertion routing in Step 5; this pre-audit decision routing creates no executable evidence link inside the decision record.

</step>

<step number="4" name="Architecture audit" gate="true">

Dispatch `{{! subagent_name('product-tree', 'adr-auditor') !}}` with only the ADR path. The invoked `audit-adr` discovers its governing node, committed changeset, and implementation-language partitions, then composes each applicable `audit-{lang}-architecture` concern inside its isolated agent session. Read its verdict under `<gate_verdicts>`.

When the scope is cross-node (see `<scope_detection>`), enumerate the ADRs governing every affected implementation surface across the whole changeset and dispatch each ADR path separately. This gate passes only when every required ADR audit approves.

Before invoking the audit, apply `<stabilized_diff_rule>` and `<verification_checkpoint>`; carry its verdict forward under `<result_carryover>`.

**Run sealed `rejected` -> repair the defect class under `<repair_routing>` -> re-dispatch this step within the gate cap `<review_gates>` states.** The step passes only on a run sealed `approved`; a second counted rejection stops the flow.

</step>

<step number="5" name="Establish evidence">

Use skill `product-tree:verify` for the target node. It selects each assertion's verification type and routes selected test work through `/test` to the detected language specialist. It routes eval work through `/eval` when that capability is installed and records pathless audit requirements without producing their verdict.

Establish every selected path-bearing evidence definition before implementation. When `/verify` selects test, the linked tests exist before implementation. When it selects evaluate, the eval definition, cases, prompt, and producer contract exist before implementation. A pathless audit selection records the isolated-verifier requirement and creates no preimplementation artifact.

</step>

<step number="6" name="Confirm failing evidence">

Run the repository's touched-scope validation, and its test and eval commands over the evidence Step 5 created or changed. Validation passes, every other test and eval passes, and each new or changed test or eval fails only because the implementation it verifies is absent — a missing module, symbol, command, or behavior.

A new or changed test or eval that passes here does not verify the absent behavior, and one that fails for any other cause — a syntax error, an import path the evidence itself gets wrong, a broken fixture — is defective evidence. Repair either through Step 5, then run this step again. Record each command, its exit code, and the failure each new or changed test or eval reports; Step 7 runs the same commands to passing.

This step dispatches no Verifier. An agentic gate dispatches only once deterministic verification passes on its subject, per `<verification_checkpoint>`, so the evidence audit runs at Step 8a, after implementation. A pathless audit requirement creates no artifact for this step; its isolated verifier produces the eventual verdict.

</step>

<step number="7" name="Implement">

Invoke the coding skill for the detected language.

Write implementation code, then run every applicable deterministic check selected in Step 5: selected tests pass and selected evals meet their declared completion threshold. Preserve each pathless audit requirement for its isolated verifier; never fabricate a test artifact for it.

</step>

<step number="7a" name="Simplify implementation">

For Go, Rust, or TypeScript, run the language's simplification skill selected in `<skill_map>` in this conversation after Step 7. A language that ships no simplification skill skips this step.

Before running it, use skill `product-tree:commit-changes` when needed and require a clean worktree. Record the full committed head. Supply only `HEAD`, or the explicit three-dot range used for the selected base, as its target. The language skill independently selects the changed implementation and its governing evidence.

Require the skill's JSON result with `status`, `reason`, `target`, `base`, `head`, `scope`, `changed_paths`, `changes`, `evidence`, `verification`, `blockers`, and `recovery`. Check the returned target and full head against the committed subject, inspect every retained edit and command result, and apply the result contract:

- `simplified`: inspect the retained patch for scope and behavior preservation. Complete any still-required deterministic checks, then checkpoint every resulting edit before Step 8. Preserve the successful command results against that exact content; do not repeat commands whose subject is unchanged.
- `unchanged`: require no retained edit and a reason explaining the empty scope or absence of a safe improvement, then continue.
- `blocked` or `failed`: preserve the complete prerequisite or verification diagnostic and recovery outcome; stop this node before Step 8. Repair the named prerequisite or implementation through its owning workflow. A new simplification run requires a repaired, verified, committed subject.

An absent or malformed result stops this node before Step 8 with the exact failure. A simplification result supplies no independent audit approval. Step 8 and every applicable evidence and review gate remain required. If later repair changes implementation, repeat Step 7a on the repaired committed subject before its final audits.

</step>

<step number="8" name="Code audit" gate="true">

Dispatch `{{! subagent_name('product-tree', 'implementation-auditor') !}}` with only
the committed scope selector: `HEAD` for the current branch, or an explicit
three-dot range for a selected base. The invoked skill discovers the repository,
governing nodes, verification context, and language partitions; the wrapper
supplies its own run-driver identity internally.

When the scope is cross-node (see `<scope_detection>`), point this audit at the **whole changeset**, not only the target node — Step 4 audits the committed scope while Step 8a fans out across every affected governed evidence node and type. Those audit lenses remain necessary but insufficient, so the distinct whole-diff review in Step 9 stays required for cross-cutting effects no single audit lens catches.

Before invoking the audit, apply `<stabilized_diff_rule>` and `<verification_checkpoint>`; carry its verdict forward under `<result_carryover>`.

Do not invoke the `audit-{lang}-{code|test|architecture}` concern skills directly from this workflow. Read the returned rendered projection: its `terminalStatus` is the Step 8 verdict — `approved` passes, `rejected` requires repair, and a missing projection or `BLOCKED` result blocks the gate. A command-failure `BLOCKED` result is complete only when it carries the run token or `not-started`, exact command, payload source, payload key, exit code, and stderr, including a failed preparation command. A missing-input diagnostic carries `runToken: not-started` and the exact missing selector or identity. A pre-run skill-load `BLOCKED` result is complete only when it carries run token `not-started`, required skill `product-tree:audit-implementation`, and the exact load or availability failure.

**Projection `terminalStatus: rejected` -> repair the defect class under `<repair_routing>`; complete `BLOCKED` diagnostic -> repair the named preparation, input, command, payload, installation, or skill-load boundary.** Verify and checkpoint the changed subject before a new audit. A failed launch or unusable result follows `<launch_contract>` immediately.

</step>

<step number="8a" name="Evidence-auditor gates" gate="true" condition="the change creates or modifies test or eval evidence">

Run `<evidence_auditor_gate>` whenever the stabilized diff creates or modifies a Test Assertion row, the test file its slug links, an imported test-infrastructure artifact, an Evaluate Assertion row, the eval rule or artifact its slug links, or a producer artifact for eval-backed evidence. The condition applies whether the change is node-local or cross-node.

Skip this step only when the diff changes no test or eval evidence surface named by `<evidence_auditor_gate>`.

</step>

<step number="9" name="Whole-changeset review" gate="true" condition="the change touches files or specs beyond the target node">

Skip this step only when the entire diff is confined to the target node's own directory — its spec, its `tests/`, and the implementation files that node governs. The moment the work touches anything else — a refactor, a move, a consolidation, a cross-cutting rename, a shared enabler, a sibling spec, or any file outside the target node — this step is REQUIRED before the flow may be declared complete.

Before invoking the review, confirm every applicable Step 8a evidence-auditor verdict is clean, then apply `<verification_checkpoint>`. The reviewer must see the same committed diff whose touched evidence artifacts passed their artifact-type evidence audits.

Dispatch `{{! subagent_name('product-tree', 'changes-reviewer') !}}` over the full committed changeset, passing only the raw scope token: `HEAD` for the current branch or an explicit committed range for a selected base. Never add a prose prompt, severity filter, or emphasis instruction. Collect the final message through the native result-collection capabilities and require it to be the raw review run token. A tool failure, terminal result without a final message, or non-token final message blocks Step 9 and follows `<launch_contract>`.

Render the returned token with `spx verification run render --verification-type review --scope-type changeset --scope <base-commit>..<head-commit> --run <token>`, where `<base-commit>` is the full commit `git rev-parse origin/<base>` prints and `<head-commit>` the full commit `git rev-parse HEAD` prints, the base and head the review read. Treat the rendered projection as the inspection view of the sealed verification run; the sealed run remains the only review result. Read the rendered terminal status, scope units, finding counts by disposition, and findings before deciding whether Step 9 converged. Carry the review forward as the bounded projection `<result_carryover>` defines.

The per-node gates in Steps 4, 8, and 8a inspect through distinct audit lenses; they do not see every cross-node effect — a stale reference a rename left in a sibling, dead code a move orphaned, or a spec a consolidation made false. The whole-diff review catches those effects.

Apply `<stabilized_diff_rule>` before invoking the review. Have every valid `blocking` finding in the rendered sealed projection repaired under `<repair_routing>`, with every instance the cited clause covers and nothing the clause does not require, and record each repair's clause and closing check per `<stabilized_diff_rule>`. Pass each new `debt` finding on text the changeset touches or invalidates up the chain of positions for its ruling as `/merging-standards` directs, with its entry key, and act on it only as the ruling directs; record a finding a ruling accepts once in the governing node's `ISSUES.md` under a heading that ends with its entry key as three code spans, per the accepted-finding paragraph of `/merging-standards` `<authority_gates>`; a `debt` finding counts as no rejection. Then verify and checkpoint the changed subject before reviewing it again within the gate cap `<review_gates>` states; a second counted rejection stops the flow. A missing or unusable raw token follows `<launch_contract>`. If rendering a valid token fails, preserve that token and report the render command and its exact error; never launch another reviewer to replace the recorded result. The gate remains blocked until the sealed result is readable, every valid `blocking` finding is resolved, and every `debt` finding on touched or invalidated text has a ruling acted on or carries the label `TRACKED`.

</step>

<step number="10" name="Merge" condition="the change is destined for the default branch">

Skip this step only when the user explicitly scoped the work to a proposal, analysis, review, or local-only change — then state that scope and stop. For every other change, the work is destined for the default branch, and the flow is NOT complete at Step 9.

Local readiness is not delivered value. A Step 8 projection with `terminalStatus: approved`, a converged Step 9 review, passing tests, a clean working tree, and a local commit ahead of base are progress. Delivered value is the change merged to the default branch on origin.

Use skill `product-tree:merge`. It selects the transport and drives the change to the default branch under its own authority gates — this flow neither re-implements the merge protocol nor re-decides those gates. The `/merge` lifecycle owns commit, push, integration review, and merge.

The flow is complete only when the change reaches the default branch on origin, or an explicit merge lifecycle gate blocks with no independent local action remaining. A clean working tree, a local commit, or a branch ahead of base is never the endpoint for default-branch work.

Claude tends to report the flow done the moment Step 9 converges and tests pass — while nothing has been committed, pushed, reviewed at integration time, or merged. That treatment of local readiness as completion is the exact failure this step exists to prevent.

</step>

</workflow>

<terminal_full_gate>

When the repository overlay, governing node, or merge lifecycle requires a full deterministic bundle, run the repository's declared full deterministic gate exactly once at the terminal verification point: after Steps 4, 8, applicable Step 8a evidence-auditor gates, and Step 9 have converged on the same clean committed head. Do not run that full gate before those agentic checks, inside an auditor, or concurrently with another heavy command.

If the full deterministic gate fails, fix the reported defect, run the focused touched-scope checks, create a new checkpoint commit, rerun every invalidated agentic gate, and only then run the declared full gate again. A successful full gate is invalidated by any subsequent source, test, spec, generated-output, or configuration change.

</terminal_full_gate>

<review_gates>

Steps 4, 8, and applicable Step 8a are blocking audit gates. Steps 4, 8, and 8a read their verdicts under `<gate_verdicts>`. Step 8 returns an `spx verification run` token, run file, and rendered projection whose `terminalStatus` is authoritative; a `BLOCKED` result must relay a complete diagnostic from the implementation-auditor contract as described in Step 8. Step 9 is a blocking whole-changeset review gate that runs whenever the change reaches beyond the target node. Step 10 is the terminal lifecycle boundary for default-branch work.

- Before starting Step 5: require Step 4's run to be sealed `approved`. If it is absent or differs, stop and invoke or repair Step 4.
- Before starting Step 7: require Step 6's record that validation and every other test and eval pass, and that each new or changed test or eval fails only because the implementation it verifies is absent. If the record is absent, run Step 6; if it differs, repair the evidence through Step 5 and run Step 6 again.
- Before considering implementation complete: inspect the Step 8 rendered projection. If `terminalStatus` is absent or differs from `approved`, stop — invoke or repair Step 8.
- Before Step 8 for Go, Rust, or TypeScript, require Step 7a's usable `simplified` or `unchanged` result for the implementation being verified, with every resulting edit inspected, verified, and committed.
- Before starting Step 9, the terminal full deterministic gate, Step 10, or completion: if the diff touches a test or eval evidence surface named by `<evidence_auditor_gate>`, require a clean Step 8a verdict over the exact committed diff and invoke or repair Step 8a when that verdict is absent. When the diff touches no named evidence surface, skip Step 8a.
- Before declaring the flow complete: if the change touches anything beyond the target node, require a raw Step 9 review run token from the native final result and its sealed projection rendered through `spx verification run render`. If no invocation has occurred, invoke Step 9. A failed invocation or unusable final result follows `<launch_contract>`; a blocked inspection preserves its token; valid `blocking` findings follow `<repair_routing>`, and a `debt` finding follows Step 9.
- Before using skill `product-tree:merge` when a full deterministic bundle is required: confirm the repository-declared full deterministic gate ran after every applicable agentic gate and against the current clean committed head. If any source, test, spec, generated-output, or configuration file changed afterward, rerun the invalidated agentic gates before running the declared full gate again.
- Before declaring the flow complete for default-branch work: confirm the change reached the default branch on origin through Step 10's `/merge`, or that the user scoped the work to a proposal, analysis, review, or local-only change, or that an explicit merge lifecycle gate blocks with no independent local action remaining. A clean working tree, a local commit, or a branch ahead of base does not satisfy this — invoke Step 10.

For a run sealed `rejected` or a complete `BLOCKED` diagnostic at Steps 4, 8, and 8a, or valid `blocking` findings at Step 9: repair the defect class under `<repair_routing>` and `<stabilized_diff_rule>`, bounded to the cited clause and recorded with its closing check, verify and checkpoint the changed subject, then audit that subject within the gate cap below. Use Step 8's complete blocked diagnostic to identify the failed command, payload, installation, or skill-load boundary. Launch failures, unusable results, and blocked inspection of a valid review token follow `<launch_contract>` and Step 9; they never enter this relaunch loop.

**Gate cap: each gate launches at most twice, counting real rejections.** A gate is one Verifier definition judging one subject: one ADR path at Step 4, one governed node and evidence type at Step 8a, the committed scope at Step 8, and the whole changeset at Step 9. The cap covers the Step 9 review as well as the audit gates.

- A rejection counts when at least one blocking finding, or a debt finding an audit raises, of a completed verdict — a run sealed `rejected` or a valid Step 9 `blocking` finding — sits on a line the changeset changed, or is caused by its edit, read from the diff against the base, and a complete `BLOCKED` diagnostic from an audit gate counts as a rejection with no finding to read. A Mechanical Repair adds no Verifier pass and no count. A `debt` finding the Step 9 review raises, a finding already filed in the owning node's `ISSUES.md`, a stale finding, a finding on untouched text, and a rejection whose run a recorded override names as the verdict it sets aside count for nothing; a launch that seals no run counts for nothing.
- A second counted rejection on the same gate, one no recorded override sets aside -> STOP the flow. Report through `{{! tool('ask_user') !}}` the gate, both verdicts, the outstanding findings, and the same-class sweep already performed. NEVER launch a gate a third time, and NEVER repeat a gate until it approves.
- The cap covers agentic gates only. A deterministic check that fails runs again after its repair outside the cap.

A failed launch or unusable result stops on its first occurrence under `<launch_contract>`.

</review_gates>

<rationale>
When something breaks or behaves unexpectedly, Claude's instinct is to write ad hoc code — a quick script, a throwaway snippet, a print-and-pray debugging session. That instinct is the symptom, not the fix. The problem surfaced because the tests were insufficient. The ad hoc code patches over one instance; a proper test catches every future instance too.

1. **Do not** write ad hoc code to "see what's happening."
2. **Do** write a test that reproduces the problem. Hitting this issue proves the test coverage has a gap.
3. **Then** fix the implementation until the test passes.

This is not slower. The ad hoc script takes the same effort as a test, but the script gets deleted and the test stays.

</rationale>

<failure_modes>

**Failure 1: Claude closed the flow at Step 9.** Claude reported the flow complete the moment the Step 8 audit passed, tests were green, and the Step 9 review converged — while nothing had been committed, pushed, reviewed at integration time, or merged. Signal: a "done" claim for default-branch work with a clean working tree or a local commit ahead of base and no merged PR. Avoid: for default-branch work the flow is incomplete until Step 10 reaches the default branch on origin; local readiness is progress, never delivered value.

**Failure 2: Claude patched the cited line instead of the defect class.** An audit gate or the Step 9 review cited one instance; Claude patched that line, re-ran the gate, and the same class reopened on the next iteration elsewhere. Signal: repeated rejected verdicts reopening the same rule, source contract, or evidence pattern. Avoid: per `<stabilized_diff_rule>`, treat each finding as defect-class evidence — route the repair under `<repair_routing>` so that every instance the cited clause covers is fixed and nothing it does not require, record the clause and the closing check, then run the gate once on the stabilized tree.

**Failure 3: Claude planned an evidence audit before implementation.** Claude wrote the tests at Step 5 and tried to audit them before Step 7, while they failed for want of the implementation. The dispatch could never proceed, because an agentic gate requires passing deterministic verification, and the flow stalled between two of its own rules. Signal: an evidence-auditor dispatch planned while new tests fail. Avoid: Step 6 confirms the failures deterministically, and Step 8a audits the evidence once Step 7 makes it pass.

</failure_modes>

<success_criteria>

- Every product-declared touched-scope deterministic command exits zero on the final committed subject.
- Each applicable architecture, test-evidence, eval-evidence, and implementation-audit run is sealed `approved` for the exact committed subject.
- Every repair of a finding was a Mechanical Repair or the work of a Fixer that received exactly the sealed run file and the fixed instruction.
- A cross-node changeset carries a raw Step 9 review run token whose sealed projection renders successfully, with every valid `blocking` finding repaired, every `debt` finding on touched or invalidated text ruled on or labeled `TRACKED`, including every instance its cited clause covers and nothing the clause does not require, and each repair's clause and closing check recorded in the next `VERIFICATION_DISPATCH_READY` record; unbacked findings are dropped.
- `git rev-parse HEAD` matches the final gate subject and `git status --porcelain` is empty.
- The requested delivery boundary has observable completion: default-branch work has reached the default branch on origin through `/merge`'s selected transport and every declared release action reports success or no-op; proposal, analysis, review, or local-only work reaches its explicitly selected boundary; an explicit lifecycle gate reports its blocking token only after no independent action remains.

</success_criteria>
