# codex-antigravity-sync

> 面向多 AI Coding Agent（**Antigravity · Codex · Kimi Code · DeepSeek Harness · 可扩展任意新工具**）的零依赖、星型总线**会话与记忆双向同步 Skill 与 Hooks 套件**。

当你同时在多个 AI Agent 工具里交替推进同一个工作区时，最常见的问题是“聊着聊着突然切去另一个工具，另一边完全不知道刚才做了什么、为什么这么改、动了哪些文件”。

本项目采用 **星型总线（Hub-and-Spoke）+ Adapter 插件化架构**：
- **中心共享状态（Hub）**：每个项目根目录下的纯 Markdown 目录 `.agent-context/`（`HANDOFF.md` + `DECISIONS.md` + `RECENT_ACTIVITY.md`），搭配统一核心引擎 `~/.agent-sync/sync_context.py`。
- **薄适配器（Spokes）**：每个工具只需一个独立 Adapter 接入 `SessionStart`（新会话开场注入）+ `UserPromptSubmit / PreInvocation`（老会话增量自动感知）+ `Stop`（自动留痕）+ 全局规则 + `handoff` Skill，新增第 $N$ 个工具的复杂度是 **$O(1)$**。
- **开箱即用 + AI 自助扩展**：仓库自带标准 `SKILL.md` 和 `docs/ADDING_ADAPTERS.md`，其他用户既可以一键自动探测安装本机已装工具，也可以直接让自己的 Agent 读取 `SKILL.md` 为尚未内置的新工具（如 Claude Code、Cursor、WorkBuddy、OpenCode 等）自动编写 Adapter 接入同一套总线。

---

## 内置支持的工具

| Adapter | 工具 | 自动探测路径 | 接入方式 |
| :--- | :--- | :--- | :--- |
| `agy` | **Google Antigravity** | `~/.gemini/config` | 原生全局插件 `~/.gemini/config/plugins/cross-agent-sync/`（`hooks.json` + `rules/AGENTS.md` + `handoff` Skill） |
| `codex` | **OpenAI Codex (Desktop / CLI)** | `~/.codex` | `~/.codex/hooks.json` + `~/.codex/AGENTS.md` + `~/.codex/skills/handoff/` |
| `kimi` | **Kimi Code (Desktop / CLI)** | `~/.kimi-code` | `~/.kimi-code/config.toml` `[[hooks]]`（含 `wire.jsonl` 解析）+ `~/.kimi-code/AGENTS.md` + `~/.kimi-code/skills/handoff/` |
| `dsh` | **DeepSeek Harness (Desktop / CLI)** | `~/.dsh` | 内置 `@deepseek-ai/dsh-hooks-codex`（写入 `cordis.patch.yml`）+ `~/.dsh/hooks.json` + `~/.dsh/AGENTS.md` + `~/.dsh/skills/handoff/` |

---

## 核心架构

```text
          ┌──────────────────────────────────────────────┐
          │          同一项目工作区 (.agent-context/)       │
          │  ├── HANDOFF.md         (阶段交接单 · 手动/Skill) │
          │  ├── DECISIONS.md       (关键决策 · 只追加)      │
          │  └── RECENT_ACTIVITY.md (近期轨迹 · Hooks 自动)  │
          └──────────────────────▲───────────────────────┘
                                 │
                   ~/.agent-sync/sync_context.py
               (核心总线 · Python 3.9+ 标准库 · 文件锁)
                                 │
          ┌─────────────┬────────┴────────┬──────────────┐
          ▼             ▼                 ▼              ▼
    Antigravity       Codex           Kimi Code   DeepSeek Harness   (+ 自定义 Adapter)
   (native plugin) (hooks.json)  (config.toml)   (dsh-hooks-codex)
```

### 特性亮点
- **新会话 + 老会话全覆盖（零冗余 Token）**：
  - **新会话启动（`SessionStart`）**：自动注入 `HANDOFF.md` 与最近 5 条跨工具轨迹，并记录该会话的同步水位线（Watermark）。
  - **老会话增量感知（`UserPromptSubmit` / `PreInvocation`）**：当你切回一个**已经开着的老会话（甚至很老的会话）**发消息时，自动比对水位线——**只有当其他工具刚刚产生新进展或更新了 `HANDOFF.md` 时，才会把新增 Delta 增量注入一次**；同一会话连续多轮对话零重复注入、零额外 Token 消耗。
  - **离开自动留痕（`Stop`）**：每轮对话结束自动记录用户请求、处理结论和变动文件写入 `RECENT_ACTIVITY.md`。
  - **重要节点精炼（`handoff` Skill）**：喊一句“同步状态 / handoff”，把核心决策与原因精炼写入 `HANDOFF.md` 和 `DECISIONS.md`。
- **有 Git / 无 Git 通用，40 万+ 超大目录毫秒级响应**：
  - 优先从本轮会话的工具调用 / 文件追踪日志（`write_file` / `edit_file` / `apply_patch` / `file_history.tracked`）直接提取改动路径；
  - 有 Git 走 `git status`；无 Git 走按目录最新修改时间倒序的 0.35 秒限时扫描。
- **无损合并、幂等安装、干净卸载**：
  - 所有配置均通过锚点注释或 JSON 精确合并写入，绝不覆盖你原有的 `AGENTS.md`、模型配置、`cordis.patch.yml` 或其他 Hooks。
- **容错与安全防护**：自动跳过 `$HOME`、`/tmp`、系统目录及各工具自身配置目录；异常静默记录到 `~/.agent-sync/error.log`，永不阻断正常对话。

---

## 快速安装

要求：macOS / Linux，Python 3.9+（零第三方依赖）。

```bash
git clone https://github.com/mumufuyun/codex-antigravity-sync.git
cd codex-antigravity-sync

# 查看本机自动探测到了哪些受支持工具
python3 scripts/install.py --list

# 一键安装（默认自动探测本机已安装的工具）
python3 scripts/install.py

# 或手动指定只安装某几个工具：
python3 scripts/install.py --agents agy,codex,kimi,dsh

# 运行全链路健康自检
python3 scripts/install.py --doctor
```

### 各工具首次生效提示
- **Codex Desktop App**：打开 **Settings → Hooks** 信任 `~/.codex/hooks.json` 中的 3 条规则（`SessionStart` / `UserPromptSubmit` / `Stop`）；频繁切换时保持 **Local** 模式（不要用 Worktree 隔离模式）。
- **Antigravity**：新开会话自动启用 `cross-agent-sync` 插件（可在 Settings → Plugins 随时开关）。
- **Kimi Code**：重启或新开会话即生效。
- **DeepSeek Harness**：重启 DeepSeek Harness 加载 `cordis.patch.yml` 中的 `@deepseek-ai/dsh-hooks-codex` 即生效。

---

## 扩展更多工具（Claude Code / Cursor / WorkBuddy / OpenCode 等）

因为采用了标准 Adapter 契约，其他用户把本仓库作为 Skill 提供给自己的 Agent 后，可以直接让 Agent 阅读 [`SKILL.md`](./SKILL.md) 和 [`docs/ADDING_ADAPTERS.md`](./docs/ADDING_ADAPTERS.md)，按 5 步规范新增一个 `scripts/adapters/<tool>.py` 即可快速并网。

---

## 日常使用 & 卸载

- **临时切换（新会话 / 老会话均可）**：直接切去另一个工具继续发消息即可——新会话由 `SessionStart` 注入，已打开的老会话由增量水位线自动感知其他工具的新进展。
- **里程碑交接**：说 **“同步一下状态”** 或 **“做个 handoff”**。
- **初始化单个工作区**：`python3 ~/.agent-sync/sync_context.py --init /path/to/project`
- **卸载**：
  ```bash
  python3 scripts/install.py --uninstall
  # 或仅卸载某个工具：
  python3 scripts/install.py --uninstall --agents kimi
  ```
  卸载不会删除任何工作区中已经沉淀的 `.agent-context/` 文档。

## License

[MIT](./LICENSE)
