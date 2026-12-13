---
name: change-graph
description: >-
  Manages Change records, Change Transitions, and Design Document pages and Committed bundles
  (`record`, `transition`, `design`). Use when form-checking, recording, or publishing a Change
  Draft, executing `claim`, `release`, `submit`, `decide`, `advance`, `lower`, `lifecycle`, `applied`, or
  `abandoned` transitions in the Change Store, or rendering, updating, pinning, and committing
  a Design Document.
---

# /change-graph

Load the active Role's rules and Context from `/product-graph context` using the move's named Query (`Refinement` or `Application`) before running any command below. Pass every multi-line text, JSON object, code span, quote, or shell metacharacter through a file in the harness scratch directory.

## Commands

| Command                              | Verb                   | Result                                                                                                                                          |
| ------------------------------------ | ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| `/change-graph record check`         | `record check`         | Checks a Frame-form Change Draft (`Statement of Intent` + `Frame`, no file diffs or bindings) and returns findings                              |
| `/change-graph record create`        | `record create`        | Records a new `Proposed`/`Submitted` Frame-form Change through the declared Change Store                                                        |
| `/change-graph record publish`       | `record publish`       | Publishes a Frame-form body or metadata revision with stale-revision and base-guard checks                                                      |
| `/change-graph transition claim`     | `transition claim`     | Claims a Change (`Available` -> `Refining` below `Applicable`, `Applying` at `Applicable`, keeps `Verifying`) and posts comment                 |
| `/change-graph transition release`   | `transition release`   | Releases a Change with a Handoff, returning `Refining`, `Applying`, and `Submitted` to `Available` while keeping `Verifying`                    |
| `/change-graph transition submit`    | `transition submit`    | Submits a Change for its Priority decision and posts its Transition comment                                                                     |
| `/change-graph transition advance`   | `transition advance`   | Raises Maturity (`Refining` -> `Applying` at `Applicable`), binding `--reviewed`/`--audited` against `refine/<N>` (fallback `change/<N>`)       |
| `/change-graph transition lower`     | `transition lower`     | Lowers Maturity with `reason`, moving `Applying`/`Verifying` -> `Refining` and preserving `refine/<N>` (fallback `change/<N>`) on `Proposed`    |
| `/change-graph transition applied`   | `transition applied`   | Closes a Changeset Leaf with `changeset` or a `none` Leaf with `audit_run` and no `changeset`                                                   |
| `/change-graph transition abandoned` | `transition abandoned` | Closes a Change `Abandoned`, preserves `refine/<N>` (fallback `change/<N>`) under `refs/changes/<N>/kept/<k>`, clears holder, and posts comment |
| `/change-graph transition decide`    | `transition decide`    | Sets `priority`, `primary_value`, `investment`, and `Available` (unheld) or `Refining`/`Applying` (held) with no Transition comment             |
| `/change-graph transition lifecycle` | `transition lifecycle` | Moves an `Applicable` Change between `Applying` and `Verifying` without a Transition comment (`invalid_lifecycle_state` otherwise)              |
| `/change-graph design make`          | `design make`          | Renders the Design Document template with inlined tokens, publishes the live page, posts asks, and pins v1                                      |
| `/change-graph design change`        | `design change`        | Updates live `meta`, `sections`, and `issues` collections and resolves reviewer comments or asks                                                |
| `/change-graph design pin`           | `design pin`           | Exports live collections to `<scratch>/data.json` and publishes a pinned page version                                                           |
| `/change-graph design commit`        | `design commit`        | Renders `design.md`, `index.md`, `log.md`, and offline `design.html` into `<node>/design/<slug>/`                                               |

## Bundled Design Document assets

The `design` command group uses the assets shipped under this skill directory:

- `scripts/render_design.py`: renders `page` (`index.html` with tokens inlined) and `bundle` (`design.md`, `index.md`, `log.md`, `design.html`)
- `assets/design-document.html`: guided-stepper Design Document HTML template
- `assets/tokens.css`: design-system tokens inlined into `index.html` and offline `design.html`
- `assets/tokens.pin`: pinned upstream commit and git blob id for `assets/tokens.css`

## record check

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Run the form check on a Frame-form Draft file.** Write the Change Draft as Markdown with YAML front matter and a Frame-form body (`## Statement of Intent` plus, once Framed, `## Frame` holding only Node scope and `Infrastructure:` lines with no file diffs or bindings) into `<scratch>/draft.md` and run (offline by default; pass `--check-store` to query the Change Store for Parent lookup and duplicate open Changes):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" check --root <repo-root> --draft <scratch>/draft.md [--published <scratch>/published.md] [--operator-instruction <text> | --operator-instruction-file <scratch>/instruction.txt] [--parent-rationale <text> | --parent-rationale-file <scratch>/rationale.txt] [--parent-output <text> | --parent-output-file <scratch>/parent-output.txt] [--check-store] [--allow-duplicate] [--emergency-hotfix]
   ```

   - Result: JSON report listing zero findings on a valid Frame-form Draft (plus matched Parent `ref`, `title`, and `output` or `duplicate_check_partial` when `--check-store` runs) or rule-named findings including `root-change-authorization`, `parent-match-rationale`, `duplicate-open-change`, and `outcome-parent-required` (refusing `--emergency-hotfix` on a Child, unflagged `- Emergency hotfix:` markers on creation, or `## Frame` on a non-hotfix `parent: null` Draft).

## record create

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Record the new Frame-form Change through the Change Store.** Write the Frame-form Change Draft as Markdown with YAML front matter (all metadata keys including `design`, followed by `## Statement of Intent` with no file diffs or bindings) into `<scratch>/draft.md` and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" record --root <repo-root> --draft <scratch>/draft.md [--operator-instruction <text> | --operator-instruction-file <scratch>/instruction.txt] [--parent-rationale <text> | --parent-rationale-file <scratch>/rationale.txt] [--allow-duplicate] [--emergency-hotfix]
   ```

   - Result: newly created Change record in the declared Change Store at `Proposed` / `Submitted` with `design` preserved (injecting `- Emergency hotfix: <citation>` inside `## Statement of Intent` when `--emergency-hotfix` is paired with `--operator-instruction`, and never blocked by `active_root_outcomes_limit`), or a refusal with zero store writes naming `root-change-authorization`, `parent-match-rationale`, `duplicate-open-change`, or `outcome-parent-required`.

## record publish

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Publish the Frame-form revision against the expected revision token.** Write the updated Frame-form Markdown Change Draft (YAML front matter plus `## Statement of Intent` and `## Frame` holding no file diffs or bindings) into `<scratch>/draft.md` when editing body or metadata, or pass `--design <url>` / `--clear-design` for a `design`-only write, and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" publish --root <repo-root> --ref <change-ref> --expected-revision <revision> [--draft <scratch>/draft.md] [--design <url>] [--clear-design]
   ```

   - Result: updated Frame-form Change record with stale-revision, Sliced-base, and `outcome-parent-required` guards enforced on new-form body writes (refusing `## Frame` on a non-hotfix `parent: null` Change with zero store writes), preserving `base` on metadata-only or `design`-only writes.

## transition claim

1. **Load Context for the holder's Role.** Invoke `/product-graph context` for the active move (`Refinement` or `Application` Query).
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Claim the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" claim --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --machine <machine> --worktree <worktree> --scratch-dir <scratch>
   ```

   - Result: holder set on the Change, Lifecycle moved from `Available` to `Refining` below `Applicable` or `Applying` at `Applicable` while keeping `Verifying` (and keeping the current execution Lifecycle on a same-holder re-claim), one fenced YAML Transition comment posted, and `design` plus all metadata keys preserved; a claim of a Change another holder holds is refused with `held_change`, and of a `Submitted` Change with `not_available`.

## transition release

1. **Load Context and write the Handoff payload.** Invoke `/product-graph context` for the active move, and write the Handoff JSON (`branch`, `head`, `next`, `location`, optional `completed`, `blockers`, `hazards`, with no Operator quotes or transcript excerpts) to `<scratch>/handoff.json`.
   - Result: Handoff payload staged in `<scratch>/handoff.json`.
2. **Release the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" release --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --handoff-file <scratch>/handoff.json --scratch-dir <scratch>
   ```

   - Result: holder cleared, `Refining`, `Applying`, and `Submitted` Changes returned to `Available` while `Verifying` stays `Verifying`, one fenced YAML Transition comment posted carrying `handoff`, and `design` preserved; a caller that is not the holder (another Position, or another session where the holder names no Position) is refused with `not_holder`.

## transition submit

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine`.
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Submit the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" submit --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --scratch-dir <scratch>
   ```

   - Result: Lifecycle set to `Submitted` with Maturity and `design` preserved and one fenced YAML Transition comment posted; a caller that is not the holder is refused with `not_holder`.

## transition advance

1. **Load Context and verify gate inputs.** Invoke `/product-graph context` for the active move and confirm the target Maturity (`Framed`, `Sliced`, or `Applicable`), `--reviewed <sha>` for a Leaf advancing to `Sliced` (matching canonical `refine/<N>` — or latest re-cut `refine/<N>-<k>` — on `origin`, falling back on read during cutover to legacy `change/<N>` when `origin` holds no `refine/<N>` cut), and `--audited <sha>` alongside `--audit-run <run-token>` for a Leaf advancing to `Applicable`.
   - Result: gate inputs and truth-branch commit bindings confirmed before invoking the store write.
2. **Advance Maturity and push immutable ref bindings.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" advance --repo <repo-root> --ref <change-ref> --to <maturity> --harness <harness> --session <session-id> [--reviewed <sha>] [--audited <sha> --audit-run <run-token>] --scratch-dir <scratch>
   ```

   - Result: Maturity raised while `design` remains unchanged: advancing a held `Refining` Leaf to `Applicable` moves Lifecycle to `Applying` while an unheld `Available` Leaf stays `Available` (and advances below `Applicable` keep `Refining`); advancing a Leaf to `Sliced` verifies `--reviewed <sha>` against canonical `refine/<N>` (falling back during cutover to legacy `change/<N>` when `origin` holds no `refine/<N>` cut) on `origin` and pushes immutable `refs/changes/<N>/reviewed/<k>`; advancing a Leaf to `Applicable` verifies `--audit-run <run-token>` (`approved`, 0 findings via `spx verification run list --change <change-ref>`) and `--audited <sha>` against `refine/<N>` (or legacy `change/<N>` fallback) on `origin` and pushes immutable `refs/changes/<N>/audited/<k>`; refuses `Framed` without Priority/Primary Value/Investment, `Applicable` on a Parent (`parent_not_applicable`), or `Sliced`/`Applicable` on a non-hotfix bare root with zero Children (`outcome_parent_required`, while keeping `Proposed -> Framed` open so an Outcome Parent can enter `Framed` before slicing Children).

## transition lower

1. **Load Context and write the reason payload.** Invoke `/product-graph context` for the active move and write the non-empty `reason` (with no Operator words or transcript excerpts) to `<scratch>/reason.txt`.
   - Result: reason staged in `<scratch>/reason.txt`.
2. **Lower Maturity.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" lower --repo <repo-root> --ref <change-ref> --to <maturity> --reason-file <scratch>/reason.txt --harness <harness> --session <session-id> --scratch-dir <scratch>
   ```

   - Result: Maturity lowered while holder and `design` remain unchanged, moving `Applying` or `Verifying` back to `Refining` (while `Refining`, `Available`, and `Submitted` remain unchanged) and posting one fenced YAML Transition comment carrying `reason`; lowering to `Proposed` preserves canonical `refine/<N>` (falling back during cutover to legacy `change/<N>` when `origin` holds no `refine/<N>` cut) under immutable `refs/changes/<N>/kept/<k>` on `origin` when present and clears current reviewed/audited bindings. Where the lowering does not keep the Claim, release the Change with a Handoff next.

## transition applied

1. **Load Application Context and confirm close evidence.** Invoke `/product-graph context role applier apply` and confirm either `--changeset <merge-ref>` naming exactly one 40-hex merge commit that stands on the head of `origin`'s default branch (for a Changeset Leaf) or `--audit-run <run-token> --default-branch-head <sha> --audited-revision <rev>` with no `--changeset` (for a `none` Leaf).
   - Result: close evidence verified against the Change's type.
2. **Close the Change Applied.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" applied --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> [--changeset <merge-ref> | --audit-run <run-token> --default-branch-head <sha> --audited-revision <rev>] --scratch-dir <scratch>
   ```

   - Result: Lifecycle set to `Applied`, holder cleared, `design` preserved, and one fenced YAML Transition comment posted carrying `changeset` on a Changeset Leaf or `audit_run` alone on a `none` Leaf.

## transition abandoned

1. **Load Context.** Invoke `/product-graph context` for the active move.
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Close the Change Abandoned.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" abandoned --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --scratch-dir <scratch>
   ```

   - Result: preserves canonical `refine/<N>` (falling back during cutover to legacy `change/<N>` when `origin` holds no `refine/<N>` cut) under immutable `refs/changes/<N>/kept/<k>` on `origin` when present, sets Lifecycle to `Abandoned`, clears holder, preserves `design`, and posts one fenced YAML Transition comment.

## transition decide

1. **Load Context.** Invoke `/product-graph context` for the active move.
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Write the Priority decision without a Transition comment.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" decide --repo <repo-root> --ref <change-ref> --priority <priority> --primary-value <value> --investment <investment> [--shared-config <path>] [--org-config <path>] --scratch-dir <scratch>
   ```

   - Result: `priority`, `primary_value`, `investment`, and Lifecycle set on a `Submitted` Change without posting a Transition comment while keeping `base`, `design`, and holder unchanged — writing `Available` when unheld, `Refining` when held below `Applicable`, and `Applying` when held at `Applicable`; enforces per-Product `active_root_outcomes_limit` from layered `orchestration.toml` (default `5` when unset) on non-hotfix root Outcomes, refusing with `active_root_outcomes_limit_exceeded` at cap (or `invalid_orchestration_config` / `partial_read`) while exempting Children and single-PR emergency hotfixes, and refuses any non-`Submitted` Change with `not_submitted`.

## transition lifecycle

1. **Load Application Context.** Invoke `/product-graph context role applier apply`.
   - Result: Application Role rules and Context loaded from `/product-graph context`.
2. **Move the execution Lifecycle without a Transition comment.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" lifecycle --repo <repo-root> --ref <change-ref> --to <Verifying|Applying> --scratch-dir <scratch>
   ```

   - Result: moves an `Applicable` Change from `Applying` to `Verifying` or from `Verifying` back to `Applying` with 0 Transition comments while keeping `base`, `design`, and holder unchanged; refuses any non-`Applicable` Maturity or invalid source/target Lifecycle with `invalid_lifecycle_state` and 0 store writes.

## design make

1. **Render the live page from the bundled template and tokens.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/render_design.py" page --out <scratch>/index.html
   ```

   This reads `assets/design-document.html` and inlines `assets/tokens.css` (pinned by `assets/tokens.pin`).
   - Result: `<scratch>/index.html` written with `assets/tokens.css` inlined whole.
2. **Publish the private page and write live collections.** Reserve an upload for `<scratch>/index.html`, upload it, and publish with `entry: "index.html"`, `capabilities: { db: true }`, `dataWriters: "editors"`, and `comments: "signed-in"`. Write the `meta` (`doc` carrying `title`, `state`, `change`, `decider`, `author`, `objective`, `base`, and `log`), `sections` (`problem`, `goals`, `target-design`, `consequences`, `verification`), and `issues` (`issue-N` with `n`, `title`, `status`, `question`, two to six `options` holding `Rule`/`Example`/`What changes` rows, `recommended`, and `why`) collections so the first screen shows state, Change, objective, and every open issue's stepper.
   - Result: live Design Document page populated strictly through `meta`, `sections`, and `issues` collections.
3. **Post one ask per open issue and pin the initial version.** Post one ask per open issue with matching question, option order/labels, and recommendation, record `askThread` and `askUrl` on the issue document, pin v1 as `design pin` specifies, and pass the pinned URL to `record publish`.
   - Result: each open issue has one ask, v1 holds `data.json`, and the Change's `design` key names the pinned version.

## design change

1. **Update live collection documents.** Write each changed document in `meta`, `sections`, or `issues` while the Change remains open (never hand-editing HTML and never writing the Committed bundle early).
   - Result: live page reflects updated collections immediately.
2. **Maintain asks, comments, and resolutions.** Answer reviewer comments by updating the document, replying with what changed, and resolving the thread; replace asks whose options changed with `replaces` and updated `askThread`; resolve decided issues with `status: "resolved"`, `decision`, `decidedBy`, `decidedAt`, updated `meta.state`, and a `meta.log` entry.
   - Result: every open issue keeps one current ask and every resolved issue records its decision.

## design pin

1. **Export live collections to `<scratch>/data.json`.** List the `meta`, `sections`, and `issues` collections and write them as one JSON object `{ "meta": ..., "sections": ..., "issues": ... }` into `<scratch>/data.json`.
   - Result: `<scratch>/data.json` holds the full snapshot of the current Design Document state.
2. **Publish a pinned version.** Publish a new version of the page keeping `index.html` and adding `data.json` at every change of `meta.state`, and update the Change's `design` link with `record publish` (`design`-only write keeps `base`).
   - Result: immutable pinned page version holding `data.json` recorded on the Change.

## design commit

1. **Render the Committed bundle from the pinned `data.json`.** Save the pinned version's `data.json` into `<scratch>/data.json` and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/render_design.py" bundle --data <scratch>/data.json --out <node>/design/<slug>
   ```

   - Result: `<node>/design/<slug>/` holds `design.md`, `index.md`, `log.md`, and offline self-contained `design.html` loading zero network resources.
2. **Commit the bundle and pin `Committed` state.** Commit the four rendered files with the Changeset, set `meta.state` to `Committed`, and run `design pin`.
   - Result: Committed bundle stored in the repository and the live page pinned at `Committed`.
