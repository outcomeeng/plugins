---
name: skill
description: >-
  Authors and audits plugin skills under `src/plugins/` (`author`, `audit`). Use when creating,
  updating, or auditing a plugin skill directory, `SKILL.md` front matter or body, skill references,
  or skill-kind rubric compliance.
allowed-tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - Agent
  - Skill
  - Bash(git:*)
  - Bash(just:*)
  - Bash(spx:*)
  - Bash(python3:*)
arguments: command path
argument-hint: author <path> | audit <path>
---

# skill

The `/skill` skill starts the `author` and `audit` moves on a plugin skill under `src/plugins/`, composing `/product-graph context` for every Role rule and Query Context, `references/rubric.md` for skill-kind audit criteria, and `scripts/audit_run.py` for deterministic pre-gates, carry-forward checks, and file-scoped `spx verification run` sealing.

| Command                | Verb     | Result                                                                                                                                                                                                                                                |
| ---------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/skill author <path>` | `author` | Verifies settled `Verification` before writing, executes directly inside an already-launched Author/Fixer session or launches one Author/Fixer session standalone to write or repair a skill under `src/plugins/`, and commits before `/skill audit`. |
| `/skill audit <path>`  | `audit`  | Enforces clean-tree and deterministic pre-gates, checks carry-forward, and launches an isolated Verifier that judges the committed skill against `references/rubric.md` and seals an `spx verification run`.                                          |

## author

1. **Validate the source-root boundary.** Confirm `<path>` lies inside the source root `src/plugins/` and holds no `..` traversal; refuse any path outside `src/plugins/` before launching any session or writing any file.
   - Result: a validated target path under `src/plugins/`.
2. **Verify the settled `Verification` opening gate.** Confirm the governing Node holds settled `Verification` (including baseline-failing live Probe scenarios for skill edits) with no spec or Verification gap. If `Verification` is unsettled, lacks baseline-failing scenarios, or reveals a spec gap, stop immediately and return to Refinement without writing the skill or weakening specs or Verification.
   - Result: confirmed settled `Verification` with baseline-failing scenarios, or an immediate stop returning to Refinement with zero files modified.
3. **Execute directly when composed, or launch one Author session standalone.**
   - When already executing inside an Author (or Fixer) session launched by `/product-graph author implement` or `/product-graph author fix`, execute directly inside the current session without calling `/product-graph context launch` or spawning a nested `product-graph:author` subagent.
   - When invoked standalone outside an already-launched Author or Fixer session, invoke `/product-graph context launch` for the `author` Role on the governing Node (`Work` Query) for a fresh Round, or for the `fixer` Role with earlier Round artifacts and verdicts written to scratch files (`--earlier-artifacts-file` and `--earlier-verdicts-file`) when repairing findings, and at this explicit step start the `product-graph:author` subagent with the assembled launch prompt alone. Write any multi-line payload to a file in the harness scratch directory rather than passing it inline, through a heredoc, or through a pipe.
   - Write or update only files under `src/plugins/` satisfying every rule in `references/rubric.md`, without editing specs or Verification and without running an inline audit inside the Author session.
   - Result: authored or repaired skill source files under `src/plugins/` produced by at most one Author (or Fixer) session with zero nested launches.
4. **Commit the authored step before audit.** Commit the authored or repaired skill source files under `src/plugins/` using explicit paths and a scratch commit message file (`git commit -F <scratch-message-file>` or `/product-graph apply commit`) without `--no-verify` or agent identity markers before handing off to `/skill audit`.
   - Result: a clean committed skill step under `src/plugins/`, ready for independent verification by `/skill audit`.

## audit

1. **Run deterministic pre-gates and resolve the committed target.** Confirm `<path>` resolves to a committed skill directory or `SKILL.md` under `src/plugins/`, resolve the subject commit SHA with `git rev-parse --verify HEAD^{commit}`, and run `scripts/audit_run.py pre-gate` before opening any verification run or launching a Verifier:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" pre-gate --repo <repo-root> --path <skill-path> --commit <sha> --base origin/main
   ```

   `pre-gate` refuses a `--commit` that does not match checked-out `HEAD` (`commit_not_head`), refuses uncommitted edits or untracked files under the skill directory (`dirty_target`), and queries `just --summary` to run every deterministic gate present in the repository (`just fmt-check`, `just plugin-check`, `just plugin-version-check`, `spx test`, and the step gate), refusing on any failure (`pre_gate_failed`). Stop immediately on refusal without launching a Verifier or opening a verification run.
   - Result: a clean repository-relative skill path, exact committed `HEAD` SHA, committed bundle file list, and passing deterministic pre-gates.
2. **Check carry-forward before opening a redundant run.** Only after step 1 `pre-gate` passes on `<sha>`, when a sealed `approved` prior audit run exists for `<skill-path>`, verify that the prior commit is an ancestor of `<sha>` and that none of its committed `judgedPaths` changed between the prior commit and `<sha>`:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" carry-forward --repo <repo-root> --path <skill-path> --run <prior-run-token> --commit <sha>
   ```

   When `carriedForward` is `true`, reuse the prior sealed verdict (requiring step 1 `pre-gate` to have passed on `<sha>`) and stop without launching a new Verifier run.
   - Result: either a verified carry-forward reuse (`carriedForward: true`) or confirmation that a fresh audit run is required.
3. **Assemble the isolated Verifier launch prompt.** Invoke `/product-graph context launch` for the `verifier` Role on the governing Node (`--move audit --commit <sha>`, `Verification` Query). Pass no launcher reasoning, Fixer instructions, earlier Round artifacts, or earlier verdicts.
   - Result: one isolated Verifier launch prompt holding only the target, subject commit, Role rules from `/product-graph context`, and verbatim `Verification` Query Context.
4. **Launch the Verifier session and seal the run.** At this explicit step, start the `product-graph:verifier` subagent with the assembled launch prompt, the bundled skill criteria `references/rubric.md`, and the bundled run script `scripts/audit_run.py`. The Verifier judges every rule in `references/rubric.md` — rejecting a `SKILL.md` that names a methodology chapter path under `no-chapter-shipped`, rejecting a `SKILL.md` that lacks a command table under `one-command-table`, rejecting a skill accompanied by a fixture-only skill test under `no-fixture-only-skill-check`, and approving a compliant `SKILL.md` with zero findings — and seals a file-scoped verification run naming the judged commit and Change by running:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" start --repo <repo-root> --path <skill-path> --commit <sha> --base origin/main --change <owner/repo#N> --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" record-scope --repo <repo-root> --path <skill-path> --commit <sha> --run <run-token> --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" record-finding --repo <repo-root> --path <skill-path> --commit <sha> --run <run-token> --finding-file <scratch-dir>/finding.json --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" finish --repo <repo-root> --path <skill-path> --run <run-token> --status <approved-or-rejected>
   ```

   Omit `--change <owner/repo#N>` only when auditing outside a tracked Change, and omit `record-finding` when zero findings stand. Omit `--plugin-version` so `record-scope` and `record-finding` read `skillOwningPluginVersion` and `agentOwningPluginVersion` from `plugin.toml`. Never pass multi-line text or JSON inline, through a heredoc, or through a pipe; write every finding payload to a file in the harness scratch directory.
   - Result: a sealed file-scoped `spx verification run` token (`approved` with zero findings, or `rejected` with every finding recorded) naming the judged commit, committed-SHA `judgedPaths` (bundle files plus governing skill rules and `references/rubric.md`), and `plugin.toml` producer versions, together with its verbatim rendered projection.
