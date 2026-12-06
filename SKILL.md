---
name: codex-antigravity-sync
description: >-
  Set up, diagnose, initialize, and operate bidirectional session and memory
  synchronization between OpenAI Codex (Desktop App / CLI) and Google
  Antigravity. Use when the user wants to install cross-agent context sync,
  check hook health, initialize `.agent-context/` in a workspace, or hand off
  active work between Codex and Antigravity.
---

# Codex <-> Antigravity Session & Memory Sync

Keep context, decisions, and recent activity aligned when switching back and forth between **OpenAI Codex (Desktop App / CLI)** and **Google Antigravity** on the same workspace.

## Architecture

Instead of mirroring proprietary raw chat histories, this skill decouples working memory into a human-readable `.agent-context/` directory inside each active workspace, powered by two layers:

1. **Curated Handoff Layer (Manual / Milestone)**:
   - `.agent-context/HANDOFF.md` — concise active state (goal, completed progress, key decisions & rationale, blockers, exact next steps).
   - `.agent-context/DECISIONS.md` — append-only durable decision log.
2. **Automatic Fallback Layer (Lifecycle Hooks)**:
   - `.agent-context/RECENT_ACTIVITY.md` — automatically updated on every `Stop` turn from both Codex and Antigravity, recording user intent, summary, and recently edited files (works with or without Git, including 400k+ file directories via transcript tool-call extraction + time-budgeted newest-dir-first scanning).
   - Automatic `SessionStart` injection feeds `HANDOFF.md` and recent activity into new sessions on both tools.

## Quick Commands

Run from this skill's directory (or repository root):

```bash
# 1. Install globally for both Antigravity and Codex
python3 scripts/install.py

# 2. Verify installation, JSON schemas, and Codex hook trust status
python3 scripts/install.py --doctor

# 3. Initialize `.agent-context/` templates in a specific workspace
python3 ~/.agent-sync/sync_context.py --init /path/to/workspace

# 4. Cleanly uninstall global hooks, plugin, and rules block
python3 scripts/install.py --uninstall
```

## Post-Install Checklist

1. **Codex Desktop App Trust Gate**: Open **Codex Desktop App -> Settings -> Hooks** and approve the newly added `~/.codex/hooks.json` entries (`SessionStart` and `Stop`).
2. **Use Local Mode in Codex**: Keep Codex in **Local** workspace mode (not isolated **Worktree** mode) when frequently switching with Antigravity so both tools read/write the exact same files.
3. **Antigravity Plugin**: `~/.gemini/config/plugins/cross-agent-sync/` is discovered and enabled automatically on the next session.

## Daily Workflow

- **Ad-hoc switches**: Just switch tools and start a new thread — `SessionStart` automatically injects `.agent-context/HANDOFF.md` and `.agent-context/RECENT_ACTIVITY.md`.
- **Milestone handoffs**: Say *"handoff"*, *"sync state"*, or *"同步状态"* to trigger the bundled `handoff` skill (`skills/handoff/SKILL.md`), which refines `.agent-context/HANDOFF.md` and appends major choices to `.agent-context/DECISIONS.md`.
- **Resuming an already-open thread**: Ask the agent to read `.agent-context/HANDOFF.md` and `.agent-context/RECENT_ACTIVITY.md` before continuing.
