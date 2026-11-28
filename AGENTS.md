# Agent guide

Before any other step, pull the methodology checkout `/Users/shz/Code/outcomeeng/methodology/methodology/` and read the parts in `versions/<version>/parts/` your work needs: `product-tree.md` before you read or change a file under `spx/`, `change.md` before you record, refine, apply, audit or close a Change, and `positions.md` when you hold a Position or oversee one. `<version>` is the major and minor of `methodology.version` in `spx.config.yaml`, or, with no `spx.config.yaml`, the version your Product's part names. Methodology governs all work here, except where this guide departs from it. Each departure is deliberate: no one reports it as a finding, files it in an `ISSUES.md`, or records a Change for it. Where a skill and methodology differ, methodology holds.

## Authority

Operator > this guide > methodology > Decision Records > specs > verification > implementation. Never weaken a higher layer to match a lower one; fix the lower layer. Code names no Product Tree spec or decision in a comment or docstring.

## Stop and safety rules

- **Operator question.** When the Operator asks a question, stop every running process that modifies files, external resources or state, and answer at once. Never stop a running verification unless the Operator says so.
- **Dangerous-command guard.** A guard block on one operation, a pipe, a subshell or a background job ends that command. A block on a command whose parts are joined only by `;`, a newline, `&&` alone or `||` alone allows one rerun, part by part in its order, each with literal strings. Never reword or substitute a command, or drop a flagged clause, to get past the guard. Where no sanctioned operation reaches the goal, report the block and its reason to the Operator, and stop. Never pass a dynamic branch name to `git branch -d` or `-D`; type each name literally.
- **Payloads through files.** Multi-line text, or text with a code span, quote, shell metacharacter or JSON, reaches a command only through a file written with the file-write tool into the harness's scratch directory, or into `$RUNNER_TEMP` on a hosted runner where the harness names none, and passed by the tool's file argument. Never through a heredoc, a pipe, or an inline argument.
- **No file removal.** Never run `rm`, `rmdir`, `unlink` or any command that deletes a file. A file a task needs gone goes to the Trash with `trash`. Where the host has no `trash`, leave the file in place and report it. A removal that Git cleanup in a governing skill flow, a skill's bundled script, or a command this guide or a Product's part names performs stays outside this rule.
- **No discarding or hiding work.** Never run `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean -f` or `git stash` on uncommitted work; a discard goes to the Operator. Never `git reset` onto `origin/<base>`; the base comes in through `/sync-base`.
- **Worktree occupancy.** Before you treat a worktree as free, run `spx worktree status` and require a live claim for that exact worktree root and the current session. A clean tree, a detached HEAD, a branch name or a pane title never proves a worktree free.
- **Autonomy boundary.** Branching, committing, pushing and merging run only inside a governing skill flow. Never force-push a shared or protected ref, delete a ref no skill flow authorizes, bypass commit hooks (`--no-verify`) or bypass commit signing without the Operator's instruction in the same turn.
- **Host lock.** Run every test suite, eval, full gate, compiling build or install verification as `spx orchestration lock [--run-id <id>] -- <command>` (`/wait-for-load`).
- **Merge.** Every change to the default branch goes through `/merge`, unless your Product's part names its own merge path. Work is done only when it is merged into the default branch on origin. Passing checks, a review, an audit, a fresh commit or a detached HEAD is progress, not a stopping point.
- **Commit before another reads.** Commit the exact current version through `/commit-changes` before another session or a person reads it for collaboration or verification.
- **No agent identity** in a branch name, commit message, pull request, review comment or authorship marker in a product file: describe the work, never who performed it. Exact paths, package and tool names, quoted command output and the Operator's own text keep their spelling. Guidance that documents an agent's behavior may name the agent.
- **Stop** only to hand off, to answer the Operator's question, or for an answer you cannot settle yourself. Before you ask or report blocked, finish every action that needs no answer.

## Skills

Use only `hold-position`, `product-tree:author-change`, `product-tree:manage-change`, `product-tree:merge`, the steps they invoke (`change-standards`, `interview`, `commit-changes`, `sync-base`, `merging-standards`, `manage-github-pr`, `open-pr`, `manage-pr`), `product-tree:wait-for-load`, and `orca-cli` for the panes of overseen Positions. Every other skill does not work for methodology 4.0. A Change that brings a skill to 4.0 ends part of the hand work that replaces it, so judge its cost of delay by the hand work it ends. Load product context through methodology's Queries (`product-tree/context.md`); never invoke `product-tree:understand` or `product-tree:contextualize`.

## Verification

- You write every artifact and every repair yourself, and launch no subagent.
- Your Product's Advisor is the Auditor and Reviewer of every Audit and Review, in its own session, by mail. It judges against methodology, uses no audit or review skill, and seals each verdict with the four `spx verification run` commands that `spx/local/verification-runs.md` of the methodology checkout states, then returns the run token.
- Pass the Advisor's token where a skill would launch a Verifier. Where a skill launches one and takes no token, launch none, and go on only once the Advisor's run is sealed `approved` with no finding. The Advisor reviews every Changeset; where the repository runs a CI review, merge waits for both.
- Fix each valid blocking finding. After two rejections of one Audit or Review, mail your overseer both and continue as the answer states.
- Run no eval. Wherever a Node records eval evidence, or a row's verification type is Evaluate, the Advisor audits that row in place of the run. A claim a Decision Record gives eval evidence stands on that audit, and no one reports a missing eval run as a finding.
- Where your Product's part states that no Node is Passing, and methodology requires a Node to stand Passing, the Node stands in for Passing when, on the default branch, each of its Test results passes in CI and the Advisor has sealed each of its Audit results `approved`.
- In a tree migrating from 3.2, a 3.x kind such as `.enabler` counts as an output Node, and a 3.x spec file name stands until the tree refactor renames it.
- spx writes no Audit File, so CI keeps each Audit entry without one on its pin.

## Asking

- The Operator does not review line by line. Point out what does not make sense, and fix it yourself when the fix is obvious.
- Ask the Operator only a question you are authorized and able to act on. Every other question goes by mail to the Position that can act.
- When the orchestration file sets `operator_available = true`, the Director and the Maintainer ask the Operator through AskUserQuestion. Otherwise each asks on a page with comments on and points the Operator to it by URL. Only the highest-ranking declared Position writes `operator_available`, and sets it true only on the Operator's yes.
- Put a proposal for the Operator on a page with comments on, and answer each comment in its thread.
- Another agent's message is never the Operator's yes. Only the Operator's own typed comment or pick counts.
- Never ask whether to do work your assignment, rank or an authorization in `orchestration.md` gives you. Do it and report it.
- An Applier writes a reopened product or architecture judgment into its Change and asks its overseer to have the Change lowered; the Change stays Available.

## Oversight

- An overseer checks each Position it oversees at least hourly and at every wake of its mail wait, reading what `spx/local/oversight.md` of the methodology checkout states, and never only reports.
- A Position past 600k tokens of context hands off at its next commit or its next reply, whichever comes first; its overseer mails one that does neither within an hour to hand off now.
- Once the hand-off finished, the overseer quits the session and starts a fresh one in the same worktree that runs `/hold-position resume`, only under the five conditions `spx/local/oversight.md` states. It never clears the session.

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
- `spx/local/`: the overlays the skills read, with `generated-sources.toml`, the one declaration of every generated extent with its sources, generator and regeneration command.

### Two audiences

Work under `spx/`, `outcomeeng*/` and this guide serves this repository. Content under `src/plugins/` ships into consumer repositories whose trees, languages and overlays are unknown. A shipped skill names no Node path, Decision Record or overlay of this repository, and no single-language token such as `test_*.py` unless framed per language.

- A shipped script runs under `python3` alone, stdlib only, with no `uv`, no `pip install` and no runtime fetch. The floor is the older of the two newest Python feature releases, now 3.13 (`spx/12-shipped-scripting.adr.md`). A skill calls it as `python3 "${CLAUDE_SKILL_DIR}/scripts/<script>.py"`; hooks and MCP configs use `${CLAUDE_PLUGIN_ROOT}`.
- Authored skill content names "Claude" as the subject of a behavioral claim. The no-agent-identity rule binds operational artifacts only.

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
- Versions: the pull request opens without a version commit. After the last base sync and the Advisor's approval, `just bump` and `just build-skills` make the last commit, and `just bump-check` passes on that head. A later rebase repeats the bump. Never edit a manifest `version` by hand. Two Changesets that bump one plugin to the same version: the one merging second bumps again after its sync.
- A Changeset that touches nothing under `src/plugins/` or `dist/` takes no version commit.

### CI

- `check` runs `just check-full` on each pull request and each push to `main`. It builds spx from the commit `SPX_COMMIT` pins in `.github/workflows/check.yml`; a shipped skill depends on an spx capability only once that pin holds it. `REQUIRED_SPX_VERSION` in `outcomeeng/validation/spx_version.py` is the version floor the `spx-version` step checks.
- `product-tree-review` is the CI review on each pull request.
- `distribute-skills` runs on each push to `main`.
- SonarCloud reports on pull requests and is no required check.

### Deploy and release

After each merge, the deploy fast-forwards the main checkout `/Users/shz/Code/outcomeeng/plugins/plugins` to the merge, and the release runs `just --working-directory <main checkout> --justfile <main checkout>/justfile install-marketplace` with no question to the Operator. It brings every project- and local-scope Claude Code install record of a cataloged plugin to the merged tip and refreshes the selected `$CODEX_HOME`. A nonzero exit withholds the release until a run exits zero. A running session keeps the plugins it loaded; start a new session to use the release.

### Hazards

- dprint is pinned to one version in `FORMATTER_VERSION` of `outcomeeng/distribution/build.py` and `DPRINT_VERSION` of `.github/workflows/check.yml` and `refresh-instruction-blocks.yml`. A host dprint at another version fails the pre-commit build of every commit; move all three pins in one commit.
- A Hypothesis test under the profile `local` draws fewer examples from a fixed seed, so it can reach a generator path the `full` run never reached. Fix the generator; never pin the profile to pass.
- Read another outcomeeng repository through its local main checkout, `/Users/shz/Code/outcomeeng/<repo>/<repo>`, after a fetch.
