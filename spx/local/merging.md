# Marketplace Merge Rules

Loaded by `/merging-standards` `<repo_local_overlay>` and `/merge`. The product-specific values the merge skills read; the gates, transport selection, and protocols are injected by those skills.

## Deployment and release recognition

Never ask the operator whether to merge.

Deployment is declared as advancing the designated main checkout to the merged tip, governed by `DEPLOYMENT_READINESS` and detailed under `## Deploy`. It mutates local environment state — a checkout this repository's own later sessions resolve against — and nothing a consumer of the published plugins observes, which is the boundary [`spx/15-merging.pdr.md`](spx/15-merging.pdr.md) draws between the two phases. It reaches outside the assigned worktree and surfaces its own approval prompt.

Release is declared as persistent marketplace installation with the designated main checkout, fast-forwarded by `DEPLOY`, as its working directory, governed by `RELEASE_READINESS` and detailed under `## Release`.

## Canonical checkout safety

Run the released default diagnosis before the first merge mutation, without a manifest. `@outcomeeng/spx` 0.6.15 and newer select every registered diagnostic provider when neither a manifest nor a configured check set is supplied, so the default machine report includes `worktree-pool`; the plugin-shipped manifest remains the fully instrumented contract for the user-invoked `/diagnose` skill:

```bash
git rev-parse --show-toplevel
spx diagnose --format json
```

Inspect the JSON record whose `name` is `worktree-pool`; do not gate on the aggregate exit code or `overall`, because an independent check may degrade the aggregate. The preflight holds only when all of these predicates are true:

- the report is valid JSON and contains exactly one `worktree-pool` record;
- that record's `verdict` is `compliant`;
- `readings.mainCheckoutPath` is a non-empty absolute path;
- `readings.mainCheckoutBranchRead` is `true`;
- `readings.mainCheckoutBranch` equals `readings.defaultBranch`;
- the assigned worktree root from `git rev-parse --show-toplevel` differs from `readings.mainCheckoutPath`.

Stop before mutation and report the record verbatim when any predicate fails. A missing, detached, wrong-branch, or unreadable designated main checkout blocks the lifecycle, as does an assigned worktree that is itself the designated main checkout. The merge lifecycle never switches, detaches, or performs feature-branch cleanup in the designated main checkout.

After detach-based feature-worktree cleanup, run `spx diagnose --format json` again and require the same `worktree-pool` health predicates. At that point the assigned feature worktree may be detached, while the designated main checkout must remain readable and attached to the resolved default branch.

## Merge command

Use a merge commit, matching this product's `main` history style and the universal default:

```bash
gh pr merge <pr-number> --merge --delete-branch=false
```

`--delete-branch=false` is explicit because `gh`'s default for the omitted flag is unknowable across environments and its local-cleanup step fails in this multi-worktree checkout. Remote branch deletion remains a separate cleanup action after the post-cleanup diagnosis below passes.

## Post-merge feature-worktree cleanup

After the canonical-checkout preflight proves that the assigned worktree is a distinct feature worktree, detach that feature worktree onto the merged commit, repeat the complete diagnostic predicate set, and only then delete the remote feature branch:

```bash
git fetch origin main
git switch --detach origin/main
git rev-parse --show-toplevel
spx diagnose --format json
```

Stop and inspect the post-cleanup `worktree-pool` record and assigned-root output under the canonical checkout safety predicates. A failed check leaves the feature worktree detached and the remote branch intact for inspection. Only after every predicate passes, run:

```bash
git push origin --delete <branch>
```

## Deterministic verification commands

The touched-scope principle is `/merging-standards` `<local_deterministic_scope>`; these are this repository's commands per scope:

- Spec-only (specs, decisions, `ISSUES.md` files, Markdown): `spx validation markdown`, `just eval-links`, and `spx spec status --format json`.
- Skill/doc Markdown under `src/plugins/` or `dist/`: `just check-skills` and `just docs-check`.
- Implementation, test, validation-config, or broad changes: the focused node/package/module tests plus the narrow validation lane that covers the changed files, widening to the full surface, which the one local `just check` and CI's Quality Gate run below cover, for shared validation or test infrastructure, package-manager files, generated catalog output, distribution build machinery, or another escalation the governing node or risk evidence requires per `/merging-standards` `<local_deterministic_scope>`. Test infrastructure is shared when a test under more than one node, or `conftest.py`, imports it; a harness or generator imported only by the tests of the node whose changeset carries it is covered by that node's tests. Distribution build machinery is the generator the `dist/` relation in `spx/local/generated-sources.toml` names, `outcomeeng/distribution/`; regenerated `dist/` output that follows a `src/plugins/` edit belongs to the skill/doc Markdown lane above, with source-to-output parity established by the pre-commit `build-skills` run and the gate's `dist-diff` step. Generated catalog output is the marker-bounded plugin catalog section of `README.md`, the output of the README relation `spx/local/generated-sources.toml` declares; its sources are the ones that relation lists. The automatic `just check` selector runs every `l1` test file and the `l2` test files of each touched Node, and reuses each passing result whose recorded inputs read the same, as [`spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/32-level-selection.adr.md`](spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/32-level-selection.adr.md) declares; a changed first-party module touches the Nodes whose tests import it by the static import index [`spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/21-test-infrastructure-reach.adr.md`](spx/15-validation.enabler/65-gate.enabler/21-selected-gate.enabler/21-test-infrastructure-reach.adr.md) declares, and an artifact reached by path touches every Node that holds an `l2` test file.

Marketplace installation changes include `just verify-marketplace-installation` in the focused deterministic scope. This command runs the repository-installation node's pytest-discovered evidence other than the L3 tests in disposable homes, runs none of the node's `l3` files, and performs no persistent installation.

A plugins Changeset takes its deterministic results in this order:

1. Run the focused lane, then exactly the evidence Auditors and the review that the merge composition in `merging-standards` `<authority_gates>` selects for the changeset, to convergence — none for a changeset whose touched nodes are all `spec`-malleable — and make the last fix.
2. Make the version commit `## GitHub PR version finalization` states, where the changeset lies within the distribution boundary.
3. Run `just check` once, under `spx orchestration lock`, on that exact clean committed head. It selects the full surface itself where a changed path calls for one.
4. Push that head.
5. Take the pull request's Quality Gate run, the `check` job CI runs on the pushed head through `just check-full`, as the changeset's full run, which `MERGE_READINESS` reads among its required checks, in place of a local `just check-full`. No plugins Changeset runs `just check-full` locally.
6. Have the Plugins Advisor review that same head before the merge.

Any change after the local `just check` invalidates it, together with every Auditor and Reviewer verdict on the earlier head, and repeats the order from step 1. Never run `just check` inside a subagent, or concurrently with another heavy command.

## GitHub PR version finalization

The version commit follows the changeset's last fix and precedes its one local
`just check`, its push, and the Plugins Advisor's Review of the pushed head, so
the head CI's Quality Gate and that Review judge carries it. Apply this entry
once the content is final: every valid finding is fixed and no content change
is pending. Read the
`Plugin version policy` section in `spx/local/open-pr.md` for the distribution
boundary, segment selection, and recipe argument convention; this entry adds
the managing workflow's execution point without restating that policy.

Bind `version_base_ref` to the `remote_ref` returned by the completed
`/sync-base` invocation for the PR's selected base. Pass that same value as
the first positional argument to both `just bump` and `just bump-check`;
a stacked or retargeted PR uses its synchronized base, without falling back
to the recipes' `origin/main` default.

A changeset within the declared distribution boundary finalizes its version in
this order:

1. Require `/sync-base` to return `already_current` or `rebased` for the
   candidate head and selected PR base, then bind `version_base_ref` as above.
2. Run `just bump "$version_base_ref"`, supplying the explicit segment as
   the second positional argument when the referenced policy requires it.
   Then run `just build-skills`. When no files change, no version commit is
   created. The bump preserves manifests still ahead of the synchronized base
   and writes the next version from that base when it catches up or advances.
3. Compare the top version heading of each bumped plugin's `CHANGELOG.md` with
   the version `just bump` wrote. The content commits author that heading
   before any bump runs, and `just bump` never reads it, so a base that
   advanced or a changed segment leaves the two apart. Rewrite a differing
   heading only when the changeset authored it, which holds when the
   plugin's `CHANGELOG.md` at the candidate head holds more version headings
   than at `version_base_ref`, so the heading's text alone never decides;
   leave every other top heading unchanged. Rewrite it to the written version, leave the entry text as
   written, and run `just build-skills` again. Commit the manifests, the changed headings, and
   the generated output together through `/commit-changes`.
4. Run `just bump-check "$version_base_ref"` on the clean committed head; a
   nonzero exit blocks the push.
5. Run `just check` once, under `spx orchestration lock`, on that head, then
   push it under `/merging-standards` `<push_semantics>` and return to the
   check wait. The push fires the required checks and the CI review on the
   new head, and `MERGE_READINESS` reads that head.

The head the mutation-point guard reads carries the version commit as its last
commit, so the merged diff includes the bump. A version commit changes only
manifests, changelog headings, and generated output, so it re-runs no evidence
Auditor; the Plugins Advisor's Review of the pushed head judges it with the rest
of the changeset. Its local lane is the generated-output parity of step 2, the
heading comparison of step 3, the check of step 4, and the `just check` of
step 5. A rebase or
retarget after the version commit, or base advancement before the merge,
repeats steps 1 to 5 from the new base. If review changes the required
segment for an already-bumped plugin, restore only its source manifests to the
selected base's versions, then run `just bump "$version_base_ref"` with the
corrected second positional segment, rebuild, and commit. An explicit segment
alone does not override the skip for a plugin already ahead of the base.

Changes outside the referenced distribution boundary skip version writing. The
current-head CI review and checks decide merge readiness; the final merge
writes no version and merges the reviewed head.

### Version-only recovery pull request

A merged pull request that carried plugin content without its version commit
leaves the source manifests behind the changelog heading its content commits
authored. The owed version ships as a pull request whose changeset is the
version commit alone. Branch from the synchronized `origin/main`, and bind
`version_base_ref` to the base commit the merged pull request was compared
with, because against the current default branch the recipes find no changed
plugin content and write nothing. Run `just bump "$version_base_ref"`,
`just build-skills`, the heading comparison of step 3, and
`just bump-check "$version_base_ref"` on the clean committed head. The pull
request opens through `/open-pr` with the local review on its exact head, and
its CI review judges the version-only diff.

## Governance surfaces (base-sync review reuse)

A prior local review is reusable across a clean rebase only when the branch patch is unchanged **and** no base-delta path is a governance surface: `AGENTS.md`, `CLAUDE.md`, any `spx/local/*.md`, the bundled review prompt at `src/plugins/product-tree/skills/review-changes/references/review-prompt.md`, or any standards reference under `src/plugins/*/skills/*-standards/` or `src/plugins/*/skills/**/SKILL.md`.

## Mention-reviewer trigger phrase

`@product-tree` (configured in `.github/workflows/product-tree-review.yml` `trigger_phrase`; repository-variable override `PRODUCT_TREE_REVIEW_TRIGGER_PHRASE`).

## Deploy: advance the designated main checkout

The `DEPLOY` phase, governed by `DEPLOYMENT_READINESS`, runs after the merge and before `RELEASE`. Phase order is the merge skill's; this overlay declares only what each phase does, never when it runs relative to a transport's cleanup or closeout step.

The merge moved `origin/main` while `readings.mainCheckoutPath` stayed at the pre-merge commit, so every worktree and later context load resolving against the local `main` reads a stale commit until that one checkout moves. The canonical-checkout preflight above already resolved and health-checked it; occupancy is a separate reading, because a clean working tree never proves a checkout is free.

```bash
spx -C <main-checkout-path> worktree status --format json
git -C <main-checkout-path> status --porcelain
git -C <main-checkout-path> merge --ff-only origin/main
```

The global `-C` option is how every cross-checkout `spx` invocation in this repository selects its target, and `@outcomeeng/spx@0.6.15` — the pinned floor — answers `-C <path> worktree status --format json` with the free/running record this step reads. A positional path after `worktree status` is a different shape that no other call site uses and that no floor capability records; it belongs to no version this repository has established.

Advance only when `status` is `free` and `status --porcelain` prints nothing. A `running` status skips with `reason=held-by-live-session` naming the reported session; any porcelain output skips with `reason=uncommitted-work`, because a fast-forward would carry those changes onto a different commit. `--ff-only` advances the branch pointer only when the local branch is already an ancestor of the merged tip, so a checkout carrying its own unmerged commits fails the command and is reported with `reason=not-fast-forwardable`. Every skip leaves that checkout exactly as found and is a reported condition, never a reason to force, reset, stash, or check `main` out anywhere else.

The fast-forward writes outside the assigned worktree, so it surfaces its own approval prompt in a harness that enforces the working-directory boundary, and that prompt names the exact checkout being advanced. Never add a tool grant to suppress it.

Record the checkout's full path and its new full HEAD SHA, or the named skip reason, among the deploy facts the closeout carries.

## Release: refresh persistent plugin installation

The `RELEASE` phase, governed by `RELEASE_READINESS`, runs after `DEPLOY`. The operator authorizes the release standing, so it runs after every merge with no operator question. Run the refresh with the designated main checkout `DEPLOY` fast-forwarded as its working directory, without leaving the assigned worktree: Claude Code project scope is keyed by checkout path and a linked worktree holds no installed plugins, so a run from a linked worktree would bootstrap `product-tree` into that worktree's project scope and read the committed catalogs and generated definitions from a checkout that is not the merged tip's designated home; the machine-wide record refresh reaches every recorded checkout from either working directory, and the main checkout is the one whose bootstrap and catalog inputs the release means. The path is `readings.mainCheckoutPath` from the canonical checkout safety diagnosis above:

```bash
just --working-directory <main-checkout-path> --justfile <main-checkout-path>/justfile install-marketplace
```

The command inspects each agent's installed plugins of the marketplace the committed catalog names, bounds and orders them through the merged checkout's committed catalog, refreshes from the source the machine registry carries under that name, and refreshes exactly that set in the selected `CODEX_HOME`, bootstraps the main checkout's Claude Code project scope, and brings every project- or local-scope Claude Code install record of a cataloged plugin on the machine to the merged tip — the main checkout's own records through the native plugin update, every other such record by rewriting its `installed_plugins.json` entry, whether or not its directory still exists, with no command run in any other checkout, and a record of a plugin id the catalog renames by replacing its entry with the successor's entry at the same scope and project path; any other record outside project and local scope or outside the catalog is reported and left unchanged. The run exits nonzero when any such record is off the merged tip afterwards, and a nonzero exit withholds `RELEASE_READINESS`: the release is incomplete until a run exits zero. A cataloged plugin that no record of the invocation checkout names, that another project- or local-scope record names, and whose target version has no cache directory reaches the cache through one native install in a temporary project the run creates outside every checkout and removes on every exit path; the run drops that project's install record before its closing listing, so the main checkout's settings stay unchanged and the operator installs nothing by hand. The run never writes the plugin cache itself, and a failed fetch stops the run with a nonzero exit. Empty agent state receives only `product-tree` with a warning; nonempty state without `product-tree` withholds `RELEASE_READINESS` before mutation. It reconciles the selected plugins' generated Codex definitions into the selected `CODEX_HOME/agents/` registry under the marketplace ownership record: one current owned definition per authored agent of a selected plugin, stale owned definitions pruned only while their recorded digest matches, and every foreign or modified collision preserved and reported. A plugin-owned checkout definition whose invoked skills live in the selected home is a scope-split fault; byte-identical generated copies receive directed-removal guidance, changed or unrecognized copies require inspection, and either class stops the release before mutation. Preserve the structured first-failure diagnostic when the command fails. After a successful refresh, reload the harness plugin index or start a new session before judging role availability, because a running session retains its already-loaded registry.
