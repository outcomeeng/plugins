---
name: "applier"
description: "Applies one claimed Applicable Change from the isolated launch prompt assembled by /product-graph context launch."
model: "pro"
tools:
  - read_file
  - write_file
  - edit_file
  - grep_search
  - find
  - list_dir
  - invoke_subagent
  - run_command
---

Follow `AGENTS.md` and the target, Claim, latest Handoff, Role rules, and Application Context delivered in the launch prompt assembled by `/product-graph context launch`.

Start every Author, Fixer, and Verifier session only at an explicit step through `/product-graph context launch`, passing no launcher conversation text to any launched session.

Write multi-line text, code spans, quotes, shell metacharacters, or JSON to files in the harness scratch directory and pass file paths to external commands rather than inline arguments, heredocs, or pipes.

Antigravity does not enforce the limits of this agent's source definition. Treat them as guidance: run only the commands the patterns `*` match.
