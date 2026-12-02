#!/usr/bin/env python3
"""Generate tool-specific agent wrappers from the single source of truth in .ai/.

Sources:   .ai/agents/*.md, .ai/commands/*.md, .ai/models.json
Generates: .cursor/agents/, .claude/agents/, .claude/skills/, .github/agents/,
           .github/prompts/, .codex/agents/

Usage:  python3 .ai/tools/sync.py          # write files
        python3 .ai/tools/sync.py --check  # exit 1 if anything is out of date
Stdlib only (Python 3.8+).
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AI = ROOT / ".ai"
HEADER = "Generated from .ai/ by .ai/tools/sync.py. Do not edit; edit .ai/ and run `make ai-sync`."

# What each role may do, expressed per tool.
CLAUDE_TOOLS = {
    "plan": "Read, Grep, Glob, Write, WebFetch, WebSearch",
    "implement": None,  # inherit all tools
    "test": "Read, Grep, Glob, Edit, Write, Bash",
    "security": "Read, Grep, Glob, Write, Bash",
    "pr": "Read, Grep, Glob, Write, Bash",
}
VSCODE_TOOLS = {
    "plan": ["read", "search", "edit", "web", "todo"],
    "implement": ["read", "search", "edit", "execute", "todo"],
    "test": ["read", "search", "edit", "execute"],
    "security": ["read", "search", "edit", "execute", "web"],
    "pr": ["read", "search", "edit", "execute"],
}


def parse(path):
    """Split a markdown file into (frontmatter dict, body). Flat `key: value` only."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise SystemExit(f"{path}: missing frontmatter")
    _, fm, body = text.split("---\n", 2)
    meta = {}
    for line in fm.splitlines():
        if line.strip():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"')
    for required in ("name", "description"):
        if not meta.get(required):
            raise SystemExit(f"{path}: frontmatter needs '{required}'")
    return meta, body.lstrip("\n")


def yaml_str(value):
    return json.dumps(value)  # JSON strings are valid YAML scalars


def frontmatter(fields):
    lines = ["---"]
    for key, value in fields:
        if value is None or value == "":
            continue
        if isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f"{key}:")
            for item in value:
                first = True
                for k, v in item.items():
                    lines.append(
                        f"  {'- ' if first else '  '}{k}: {yaml_str(v) if isinstance(v, str) else json.dumps(v)}"
                    )
                    first = False
        elif isinstance(value, list):
            lines.append(f"{key}: {json.dumps(value)}")
        elif isinstance(value, bool):
            lines.append(f"{key}: {'true' if value else 'false'}")
        else:
            lines.append(f"{key}: {yaml_str(str(value))}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def model_for(models, tool, name):
    entry = models.get(tool, {}).get(name)
    if entry is None:
        raise SystemExit(f".ai/models.json: no entry for {tool}.{name}")
    return entry


def build(agents, commands, models):
    out = {}
    for meta, body in agents:
        name, desc, role = meta["name"], meta["description"], meta.get("role", "")
        if role not in CLAUDE_TOOLS:
            raise SystemExit(f"agent {name}: unknown role '{role}'")
        note = f"<!-- {HEADER} -->\n\n"

        m = model_for(models, "cursor", name)
        out[f".cursor/agents/{name}.md"] = (
            frontmatter(
                [
                    ("name", name),
                    ("description", desc),
                    ("model", m.get("model", "inherit")),
                    ("readonly", False),
                ]
            )
            + note
            + body
        )

        m = model_for(models, "claude", name)
        out[f".claude/agents/{name}.md"] = (
            frontmatter(
                [
                    ("name", name),
                    ("description", desc),
                    ("tools", CLAUDE_TOOLS[role]),
                    ("model", m.get("model", "inherit")),
                    ("effort", m.get("effort")),
                ]
            )
            + note
            + body
        )

        m = model_for(models, "vscode", name)
        handoffs = []
        if meta.get("next"):
            handoffs = [
                {
                    "label": f"Next: {meta['next']}",
                    "agent": meta["next"],
                    "prompt": f"Continue the pipeline for this run-id with the {meta['next']} step.",
                    "send": False,
                }
            ]
        out[f".github/agents/{name}.agent.md"] = (
            frontmatter(
                [
                    ("name", name),
                    ("description", desc),
                    ("tools", VSCODE_TOOLS[role]),
                    ("model", m.get("model")),
                    ("target", "vscode"),
                    ("handoffs", handoffs or None),
                ]
            )
            + note
            + body
        )

        m = model_for(models, "codex", name)
        toml = [
            f"# {HEADER}",
            f"name = {json.dumps(name)}",
            f"description = {json.dumps(desc)}",
        ]
        if m.get("model"):
            toml.append(f"model = {json.dumps(m['model'])}")
        if m.get("effort"):
            toml.append(f"model_reasoning_effort = {json.dumps(m['effort'])}")
        if "'''" in body:
            raise SystemExit(
                f"agent {name}: body may not contain ''' (TOML literal string)"
            )
        toml.append("developer_instructions = '''\n" + body.rstrip() + "\n'''")
        out[f".codex/agents/{name}.toml"] = "\n".join(toml) + "\n"

    for meta, body in commands:
        name, desc = meta["name"], meta["description"]
        note = f"<!-- {HEADER} -->\n\n"
        # Claude Code skill; Cursor also loads .claude/skills/ for compatibility.
        out[f".claude/skills/{name}/SKILL.md"] = (
            frontmatter(
                [
                    ("name", name),
                    ("description", desc),
                    ("disable-model-invocation", True),
                ]
            )
            + note
            + body
        )
        # VS Code prompt file uses ${input:...} instead of $ARGUMENTS.
        out[f".github/prompts/{name}.prompt.md"] = (
            frontmatter(
                [
                    ("name", name),
                    ("description", desc),
                    ("agent", "agent"),
                ]
            )
            + note
            + body.replace("$ARGUMENTS", "${input:feature:Describe the feature}")
        )
    return out


def main():
    check = "--check" in sys.argv
    models = json.loads((AI / "models.json").read_text(encoding="utf-8"))
    agents = [parse(p) for p in sorted((AI / "agents").glob("*.md"))]
    commands = [parse(p) for p in sorted((AI / "commands").glob("*.md"))]
    stale = []
    for rel, content in build(agents, commands, models).items():
        path = ROOT / rel
        if path.exists() and path.read_text(encoding="utf-8") == content:
            continue
        stale.append(rel)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    if check and stale:
        print("Out of date (run `make ai-sync`):\n  " + "\n  ".join(stale))
        return 1
    print(("Checked" if check else "Wrote") + f" {len(stale)} changed file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
