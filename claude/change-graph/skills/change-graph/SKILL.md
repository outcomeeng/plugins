---
name: change-graph
description: >-
  Manages Change records, Change Transitions, and Design Document pages and Committed bundles
  (`record`, `transition`, `design`). Use when form-checking, recording, or publishing a Change
  Draft, executing `claim`, `release`, `submit`, `decide`, `advance`, `lower`, `applied`, or
  `abandoned` transitions in the Change Store, or rendering, updating, pinning, and committing
  a Design Document.
---

# /change-graph

Load the active Role's rules and Context from `/product-graph context` using the move's named Query (`Refinement` or `Application`) before running any command below. Pass every multi-line text, JSON object, code span, quote, or shell metacharacter through a file in the harness scratch directory.

## Commands

| Command                              | Verb                   | Result                                                                                                               |
| ------------------------------------ | ---------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `/change-graph record check`         | `record check`         | Checks a Change Draft against form rules and returns structured findings                                             |
| `/change-graph record create`        | `record create`        | Records a new `Proposed`/`Submitted` Change through the declared Change Store                                        |
| `/change-graph record publish`       | `record publish`       | Publishes a metadata or body revision with stale-revision and base-guard checks                                      |
| `/change-graph transition claim`     | `transition claim`     | Claims a Change and posts its one-block YAML Transition comment                                                      |
| `/change-graph transition release`   | `transition release`   | Releases a Change with a Handoff and returns a `Submitted` Change to `Available`                                     |
| `/change-graph transition submit`    | `transition submit`    | Submits a Change for its Priority decision and posts its Transition comment                                          |
| `/change-graph transition advance`   | `transition advance`   | Raises Maturity while preserving Lifecycle and enforcing Priority, Parent, and audit gates                           |
| `/change-graph transition lower`     | `transition lower`     | Lowers Maturity with a required `reason` while preserving Lifecycle                                                  |
| `/change-graph transition applied`   | `transition applied`   | Closes a Changeset Leaf with `changeset` or a `none` Leaf with `audit_run` and no `changeset`                        |
| `/change-graph transition abandoned` | `transition abandoned` | Closes a Change `Abandoned`, clears holder, and posts its Transition comment                                         |
| `/change-graph transition decide`    | `transition decide`    | Sets `priority`, `primary_value`, `investment`, and `Available` on a `Submitted` Change without a Transition comment |
| `/change-graph design make`          | `design make`          | Renders the Design Document template with inlined tokens, publishes the live page, posts asks, and pins v1           |
| `/change-graph design change`        | `design change`        | Updates live `meta`, `sections`, and `issues` collections and resolves reviewer comments or asks                     |
| `/change-graph design pin`           | `design pin`           | Exports live collections to `<scratch>/data.json` and publishes a pinned page version                                |
| `/change-graph design commit`        | `design commit`        | Renders `design.md`, `index.md`, `log.md`, and offline `design.html` into `<node>/design/<slug>/`                    |

## Bundled Design Document assets

The `design` command group uses the assets shipped under this skill directory:

- `scripts/render_design.py`: renders `page` (`index.html` with tokens inlined) and `bundle` (`design.md`, `index.md`, `log.md`, `design.html`)
- `assets/design-document.html`: guided-stepper Design Document HTML template
- `assets/tokens.css`: design-system tokens inlined into `index.html` and offline `design.html`
- `assets/tokens.pin`: pinned upstream commit and git blob id for `assets/tokens.css`

## record check

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Run the form check on a Draft file.** Write the Change Draft as Markdown with YAML front matter (metadata keys and body) into `<scratch>/draft.md` and run (offline by default; pass `--check-store` to query the Change Store for Parent lookup and duplicate open Changes):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" check --root <repo-root> --draft <scratch>/draft.md [--published <scratch>/published.md] [--operator-instruction <text> | --operator-instruction-file <scratch>/instruction.txt] [--parent-rationale <text> | --parent-rationale-file <scratch>/rationale.txt] [--parent-output <text> | --parent-output-file <scratch>/parent-output.txt] [--check-store] [--allow-duplicate]
   ```

   - Result: JSON report listing zero findings on a valid Draft (plus matched Parent `ref`, `title`, and `output` or `duplicate_check_partial` when `--check-store` runs) or rule-named findings including `root-change-authorization`, `parent-match-rationale`, and `duplicate-open-change`.

## record create

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Record the new Change through the Change Store.** Write the Change Draft as Markdown with YAML front matter (all metadata keys including `design`, followed by the body) into `<scratch>/draft.md` and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" record --root <repo-root> --draft <scratch>/draft.md [--operator-instruction <text> | --operator-instruction-file <scratch>/instruction.txt] [--parent-rationale <text> | --parent-rationale-file <scratch>/rationale.txt] [--allow-duplicate]
   ```

   - Result: newly created Change record in the declared Change Store at `Proposed` / `Submitted` with `design` preserved (and matched Parent `ref`, `title`, and `output` for Children), or a refusal with zero store writes naming `root-change-authorization`, `parent-match-rationale`, or `duplicate-open-change`.

## record publish

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine` to load Role rules and the `Refinement` Query Context.
   - Result: Role rules and current Change Context loaded from `/product-graph context`.
2. **Publish the revision against the expected revision token.** Write the updated Markdown Change Draft (YAML front matter and body) into `<scratch>/draft.md` when editing body or metadata, or pass `--design <url>` / `--clear-design` for a `design`-only write, and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/record.py" publish --root <repo-root> --ref <change-ref> --expected-revision <revision> [--draft <scratch>/draft.md] [--design <url>] [--clear-design]
   ```

   - Result: updated Change record with stale-revision and Sliced-base guards enforced, preserving `base` on metadata-only or `design`-only writes.

## transition claim

1. **Load Context for the holder's Role.** Invoke `/product-graph context` for the active move (`Refinement` or `Application` Query).
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Claim the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" claim --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --machine <machine> --worktree <worktree> --scratch-dir <scratch>
   ```

   - Result: holder set on the Change, one fenced YAML Transition comment posted, and `design` plus all metadata keys preserved; a claim of a Change another holder holds is refused with `held_change`, and of a Change that is not `Available` with `not_available`.

## transition release

1. **Load Context and write the Handoff payload.** Invoke `/product-graph context` for the active move, and write the Handoff JSON (`branch`, `head`, `next`, `location`, optional `completed`, `blockers`, `hazards`, with no Operator quotes or transcript excerpts) to `<scratch>/handoff.json`.
   - Result: Handoff payload staged in `<scratch>/handoff.json`.
2. **Release the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" release --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --handoff-file <scratch>/handoff.json --scratch-dir <scratch>
   ```

   - Result: holder cleared, `Submitted` Change returned to `Available`, one fenced YAML Transition comment posted carrying `handoff`, and `design` preserved; a caller that is not the holder (another Position, or another session where the holder names no Position) is refused with `not_holder`.

## transition submit

1. **Load Refinement Context.** Invoke `/product-graph context role <director|maintainer|contributor> refine`.
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Submit the Change.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" submit --repo <repo-root> --ref <change-ref> --harness <harness> --session <session-id> --position <position> --scratch-dir <scratch>
   ```

   - Result: Lifecycle set to `Submitted` with Maturity and `design` preserved and one fenced YAML Transition comment posted; a caller that is not the holder is refused with `not_holder`.

## transition advance

1. **Load Context and verify gate inputs.** Invoke `/product-graph context` for the active move and confirm the target Maturity (`Framed`, `Sliced`, or `Applicable`) and any required sealed `audit_run` token.
   - Result: gate inputs confirmed before invoking the store write.
2. **Advance Maturity.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" advance --repo <repo-root> --ref <change-ref> --to <maturity> --harness <harness> --session <session-id> [--audit-run <run-token>] --scratch-dir <scratch>
   ```

   - Result: Maturity raised while Lifecycle and `design` remain unchanged, refusing `Framed` without Priority/Primary Value/Investment, `Applicable` on a Parent (Children read through one Parent-scoped query, refusing a partial read with `partial_read`), or `Sliced` to `Applicable` without an `audit_run` that `spx verification run list --change <change-ref>` lists sealed, `approved` and with 0 findings (`audit_not_approved`).

## transition lower

1. **Load Context and write the reason payload.** Invoke `/product-graph context` for the active move and write the non-empty `reason` (with no Operator words or transcript excerpts) to `<scratch>/reason.txt`.
   - Result: reason staged in `<scratch>/reason.txt`.
2. **Lower Maturity.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" lower --repo <repo-root> --ref <change-ref> --to <maturity> --reason-file <scratch>/reason.txt --harness <harness> --session <session-id> --scratch-dir <scratch>
   ```

   - Result: Maturity lowered while Lifecycle, holder and `design` remain unchanged and one fenced YAML Transition comment posted carrying `reason`; where the lowering does not keep the Claim, release the Change with a Handoff next.

## transition applied

1. **Load Application Context and confirm close evidence.** Invoke `/product-graph context role applier apply` and confirm either `--changeset <merge-ref>` naming exactly one 40-hex merge commit that stands on the head of `origin`'s default branch (for a Changeset Leaf) or `--audit-run <run-token> --default-branch-head <sha> --audited-revision <rev>` with no `--changeset` (for a `none`-Declarations Leaf).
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

   - Result: Lifecycle set to `Abandoned`, holder cleared, `design` preserved, and one fenced YAML Transition comment posted.

## transition decide

1. **Load Context.** Invoke `/product-graph context` for the active move.
   - Result: Role rules and Context loaded from `/product-graph context`.
2. **Write the Priority decision without a Transition comment.** Run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/transitions.py" decide --repo <repo-root> --ref <change-ref> --priority <priority> --primary-value <value> --investment <investment> --scratch-dir <scratch>
   ```

   - Result: `priority`, `primary_value`, `investment`, and Lifecycle `Available` set on a `Submitted` Change without posting a Transition comment while keeping `base` and `design` unchanged (refusing on any non-`Submitted` Change).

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
