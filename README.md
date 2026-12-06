# codex-antigravity-sync

> 在 **OpenAI Codex (Desktop App / CLI)** 与 **Google Antigravity** 之间实现零依赖、低心智负担的**跨 Agent 会话与记忆双向同步**。

当你同时在 **Codex** 和 **Antigravity** 两个工具里交替推进同一个工作区时，最常见的问题是“聊着聊着突然切去另一边，另一边完全不知道刚才做了什么、为什么这么改、动了哪些文件”。

本项目不强行镜像两套底层格式完全不同的原始聊天日志，而是把工作上下文抽离为每个项目根目录下的纯 Markdown **外置共享大脑（`.agent-context/`）**，配合**双端全局 Lifecycle Hooks + 共享规则 + `handoff` Skill**，实现**“手动精炼 + 自动兜底”的双保险对齐**。

---

## 核心架构

```text
          ┌──────────────────────────────────────────────┐
          │          同一项目工作区 (.agent-context/)       │
          │  ├── HANDOFF.md         (阶段交接单 · 手动/Skill) │
          │  ├── DECISIONS.md       (关键决策 · 只追加)      │
          │  └── RECENT_ACTIVITY.md (近期轨迹 · Hooks 自动)  │
          └───────────────▲────────────────▲─────────────┘
                          │                │
         SessionStart(读) │ Stop(写)        │ SessionStart(读) / Stop(写)
                          │                │
         ┌────────────────┴─────┐    ┌─────┴────────────────┐
         │   Antigravity 全局插件  │    │  Codex Desktop / CLI  │
         │ ~/.gemini/config/    │    │ ~/.codex/hooks.json   │
         │   plugins/           │    │ ~/.codex/AGENTS.md    │
         │   cross-agent-sync/  │    │ ~/.codex/skills/      │
         └──────────────────────┘    └──────────────────────┘
                          ▲                ▲
                          └───────┬────────┘
                                  │
                   ~/.agent-sync/sync_context.py
               (零外部依赖 · Python 3.9+ 标准库 · 文件锁)
```

### 特性亮点
- **双保险不漏上下文**：
  - **忘了总结直接切走时**：每轮对话结束（`Stop` Hook），自动提取本轮用户请求、处理结论以及刚改动的文件，滚动写入 `.agent-context/RECENT_ACTIVITY.md`（保留最近 10 条）。另一边新开会话（`SessionStart` Hook）自动注入上下文。
  - **阶段性收尾时**：喊一句“同步状态 / handoff”，触发双端通用的 `handoff` Skill，把核心决策与原因精炼写入 `.agent-context/HANDOFF.md`。
- **有 Git / 无 Git 通用，40 万+ 文件超大目录也毫秒级响应**：
  - 优先直接从本轮会话的工具调用记录（`write_file` / `edit_file` / `apply_patch`）提取改动文件；
  - 有 Git 走 `git status`；无 Git 走按目录最新修改时间倒序的 0.35 秒限时扫描。
- **不破坏现有配置**：
  - 自动合并 `~/.codex/hooks.json`（保留你原有的其他 Hooks）；
  - 使用锚点注释幂等追加 `~/.codex/AGENTS.md`（保留原有规则，卸载时只清理本工具区块）；
  - Antigravity 端打包为独立原生插件 `~/.gemini/config/plugins/cross-agent-sync/`，可在设置里一键开关。
- **安全与容错**：自动跳过 `$HOME`、`/tmp`、系统目录及配置目录；异常静默记入 `~/.agent-sync/error.log`，永不阻断正常对话。

---

## 快速安装

要求：macOS / Linux，Python 3.9+（无需安装任何第三方依赖包）。

### 方式一：克隆并一键安装（推荐）

```bash
git clone https://github.com/mumufuyun/codex-antigravity-sync.git
cd codex-antigravity-sync
python3 scripts/install.py
```

### 方式二：作为 Agent Skill 安装

仓库根目录自带标准 `SKILL.md` 及 `skills/` 目录，可直接让你的 Agent 读取并执行安装，或使用 skills CLI 安装后执行 `python3 scripts/install.py`。

---

## 首次启用必做（1 步）

1. **在 Codex Desktop App 中信任新 Hooks**：
   打开 **Codex Desktop App → Settings → Hooks**，批准 `~/.codex/hooks.json` 新增的 `SessionStart` 和 `Stop` 两条规则，然后新开一个会话即生效。
2. **使用 Local 模式**：
   在 Codex Desktop App 中请保持 **Local（本地目录）模式**，不要混用隔离的 **Worktree** 模式，确保两边直接读写同一份目录文件。
3. **运行自检确认一切正常**：
   ```bash
   python3 scripts/install.py --doctor
   ```

---

## 日常使用

| 场景 | 做法 |
| :--- | :--- |
| **正常推进 / 随时临时切走** | 什么都不用做，`Stop` Hook 会自动把轨迹同步到 `.agent-context/RECENT_ACTIVITY.md`，另一边新开会话通过 `SessionStart` 自动带入。 |
| **完成里程碑 / 准备正式切换** | 对当前 Agent 说 **“同步一下状态”** 或 **“做个 handoff”**，触发 `handoff` Skill 精炼更新 `.agent-context/HANDOFF.md` 和 `DECISIONS.md`。 |
| **在已打开的老会话里切回继续** | 说一句 **“先看下另一边刚才做到哪了，再继续”**，Agent 会按全局规则先读取 `.agent-context/` 再动手。 |
| **手动初始化某个新项目目录** | `python3 ~/.agent-sync/sync_context.py --init /path/to/project` |

> 如果项目本身使用 Git 且不想提交自动轨迹，可在该项目的 `.gitignore` 中加入 `.agent-context/.sync_state.json` 和 `.agent-context/.sync.lock`（甚至整个 `.agent-context/`）。

---

## 卸载

```bash
python3 scripts/install.py --uninstall
```

卸载只会移除全局 Hooks、Antigravity 插件、Codex 规则区块与全局 `handoff` 技能，**不会删除**你各个工作区里已经沉淀的 `.agent-context/` 文档。

---

## 目录结构

```text
codex-antigravity-sync/
├── SKILL.md                          # 主 Skill 入口（安装 / 自检 / 初始化 / 操作指南）
├── skills/
│   ├── cross-agent-sync/SKILL.md     # 嵌套路径兼容入口
│   └── handoff/SKILL.md              # 日常一键交接 Skill
├── scripts/
│   ├── sync_context.py               # 双端共享生命周期同步引擎
│   └── install.py                    # 一键安装 / --doctor 自检 / --uninstall 卸载
├── templates/
│   ├── AGENTS_PROTOCOL.md            # 双端共享协作协议模板
│   ├── HANDOFF.md                    # 交接单模板
│   └── DECISIONS.md                  # 决策日志模板
├── tests/
│   └── test_sync.py                  # 端到端自动化测试
└── LICENSE                           # MIT
```

## License

[MIT](./LICENSE)
