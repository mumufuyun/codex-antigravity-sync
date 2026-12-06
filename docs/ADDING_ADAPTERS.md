# Adding a New Agent Adapter

This architecture uses a **hub-and-spoke** design so connecting any new AI coding agent (Claude Code, Cursor, WorkBuddy, OpenCode, Gemini CLI, Windsurf, etc.) requires adding only **one thin adapter file** (~60–100 lines) — zero changes to the core hub or other adapters.

---

## Integration Tiers

Every agent can join the shared `.agent-context/` bus at the highest tier it supports:

| Tier | Required Agent Capability | What You Get |
| :--- | :--- | :--- |
| **Tier 1 (L1)** | Global/project `AGENTS.md` (or Rules) + `SKILL.md` | Agent reads `HANDOFF.md` / `RECENT_ACTIVITY.md` from all other tools and writes curated handoffs via `handoff` skill. |
| **Tier 2 (L2)** | Lifecycle Hooks (`SessionStart` + `UserPromptSubmit`/`PreInvocation` + `Stop`) | Full automatic activity capture, startup injection, and incremental watermark delta catch-up for already-open/old sessions — zero manual reminders. |
| **Tier 3 (L3)** | MCP only (no shell hooks) | Expose a thin MCP wrapper over `sync_context.py` for `read_context` and `record_handoff`. |

---

## 5-Step Checklist to Add a New Adapter

1. **Discover the target agent's native extension points** on the machine:
   - Global config home (e.g., `~/.claude`, `~/.cursor`, `~/.workbuddy`, `~/.config/opencode`).
   - Global rules / instructions path (e.g., `CLAUDE.md`, `AGENTS.md`, rules directory).
   - Global skills directory (e.g., `<home>/skills/<name>/SKILL.md` or `~/.agents/skills/`).
   - Hook registration format (JSON / TOML / YAML) and `stdin` / `stdout` contract for `SessionStart` and `Stop`.
   - Session transcript path & message schema (optional — even without transcript parsing, `sync_context.py` still tracks modified files via Git or fast mtime scan).

2. **Create `scripts/adapters/<tool>.py`** subclassing `BaseAdapter` from `scripts/adapters/base.py`:
   - Set `name`, `aliases`, `display_name`.
   - Implement `is_installed(home)` to auto-detect whether the user has this tool on their machine.
   - Implement `resolve_cwd(payload)`, `should_skip_stop(payload)`, `extract_turn(payload, workspace, home)`.
   - Implement `format_session_start(context_text)` and `format_stop_output()` matching the tool's exact `stdout` schema.
   - Implement `install(...)`, `uninstall(...)`, and `doctor(home)` using the safe, non-destructive helpers in `base.py` (`upsert_marked_block`, `remove_marked_block`, `merge_codex_style_hooks`, etc.).

3. **Register the adapter in `scripts/adapters/__init__.py`**:
   Add an instance of your class to `BUILTIN_ADAPTERS`.

4. **Add its config directory to `FORBIDDEN_PREFIXES` in `scripts/sync_context.py`** so hooks never create `.agent-context/` inside the tool's own home directory.

5. **Add a unit test in `tests/test_sync.py`** verifying:
   - Non-destructive install + idempotent re-install + `--doctor` + clean `--uninstall` in an isolated fake `$HOME`.
   - `Stop` -> `.agent-context/RECENT_ACTIVITY.md` -> `SessionStart` roundtrip with another adapter.
