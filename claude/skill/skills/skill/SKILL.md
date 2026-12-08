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
  - Bash(spx:*)
  - Bash(python3:*)
arguments: command path
argument-hint: author <path> | audit <path>
---

# skill

The `/skill` skill starts the `author` and `audit` moves on a plugin skill under `src/plugins/`, composing `/product-graph context` for every Role rule and Query Context, `references/rubric.md` for skill-kind audit criteria, and `scripts/audit_run.py` for file-scoped `spx verification run` sealing.

| Command                | Verb     | Result                                                                                                                                                                      |
| ---------------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/skill author <path>` | `author` | Launches an Author (or Fixer) session to write or update a skill under `src/plugins/` for the current Round.                                                                |
| `/skill audit <path>`  | `audit`  | Launches an isolated Verifier session that judges a committed skill against `references/rubric.md` and seals a file-scoped `spx verification run` naming the judged commit. |

## author

1. **Validate the source-root boundary.** Confirm `<path>` lies inside the source root `src/plugins/` and holds no `..` traversal; refuse any path outside `src/plugins/` before launching any session.
   - Result: a validated target path under `src/plugins/`.
2. **Assemble the launch prompt.** Invoke `/product-graph context launch` for the `author` Role on the governing Node (`Work` Query) for a fresh Round, or for the `fixer` Role with earlier Round artifacts and verdicts written to scratch files (`--earlier-artifacts-file` and `--earlier-verdicts-file`) when repairing findings. Write any multi-line payload to a file in the harness scratch directory rather than passing it inline, through a heredoc, or through a pipe.
   - Result: one isolated launch prompt holding the target, session state, Role rules from `/product-graph context`, and verbatim `Work` Query Context.
3. **Launch the Author session.** At this explicit step, start the `product-graph:author` subagent with the assembled launch prompt and instruct it to satisfy every rule in `references/rubric.md` while writing only files under `src/plugins/`. Run no inline audit inside the Author session.
   - Result: authored or repaired skill source files under `src/plugins/`, ready for independent verification.

## audit

1. **Resolve the committed skill target.** Confirm `<path>` resolves to a committed skill directory or `SKILL.md` under `src/plugins/` with no uncommitted edits, and resolve the subject commit SHA with `git rev-parse --verify HEAD^{commit}`.
   - Result: a clean repository-relative skill path and its exact subject commit SHA.
2. **Assemble the isolated Verifier launch prompt.** Invoke `/product-graph context launch` for the `verifier` Role on the governing Node (`--move audit --commit <sha>`, `Verification` Query). Pass no launcher reasoning, Fixer instructions, earlier Round artifacts, or earlier verdicts.
   - Result: one isolated Verifier launch prompt holding only the target, subject commit, Role rules from `/product-graph context`, and verbatim `Verification` Query Context.
3. **Launch the Verifier session and seal the run.** At this explicit step, start the `product-graph:verifier` subagent with the assembled launch prompt, the bundled skill criteria `references/rubric.md`, and the bundled run script `scripts/audit_run.py`. The Verifier judges every rule in `references/rubric.md` — rejecting a `SKILL.md` that names a methodology chapter path under `no-chapter-shipped`, rejecting a `SKILL.md` that lacks a command table under `one-command-table`, and approving a compliant `SKILL.md` with zero findings — and seals a file-scoped verification run naming the judged commit by running:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" start --repo <repo-root> --path <skill-path> --commit <sha> --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" record-scope --repo <repo-root> --path <skill-path> --commit <sha> --run <run-token> --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" record-finding --repo <repo-root> --path <skill-path> --commit <sha> --run <run-token> --finding-file <scratch-dir>/finding.json --scratch-dir <scratch-dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit_run.py" finish --repo <repo-root> --path <skill-path> --run <run-token> --status <approved-or-rejected>
   ```

   Omit `record-finding` when zero findings stand. Never pass multi-line text or JSON inline, through a heredoc, or through a pipe; write every finding payload to a file in the harness scratch directory.
   - Result: a sealed file-scoped `spx verification run` token (`approved` with zero findings, or `rejected` with every finding recorded) naming the judged commit, together with its verbatim rendered projection.
