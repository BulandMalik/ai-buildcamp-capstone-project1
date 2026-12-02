# AI-native pipeline starter kit

Five agents, one source of truth, four tools:

```
planner ──(you approve)──> implementer ──> tester ──> security ──> pr ──(you approve push)──> draft PR
                               ^             │FAIL       │FAIL
                               └─────────────┴───────────┘   (max 2 fix loops per gate)
```

Every run leaves an audit trail in `.ai/runs/<run-id>/`:
`01-plan.md`, `02-implementation.md`, `03-test-report.md`, `04-security-report.md`, `05-pr.md`.

## Set up in Cursor (about 10 minutes)

1. **Copy into your repo.** Unzip into a temp folder and copy its contents to your
   repo root. If you already have a `Makefile`, `.gitignore` or `AGENTS.md`, merge
   those by hand (the kit only adds four `ai-*` targets, two ignore lines, and the
   pipeline sections of `AGENTS.md`).
2. **Fill in the project section** at the top of `AGENTS.md` (3 to 5 lines).
3. **Pick models.** Open Cursor Settings > Models, note the exact model IDs you have
   access to, and put them in the `cursor` block of `.ai/models.json`. Then run
   `make ai-sync`. Defaults: planner on Opus, implementer on Fable (the strongest
   coding model), tester and security on Sonnet, PR on Haiku.
4. **Install the tools** into your project's virtualenv (the security agent still
   runs without the scanners but reports them as missing):
   ```
   pip install pytest pytest-cov ruff mypy bandit pip-audit semgrep
   brew install gitleaks              # or download from the gitleaks releases page
   gh auth login                      # for the PR agent
   ```
   Using uv? `uv add --dev pytest pytest-cov ruff mypy bandit pip-audit semgrep`;
   the test gate uses `uv run` automatically when `uv.lock` exists.
5. **Check Cursor sees everything:** restart Cursor, then in Agent chat type `/`.
   You should see `planner`, `implementer`, `tester`, `security`, `pr` and the
   `ship-feature` skill. Settings > Rules should list `pipeline`, `python` and `go`.
6. **Commit the kit** on its own branch, so the agents never mix it into a feature PR.

## Daily use (Cursor)

- Whole pipeline: `/ship-feature Add CSV export of orders for admins`
  The agent creates the branch and run folder, plans, then **stops for your
  approval**. After you approve it runs implement, test and security with fix
  loops, and finally asks before pushing and opening a **draft** PR.
- One step at a time: `/planner ...`, `/implementer run-id 20261130-orders-csv`, etc.
- Resume after a break: "Continue run 20261130-orders-csv from the tester step."
  Everything an agent needs is in the run folder.

## Other tools

| Tool | What it reads | Start a feature |
|------|---------------|-----------------|
| Cursor | `AGENTS.md`, `.cursor/rules/*.mdc`, `.cursor/agents/`, `.claude/skills/` | `/ship-feature ...` |
| Claude Code | `CLAUDE.md` (imports `AGENTS.md`), `.claude/agents/`, `.claude/skills/` | `/ship-feature ...` |
| VS Code Copilot | `.github/copilot-instructions.md`, `AGENTS.md`, `.github/agents/*.agent.md`, `.github/prompts/` | `/ship-feature`, or pick `planner` and use the handoff buttons |
| Codex | `AGENTS.md`, `.codex/agents/*.toml`, `.codex/config.toml` | "Ship this feature using the pipeline in AGENTS.md: ..." |

## Single source of truth

Edit only these, then run `make ai-sync`:

- `AGENTS.md` - standards, commands, pipeline rules
- `.ai/agents/*.md` - one prompt per agent
- `.ai/commands/ship-feature.md` - the orchestrator
- `.ai/models.json` - which model each agent uses, per tool
- `.ai/templates/` - handoff file formats

Everything in `.cursor/agents`, `.claude/agents`, `.claude/skills`, `.github/agents`,
`.github/prompts` and `.codex/agents` is generated. CI fails (`make ai-check`) if
someone edits a generated file and the source drifts. Removing an agent from `.ai/`
does not delete its old generated files; delete those by hand.

## Things to know (limitations I found while checking the docs)

- **Model-per-agent is a preference in Cursor, not a guarantee.** Cursor overrides the
  `model` field if your plan or admin doesn't allow that model, and on legacy
  request-based plans without Max Mode subagents run on Composer. There are also open
  forum reports of the field being ignored or the parent model being inherited. The
  task card shows which model actually ran: check it on your first run.
- **Claude Code** honours the `model` field per subagent (`opus`, `fable`, `sonnet`,
  `haiku`, a full ID, or `inherit`).
- **VS Code** treats `model` as preferred unless you add `model-policy: required`.
  Model names must match the picker exactly, for example `Claude Opus 5.5 (copilot)`.
  VS Code also reads `.claude/agents/`, so you may see each agent twice in its picker;
  the `.github/agents` versions are the ones with handoff buttons.
- **Codex** can pin a model per agent but only from OpenAI's lineup, so the `codex`
  block leaves `model` empty (inherit) and varies reasoning effort instead. Subagents
  inherit the parent's sandbox and approval settings.
- **Agents can't approve themselves.** The human gates (plan approval, push) live in
  the orchestrator chat because subagents in Claude Code can't ask questions mid-run.
  CI re-runs the test and security gates so a PR never merges on an agent's word alone.
- **A scanner that can't reach the network counts as a finding** (fail closed). The
  security agent reads `.ai/security-raw/` and marks it as a tooling problem.
- Scripts are bash. On Windows use WSL or Git Bash.

## Stacks

The gates detect the stack from the repo root:

| Found | `make ai-test` | `make ai-security` |
|-------|----------------|--------------------|
| `pyproject.toml`, `requirements.txt` or `setup.py` | ruff check + format check, mypy, pytest with coverage (fails under 80%, change with `AI_COV_MIN=70`) | gitleaks, bandit, pip-audit, semgrep |
| `go.mod` | go build, go vet, go test -race with coverage | gitleaks, govulncheck, gosec, semgrep |

ruff and mypy are skipped with a warning if not installed; pytest is required.
pip-audit checks `requirements.txt` if present, otherwise the active environment,
so run it inside your project's virtualenv. For any other stack set `AI_TEST_CMD`
(for example `AI_TEST_CMD="npm test" make ai-test`) and add its audit in
`scripts/ai/security.sh` where marked.

If your app lives in a subfolder (a monorepo), run the gates from that folder or
set `AI_TEST_CMD`; detection only looks at the repo root.
