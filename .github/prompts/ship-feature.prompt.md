---
name: "ship-feature"
description: "Runs the full AI-native pipeline (plan, implement, test, security, PR) for a new feature with human approval gates. Use when the user asks to build or ship a feature end to end."
agent: "agent"
---
<!-- Generated from .ai/ by .ai/tools/sync.py. Do not edit; edit .ai/ and run `make ai-sync`. -->

# Ship a feature through the agent pipeline

Feature request: ${input:feature:Describe the feature}
(If that placeholder was not filled in by your tool, use the text the user typed after the command.)

Follow the pipeline in `AGENTS.md` exactly. You are the orchestrator: you
delegate to subagents and enforce the gates; you do not do their work yourself.

1. **Setup**
   - Derive `run-id` = `YYYYMMDD-<short-kebab-feature>` (today's date).
   - `git switch -c feat/<short-kebab-feature>` from an up-to-date `main`
     (if the working tree is dirty, stop and ask).
   - Create `.ai/runs/<run-id>/` and copy every file from `.ai/templates/` into it.
2. **Plan**: delegate to the `planner` subagent with the request and run-id.
   Then STOP and ask the human to approve or edit `01-plan.md`. Continue only
   after explicit approval; set `Status: APPROVED (by <name>, <date>)` in the plan.
   Exception: if the request grants standing approval (AGENTS.md rule 3a), set
   `Status: APPROVED (standing approval from the human, <date>, request: "<quote>")`
   and continue without asking.
3. **Implement**: delegate to the `implementer` subagent with the run-id.
4. **Test**: delegate to the `tester` subagent. If `Verdict: FAIL`, send the
   report to `implementer`, then re-run `tester`. Max 2 loops, then stop and ask.
5. **Security**: delegate to the `security` subagent. If `Verdict: FAIL`, same
   loop as above (implementer, then tester, then security). Max 2 loops.
6. **PR**: delegate to the `pr` subagent. Show the PR title and the push
   commands it proposes, and ask: "Push branch and open a draft PR?" Run them
   only on an explicit yes, or when standing approval (AGENTS.md rule 3a)
   covers this run. Never merge.
7. **Summary**: report the run-id, verdicts, loop counts, and the PR link.

If a subagent cannot be invoked in this tool, play that role yourself in a
fresh step: read only that agent's file in `.ai/agents/` and its input handoff
files, and write its output file before moving on.
