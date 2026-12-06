---
name: codex-antigravity-sync
description: >-
  Universal multi-agent session and memory synchronization skill & hook hub
  across Antigravity, OpenAI Codex (Desktop App / CLI), Kimi Code, DeepSeek
  Harness, and any custom coding agent. Use when a user wants to connect
  multiple AI coding agents on their machine, install or diagnose cross-agent
  hooks, initialize `.agent-context/`, hand off work between tools, or extend
  the adapter architecture to a new agent tool.
---

# Multi-Agent Session & Memory Sync (`codex-antigravity-sync`)

Keep active context, architectural decisions, and recent turn history aligned whenever you switch between multiple AI coding agents on the same workspace.

## Built-in Supported Agents

| Adapter Key | Tool | Auto-Detection | Sync Capabilities |
| :--- | :--- | :--- | :--- |
| `agy` (`antigravity`) | **Google Antigravity** | `~/.gemini/config` or `~/.gemini/antigravity` | Native global plugin (`SessionStart` + `PreInvocation` delta + `Stop` + `AGENTS.md` + `handoff` skill) |
| `codex` | **OpenAI Codex (Desktop / CLI)** | `~/.codex` | `~/.codex/hooks.json` (`SessionStart` + `UserPromptSubmit` delta + `Stop`) + `AGENTS.md` + `handoff` skill |
| `kimi` (`kimi-code`) | **Kimi Code (Desktop / CLI)** | `~/.kimi-code` | `~/.kimi-code/config.toml` `[[hooks]]` (`SessionStart` + `UserPromptSubmit` delta + `Stop` + `wire.jsonl` parser) + `AGENTS.md` + `handoff` skill |
| `dsh` (`deepseek-harness`) | **DeepSeek Harness (Desktop / CLI)** | `~/.dsh` | Built-in `@deepseek-ai/dsh-hooks-codex` via `cordis.patch.yml` + `~/.dsh/hooks.json` (`SessionStart` + `UserPromptSubmit` delta + `Stop`) + `AGENTS.md` + `handoff` skill |

## Workflow 1: Connect Supported Agents on a User's Machine

Run from this skill's repository root:

```bash
# 1. Inspect which supported agents are detected on this machine
python3 scripts/install.py --list

# 2. Install globally for all auto-detected agents (non-destructive merge)
python3 scripts/install.py

# Or choose specific tools explicitly:
python3 scripts/install.py --agents agy,codex,kimi,dsh

# 3. Verify every installed adapter, JSON/TOML/YAML config, and Codex trust state
python3 scripts/install.py --doctor

# 4. Initialize `.agent-context/` templates in a specific workspace (optional; Stop hook also creates it automatically)
python3 ~/.agent-sync/sync_context.py --init /path/to/workspace

# 5. Cleanly uninstall global hooks, rules blocks, and skills
python3 scripts/install.py --uninstall
```

### Post-Install Steps by Tool
- **Codex Desktop App**: Open **Settings -> Hooks** and approve `~/.codex/hooks.json` (`SessionStart`, `UserPromptSubmit`, and `Stop`). Keep Codex in **Local** mode (not isolated Worktree mode) when switching back and forth.
- **Antigravity**: Auto-loads `~/.gemini/config/plugins/cross-agent-sync/` on the next session.
- **Kimi Code**: Open a new session (or restart Kimi Code) so `~/.kimi-code/config.toml` `[[hooks]]` activates.
- **DeepSeek Harness**: Restart DeepSeek Harness so `cordis.patch.yml` loads `@deepseek-ai/dsh-hooks-codex`.

## Workflow 2: Help a User Extend This Architecture to a New Agent Tool

When a user asks to connect an agent not yet in `scripts/adapters/` (for example **Claude Code**, **Cursor**, **WorkBuddy**, **OpenCode**, or **Gemini CLI**):

1. Read [`docs/ADDING_ADAPTERS.md`](./docs/ADDING_ADAPTERS.md) and [`scripts/adapters/base.py`](./scripts/adapters/base.py).
2. Inspect the user's local installation of the new tool to verify its real config paths, global rules path, skills path, and hook `stdin`/`stdout` schema (never guess schemas if the tool is installed locally).
3. Implement a new adapter class in `scripts/adapters/<tool>.py` subclassing `BaseAdapter` (start with Tier 1 `AGENTS.md` + `handoff` skill if hooks are unavailable; implement Tier 2 `SessionStart` + `Stop` if hooks are supported).
4. Register the new adapter in `scripts/adapters/__init__.py` and add its config directory to `FORBIDDEN_PREFIXES` in `scripts/sync_context.py`.
5. Add an isolated test in `tests/test_sync.py`, run `python3 -m unittest discover -s tests -v`, then install with `python3 scripts/install.py --agents <tool>` and verify with `--doctor`.

## Workflow 3: Daily Cross-Agent Usage

- **Ad-hoc switches (new or old sessions)**: Just switch tools and send your next prompt — new sessions inject via `SessionStart`, and already-open/old sessions automatically receive only new cross-tool deltas via `UserPromptSubmit` / `PreInvocation` watermarks (zero extra tokens when nothing changed).
- **Milestone handoffs**: Say *"handoff"* / *"sync state"* / *"同步状态"* to invoke the bundled `handoff` skill (`skills/handoff/SKILL.md`), updating `.agent-context/HANDOFF.md` and `.agent-context/DECISIONS.md`.
