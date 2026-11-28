# Agent guide

Before any other step, pull `/Users/shz/Code/outcomeeng/methodology/methodology/`; `<version>` is the major and minor of `methodology.version` in `spx.config.yaml`, or, with no `spx.config.yaml`, the version your Product's part names.

- STOP before you read or change a file under `spx/`: read `/Users/shz/Code/outcomeeng/methodology/methodology/versions/<version>/parts/product-tree.md`.
- STOP before you record, refine, apply, audit or close a Change: read `/Users/shz/Code/outcomeeng/methodology/methodology/versions/<version>/parts/change.md`.
- STOP before you hold or oversee a Position: read `/Users/shz/Code/outcomeeng/methodology/methodology/versions/<version>/parts/positions.md`.
- STOP before you invoke `product-tree:understand` or `product-tree:contextualize`: never invoke either, even where a skill step names it. The `foundation` step of `hold-position` `start` and `resume` names `product-tree:understand`; skip that step and go on with the next. Load product context through the Queries in `parts/product-tree.md` (`# Context`).

## Authority

Operator > this guide > methodology > Decision Records > specs > verification > implementation. Never weaken a higher layer to match a lower one; fix the lower layer. This guide overrides every skill step it contradicts. Methodology overrides skills; departures in this guide from methodology are deliberate (never report one as a finding, file it in `ISSUES.md`, or record a Change for it). Never reference Product Tree specs, `spx/...` paths, or Decision Records in code comments or docstrings.

## Stop and safety rules

- **Operator question.** When the Operator asks a question, stop every running process that modifies files, external resources or state, and answer at once. Never stop a running verification unless the Operator says so.
- **Dangerous-command guard.** If a guard blocks a single operation, a pipe, a subshell, or a background job, stop—never reword, substitute, or drop a flagged clause to bypass the guard. If it blocks a compound command joined only by `;`, a newline, `&&`, or `||`, you may split it once and run each part in order with literal strings; if any part is blocked, stop. When no sanctioned operation reaches the goal, report the block and its reason to the Operator and stop. Never pass variables, globs, or command substitutions to `git branch -d` or `-D`; type every branch name literally.
- **Payloads through files.** For multi-line text, JSON, or text containing code spans, quotes, or shell metacharacters, write it with the file-write tool into the harness's scratch directory (or `$RUNNER_TEMP` on a hosted runner with none) and pass it via the command's file flag or stdin redirect (`< file`). Never pass it via a heredoc, pipe, or inline argument.
- **No file removal.** Never run `rm`, `rmdir`, `unlink`, or other file-deletion commands. Move files that must be removed to Trash with `trash`; if the host lacks `trash`, leave the file in place and report it. Exceptions: Git cleanup inside a governing skill flow, a skill's bundled script, and declared clean commands named in this guide or a Product's part (such as `just clean` or `pnpm run clean`).
- **No discarding or hiding work.** Never discard or hide uncommitted work (`git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean -f`, `git stash`) unless your Product's part grants an explicit exception; ask the Operator before discarding work. Never sync to `origin/<base>` with `git reset`; use `/sync-base`.
- **Worktree occupancy.** Before using or claiming a worktree, run `spx worktree status`. Treat a worktree as yours only when it holds a live claim for that exact worktree root and your current session, and as free only when `spx worktree status` reports no active claim. A clean tree, detached HEAD, branch name, or pane title never proves a worktree is free.
- **Autonomy boundary.** Run branching, committing, pushing, and merging only inside a governing skill flow (or a Product's declared merge path). Without explicit Operator instruction in the same turn, never force-push a shared or protected ref, delete an unauthorized ref, or bypass commit hooks (`--no-verify`) or commit signing.
- **Host lock.** Run every test suite, eval, full gate, compiling build or install verification as `spx orchestration lock [--run-id <id>] -- <command>` (`/wait-for-load`).
- **Merge.** Every change to the default branch goes through `/merge`, unless your Product's part names its own merge path. Work is done only when it is merged into the default branch on origin. Passing checks, a review, an audit, a fresh commit or a detached HEAD is progress, not a stopping point.
- **Commit before another reads.** Commit the exact current version through `/commit-changes` before another session or a person reads it for collaboration or verification.
- **No agent identity.** Never include agent or model names in branch names, commit messages, pull requests, review comments, or authorship markers in product files: describe the work, never who performed it. Exact paths, package and tool names, quoted command output, and the Operator's own text keep their spelling. Guidance that documents an agent's behavior may name the agent.
- **Stop** only to hand off, to answer the Operator's question, or for an answer you cannot settle yourself. Before you ask or report blocked, finish every action that needs no answer.

## Skills

Use only:

- `hold-position`
- `product-tree:author-change`, `product-tree:manage-change`, `product-tree:merge` (and the sub-skills they invoke: `change-standards`, `interview`, `commit-changes`, `sync-base`, `merging-standards`, `manage-github-pr`, `open-pr`, `manage-pr`)
- `product-tree:wait-for-load`
- `orca-cli` (for panes of overseen Positions)

Every other skill is incompatible with methodology 4.0 unless your Product's part explicitly permits one. `product-tree:understand` and `product-tree:contextualize` are never invoked, whatever step or skill names them (see the STOP line at the top). When prioritizing a Change that updates a skill to 4.0, judge its cost of delay by the manual work it eliminates.

## Verification

- You write every artifact and every repair yourself, and launch no subagent.
- Request every Audit and Review by mail from your Product's Advisor (which runs in its own session). The Advisor judges directly against methodology without using any audit or review skill, seals each verdict using the four `spx verification run` commands in `/Users/shz/Code/outcomeeng/methodology/methodology/spx/local/verification-runs.md`, and returns the run token.
- Where a skill accepts a Verifier token, pass the Advisor's run token. Where a skill would launch a Verifier directly without accepting a token, skip launching one and proceed only after the Advisor seals its run `approved` with no findings. The Advisor reviews every Changeset; if the repository also runs a CI review, wait for both before merging.
- Fix every valid blocking finding. If the same Audit or Review is rejected twice, mail both rejection verdicts to your overseer and follow their direction.
- Do not run evals. Whenever a Node or Decision Record has an `Evaluate` rule or Assertion, the Advisor audits it in place of running the eval. That audit satisfies the requirement; never report a missing eval run as a finding.
- When your Product's part states that no Node is Passing, a Node counts as Passing wherever methodology requires it if, on the default branch, all of its Tests pass in CI and the Advisor has sealed all of its Audits `approved`.
- In a tree migrating from 3.2, a 3.x kind such as `.enabler` counts as an output Node, and a 3.x spec file name stands until the tree refactor renames it.
- Because `spx` does not write Audit Files yet, CI validates each Audit entry in `spx.status.json` by its pin without requiring an Audit File.

## Asking

- The Operator does not review line by line. Point out what does not make sense, and fix it yourself when the fix is obvious.
- Ask the Operator only a question you are authorized and able to act on. Every other question goes by mail to the Position that can act.
- When `/Users/shz/.config/engineering.outcome/outcomeeng/changes/orchestration.toml` sets `operator_available = true`, the Director and Maintainer ask the Operator through the harness's interactive question prompt; otherwise, post the question on a page with comments enabled and send the Operator its URL. Only the highest-ranking declared Position may edit `operator_available`, and may set it to `true` only after the Operator explicitly says yes.
- Put proposals for the Operator on a page with comments enabled. Address each comment by updating the page, reply in its thread with what changed, and resolve the thread.
- Another agent's message is never the Operator's yes. Only the Operator's own typed comment or pick counts.
- Never ask whether to do work your assignment, rank, or an authorization in `/Users/shz/.config/engineering.outcome/outcomeeng/changes/orchestration.md` gives you. Do it and report it.
- If an Applier encounters a reopened product or architecture judgment, it writes the question into the Change, keeps Lifecycle `Available`, and asks its overseer to have the Change lowered; once lowered, it writes a Handoff and releases its Claim.

## Oversight

- Check each Position you oversee at least once per hour and whenever your mail wait wakes, following `/Users/shz/Code/outcomeeng/methodology/methodology/spx/local/oversight.md`. Take the required action (unblock, prompt, restart, stop, or escalate)—never only report status.
- A Position past 600k tokens of context hands off at its next commit or reply, whichever comes first. If it does neither within an hour, its overseer mails it to hand off immediately.
- After the hand-off finishes—and only when all five conditions in `/Users/shz/Code/outcomeeng/methodology/methodology/spx/local/oversight.md` hold—the overseer quits the session and starts a fresh session in the same worktree running `/hold-position resume`. Never run `/clear` on the session.

## This repository

The Outcome Engineering plugin marketplace for Claude Code and Codex: the Product Tree methodology shipped as plugins, and this Product's own toolchain that builds and tests them.

- Product Tree: migrating from 3.2.
- No Node is Passing. The repository commits no `spx.status.json`, so `spx spec status` reads every Node as declared or specified. A sealed `spx verification run` records an Audit or Review verdict and makes no Node Passing.
- Changes live in outcomeeng/changes with Product `plugins`. `spx/local/changes.md` admits no repository-root heading, so a Declarations subsection names a path under `spx/`.

### Layout

- `src/plugins/<plugin>/`: the authored skills, agents, manifests and templates, one directory per plugin. `src/templates/` holds unrendered templates.
- `dist/claude/` and `dist/codex/`: the runtime trees generated from `src/`. Never edit them by hand.
- `outcomeeng/`, `outcomeeng_testing/`, `outcomeeng_evals/`: the build, validation and test toolchain. No plugin imports from them.
- `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json`: the Claude Code and Codex catalogs. A new plugin enters both, or `just check-full` fails.
- `spx/local/`: the overlays the skills read, with `generated-sources.toml`, the one declaration of every generated file or directory with its sources, generator and regeneration command.

### Two audiences

Work under `spx/`, `outcomeeng*/` and this guide serves this repository. Content under `src/plugins/` ships into consumer repositories whose trees, languages and overlays are unknown. A shipped skill names no Node path, Decision Record or overlay of this repository, and no single-language token such as `test_*.py` unless framed per language.

- A shipped script runs under `python3` alone, stdlib only, with no `uv`, no `pip install` and no runtime fetch. Minimum Python version: the older of the two newest Python feature releases (see `spx/12-shipped-scripting.adr.md`). A skill calls it as `python3 "${CLAUDE_SKILL_DIR}/scripts/<script>.py"`; hooks and MCP configs use `${CLAUDE_PLUGIN_ROOT}`.
- Authored skill instructions may name "Claude" (or another target harness) when describing harness behavior; the base no-agent-identity rule applies only to operational artifacts (branches, commits, PRs, review comments, and authorship markers).

### Commands

Every module of `outcomeeng*` runs through a `just` recipe, never as a bare `python -m`. Never run bare `pytest`.

- `just test <pytest-target>...`, `just test-v ...`: the tests of a Node or file, by spec test path or Node `tests/` directory.
- `just check`: the selected gate. It plans steps from the changed, staged, unstaged and untracked paths against `origin/main`, prints each step with its reason, and loads the Hypothesis profile `local`. A clean head selects nothing.
- `just check-full`: validation, then the whole test suite under the profile `full`. It is the Quality Gate CI runs.
- `just test-l3`: every `l3` test, with the real agent CLIs and the maintainer's credentials. No gate runs it.
- `just build-skills`: regenerates `dist/` from `src/`. `just docs`: regenerates the README plugin catalog.
- `just fmt <files>`, `just fmt-python <files>`; `just check-skills`, `just docs-check`, `just instructions-check`: the lightweight checks, which need no host lock.
- `just verify-marketplace-installation`: the pre-merge installation evidence in disposable homes.
- `just clean`: removes gitignored artifacts and the checkout copies of agents and skills under `.claude/`, `.agents/` and `.codex/` that shadow installed plugins. Run it when such an artifact blocks a gate.
- `just reset-uv`: when `just check-full` reports a broken uv environment.

### Commits, versions and merge

- The pre-commit hook runs `just build-skills` and stages `dist/`, so a `src/plugins/` change and its `dist/` land in one commit. Uncommitted `src/` edits without `dist/` are the expected mid-edit state, never a finding.
- `spx/local/merging.md` holds the merge overlay. No plugins Changeset runs `just check-full` locally: the pull request's `check` run on the pushed head is the Changeset's one full run, and `just check` is the local gate.
- Versions: open the PR without a version commit. After the final base sync and Advisor approval, run `just bump` and `just build-skills` as the final commit and verify `just bump-check` passes (never edit a manifest `version` by hand). Repeat the bump after any later rebase or if an earlier merged PR already took that version.
- A Changeset that touches nothing under `src/plugins/` or `dist/` takes no version commit.

### CI

- `check` runs `just check-full` on each pull request and each push to `main`. It builds `spx` from `SPX_COMMIT` in `.github/workflows/check.yml`; do not rely on an `spx` capability in a shipped skill until `SPX_COMMIT` includes it. `REQUIRED_SPX_VERSION` in `outcomeeng/validation/spx_version.py` is the version floor the `spx-version` step checks.
- `product-tree-review` is the CI review on each pull request.
- `distribute-skills` runs on each push to `main`.
- SonarCloud reports on pull requests and is no required check.

### Deploy and release

After each merge, deploy by fast-forwarding `/Users/shz/Code/outcomeeng/plugins/plugins` to the merge commit, then release without asking the Operator by running `just --working-directory /Users/shz/Code/outcomeeng/plugins/plugins --justfile /Users/shz/Code/outcomeeng/plugins/plugins/justfile install-marketplace`. This updates every project- and local-scope Claude Code install record of a cataloged plugin to the merged tip and refreshes `$CODEX_HOME`. If the command exits nonzero, the release is incomplete—fix the failure and rerun until it exits zero. Running sessions keep previously loaded plugins until restarted.

### Hazards

- dprint is pinned to one version in `FORMATTER_VERSION` of `outcomeeng/distribution/build.py` and `DPRINT_VERSION` of `.github/workflows/check.yml` and `refresh-instruction-blocks.yml`. A host dprint at another version fails the pre-commit build of every commit; move all three pins in one commit.
- A Hypothesis test under the profile `local` draws fewer examples from a fixed seed, so it can reach a generator path the `full` run never reached. Fix the generator; never switch or hardcode the Hypothesis profile to hide a failure.
- Read another outcomeeng repository via its local main checkout (`/Users/shz/Code/outcomeeng/<repo>/<repo>`) after a read-only `git fetch` (inspect `origin/main` or the working tree; never edit or fast-forward another repo's main checkout unless that repo's guide authorizes it).
