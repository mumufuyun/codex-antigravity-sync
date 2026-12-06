---
name: cross-agent-sync
description: >-
  Install, verify, initialize, and extend multi-agent session and memory
  synchronization across Antigravity, Codex, Kimi Code, DeepSeek Harness, and
  custom coding agent adapters.
---

# Cross-Agent Sync Setup & Adapter Extension (`cross-agent-sync`)

This skill mirrors the root [`SKILL.md`](../../SKILL.md) for skill loaders that scan nested `skills/<name>/SKILL.md` directories.

```bash
# Detect installed agents on this machine
python3 scripts/install.py --list

# Auto-install for all detected agents (or specify --agents agy,codex,kimi,dsh)
python3 scripts/install.py

# Verify installation health
python3 scripts/install.py --doctor

# Uninstall cleanly
python3 scripts/install.py --uninstall
```

To wire up an additional agent tool (e.g. Claude Code, Cursor, WorkBuddy, OpenCode), follow [`docs/ADDING_ADAPTERS.md`](../../docs/ADDING_ADAPTERS.md) and [`SKILL.md`](../../SKILL.md).
