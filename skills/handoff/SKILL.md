---
name: handoff
description: >-
  Update the shared workspace handoff state in `.agent-context/HANDOFF.md` and
  `.agent-context/DECISIONS.md` so the user can seamlessly switch between
  multiple AI coding agents (Antigravity, Codex, Kimi Code, DeepSeek Harness,
  etc.) without losing context. Use when the user asks to hand off, sync
  context/state, switch tools, or after completing a major milestone.
---

# Cross-Agent Handoff (`handoff`)

Use this skill to synchronize the current project's working state across all connected AI agents via `.agent-context/`.

## Steps

1. **Inspect current shared state**:
   - Check if `.agent-context/HANDOFF.md` and `.agent-context/RECENT_ACTIVITY.md` exist in the current workspace root.
   - Read `.agent-context/HANDOFF.md` first so you preserve still-valid goals or pending items from other tools.
   - If the directory is a Git repo, check `git status --short`; otherwise inspect recently modified files relevant to the current task.

2. **Update `.agent-context/HANDOFF.md`** (create `.agent-context/` if missing):
   Overwrite `.agent-context/HANDOFF.md` cleanly using this concise structure (keep it under ~1 page so startup injection stays compact):

   ```markdown
   # Agent Handoff State

   - **Last Updated**: YYYY-MM-DD HH:MM
   - **Last Active Tool**: <Antigravity / Codex / Kimi Code / DeepSeek Harness / ...>
   - **Current Goal**: <1-2 sentences describing the active objective>

   ## 已完成进展 / Completed Progress
   - <Concrete outcomes and key file paths modified/created>

   ## 关键决策与原因 / Key Decisions & Rationale
   - <Important choices made and WHY — prevent the next agent from undoing them>

   ## 当前卡点 / Blockers & Open Questions
   - <Open questions, blockers, or pending confirmations; write "None" if none>

   ## 下一步行动 / Next Steps
   1. <Exact next concrete step and which file(s) to inspect first>
   2. <Following step if applicable>
   ```

3. **Append to `.agent-context/DECISIONS.md` (only if a durable decision was made)**:
   - Append a dated bullet entry (`### YYYY-MM-DD — <Topic>`) recording the decision, rationale, and rejected alternatives. Never delete earlier entries.

4. **Confirm concisely**:
   - Tell the user `.agent-context/HANDOFF.md` is updated and summarize the 1-2 immediate next steps so they can switch tools immediately.
