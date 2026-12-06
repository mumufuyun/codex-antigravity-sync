# Cross-Agent Context Sync Protocol (Codex <-> Antigravity)

本机同时在 **Antigravity** 与 **Codex (Desktop App / CLI)** 两个工具中交替推进同一工作区。为保证双端上下文一致，请遵守以下轻量化协议：

## 1. 共享状态目录约定（每个项目根目录下的 `.agent-context/`）
- `.agent-context/HANDOFF.md`：当前阶段交接单（覆盖更新，保持精炼、1 页以内）。
- `.agent-context/DECISIONS.md`：关键决策日志（只追加、不删除，记录重要约定及原因）。
- `.agent-context/RECENT_ACTIVITY.md`：由全局 Hooks 自动维护的双端近期活动轨迹（只读参考，勿手动大改）。

## 2. 接手工作时
- 如果当前工作区存在 `.agent-context/HANDOFF.md` 或 `.agent-context/RECENT_ACTIVITY.md`（或已通过 `SessionStart` 注入），在开始修改文件或接着推进前，先快速核对当前目标、另一端刚改动的文件以及既有决策，避免推翻另一端刚完成的工作。
- 当用户说“继续”“接着刚才的做”“看下另一边做到哪了”时，主动读取 `.agent-context/HANDOFF.md` 和 `.agent-context/RECENT_ACTIVITY.md`。

## 3. 推进与交接时
- 每完成一个重要阶段性里程碑，或当用户明确要求“同步状态 / 交接 / handoff / 切到 Codex / 切到 Antigravity”时，触发 `handoff` 技能更新 `.agent-context/HANDOFF.md`（并按需追加 `.agent-context/DECISIONS.md`）。
- 更新 `HANDOFF.md` 时重点写清**“做了什么、为什么这么决定、还有什么卡点、下一步具体做什么”**，不要复制冗长对话记录。
