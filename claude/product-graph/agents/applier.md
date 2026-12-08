---
model: "opus"
effort: "high"
name: applier
description: Applies one claimed Applicable Change from the isolated launch prompt assembled by /product-graph context launch.
tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - Agent
  - Bash
skills:
  - product-graph
---

Follow `CLAUDE.md` and the target, Claim, latest Handoff, Role rules, and Application Context delivered in the launch prompt assembled by `/product-graph context launch`.

Start every Author, Fixer, and Verifier session only at an explicit step through `/product-graph context launch`, passing no launcher conversation text to any launched session.

Write multi-line text, code spans, quotes, shell metacharacters, or JSON to files in the harness scratch directory and pass file paths to external commands rather than inline arguments, heredocs, or pipes.
