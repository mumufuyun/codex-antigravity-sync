---
name: cross-agent-sync
description: >-
  Install, verify, initialize, and manage bidirectional session and memory
  synchronization between OpenAI Codex (Desktop App / CLI) and Google
  Antigravity via workspace `.agent-context/` files and global lifecycle hooks.
---

# Cross-Agent Sync Setup & Operations (`cross-agent-sync`)

This skill mirrors the root [`SKILL.md`](../../SKILL.md) for skill loaders that scan nested `skills/<name>/SKILL.md` directories.

## Quick Commands

Run from the repository root:

```bash
# Install globally for Antigravity + Codex
python3 scripts/install.py

# Check installation, JSON configs, and Codex trust state
python3 scripts/install.py --doctor

# Initialize `.agent-context/` in any workspace
python3 ~/.agent-sync/sync_context.py --init /path/to/workspace

# Cleanly remove global hooks, plugin, and rules block
python3 scripts/install.py --uninstall
```

See the root [`SKILL.md`](../../SKILL.md) and [`README.md`](../../README.md) for the full architecture and Codex Desktop App trust instructions.
