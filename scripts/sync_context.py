#!/usr/bin/env python3
"""Universal cross-agent context synchronization hub.

Maintains a shared `.agent-context/` directory inside each active workspace:
  - HANDOFF.md         : Curated handoff summary (maintained by agents / handoff skill)
  - DECISIONS.md       : Append-only key decisions log (maintained by agents)
  - RECENT_ACTIVITY.md : Auto-recorded recent turns across all connected agents
  - .sync_state.json   : Internal watermark for fast non-Git file change detection

Agent-specific hook parsing and formatting live in `./adapters/`.
Never blocks agent execution: all errors are caught and logged to ~/.agent-sync/error.log.
"""

from __future__ import annotations

import argparse
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters import BUILTIN_ADAPTERS, BaseAdapter, get_adapter  # noqa: E402
from adapters.base import CONTEXT_DIR_NAME  # noqa: E402

HOME = Path.home().resolve()
SYNC_HOME = HOME / ".agent-sync"
ERROR_LOG = SYNC_HOME / "error.log"

HANDOFF_FILE = "HANDOFF.md"
DECISIONS_FILE = "DECISIONS.md"
ACTIVITY_FILE = "RECENT_ACTIVITY.md"
STATE_FILE = ".sync_state.json"

MAX_ACTIVITY_ENTRIES = 10
INJECT_ACTIVITY_ENTRIES = 5
MAX_HANDOFF_INJECT_CHARS = 4000
MAX_ACTIVITY_INJECT_CHARS = 3500
FS_SCAN_TIME_BUDGET_SEC = 0.35

SKIP_DIR_NAMES = {
    ".git",
    ".svn",
    ".hg",
    ".agent-context",
    ".agents",
    ".codex",
    ".gemini",
    ".claude",
    ".kimi-code",
    ".dsh",
    ".vscode",
    ".idea",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".next",
    ".nuxt",
    "target",
    ".DS_Store",
}

FORBIDDEN_ROOTS = {
    Path("/"),
    Path("/tmp"),
    Path("/private/tmp"),
    Path("/var"),
    Path("/etc"),
    Path("/System"),
    Path("/Library"),
    Path("/Applications"),
    HOME,
}

FORBIDDEN_PREFIXES = (
    HOME / ".codex",
    HOME / ".gemini",
    HOME / ".agents",
    HOME / ".agent-sync",
    HOME / ".kimi-code",
    HOME / ".dsh",
    HOME / ".claude",
    HOME / ".workbuddy",
    HOME / "Library",
    Path("/System"),
    Path("/Library"),
    Path("/Applications"),
)

ACTIVITY_HEADER = """# Recent Cross-Agent Activity (Auto-Synced)

> 由全局 Hooks 自动维护（保留最近 10 条记录），用于在多 Agent 工具间随时切换时防断片。
> 完整阶段总结与下一步计划请优先查看同目录下的 `HANDOFF.md`。
"""

HANDOFF_TEMPLATE = """# Agent Handoff State

- **Last Updated**: {timestamp}
- **Last Active Tool**: {agent_label}
- **Current Goal**: （待补充：当前正在推进的核心目标）

## 已完成进展
- （暂无，推进后请更新）

## 关键决策与原因
- （记录“为什么这么做”，避免另一端误改）

## 当前卡点 / 未决问题
- （无）

## 下一步行动
1. （明确下一步要做什么、优先看哪些文件）
"""

DECISIONS_TEMPLATE = """# Key Decisions Log (Append-Only)

> 只追加、不覆盖。记录项目推进中重要的框架选型、口径约定、写作/代码规范与已排除的方案。

"""


def log_error(msg: str) -> None:
    try:
        SYNC_HOME.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def is_safe_workspace(cwd_str: Optional[str]) -> Optional[Path]:
    if not cwd_str:
        return None
    try:
        p = Path(cwd_str).expanduser().resolve()
    except Exception:
        return None
    if not p.exists() or not p.is_dir():
        return None
    if p in FORBIDDEN_ROOTS:
        return None
    for prefix in FORBIDDEN_PREFIXES:
        try:
            prefix_resolved = prefix.resolve()
            if p == prefix_resolved or prefix_resolved in p.parents:
                return None
        except Exception:
            continue
    return p


def read_stdin_json() -> Dict[str, Any]:
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        log_error(f"Failed to parse stdin JSON: {e}")
        return {}


def detect_changed_files(
    workspace: Path,
    since_ts: float,
    transcript_files: Optional[List[str]] = None,
) -> List[str]:
    """Detects modified files: transcript edits + git (if present) + time-budgeted newest-dir-first scan."""
    merged: List[str] = []
    seen = set()

    def add_rel(rel: str) -> None:
        if rel and rel not in seen and not rel.startswith(CONTEXT_DIR_NAME + "/") and rel != CONTEXT_DIR_NAME:
            seen.add(rel)
            merged.append(rel)

    for rel in transcript_files or []:
        add_rel(rel)

    has_git = (workspace / ".git").exists()
    if not has_git:
        for parent in workspace.parents:
            if (parent / ".git").exists():
                has_git = True
                break

    if has_git:
        try:
            res = subprocess.run(
                ["git", "-C", str(workspace), "status", "--porcelain", "-uall"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if len(line) < 4:
                        continue
                    rel = line[3:].strip()
                    if rel.startswith('"') and rel.endswith('"'):
                        rel = rel[1:-1]
                    add_rel(rel)
                if merged:
                    return merged[:12]
        except Exception:
            pass

    candidates: List[Tuple[float, str]] = []
    deadline = time.monotonic() + FS_SCAN_TIME_BUDGET_SEC
    max_depth = 4
    base_depth = len(workspace.parts)

    def dir_mtime(parent: Path, name: str) -> float:
        try:
            return (parent / name).stat().st_mtime
        except Exception:
            return 0.0

    for root, dirs, files in os.walk(workspace):
        if time.monotonic() > deadline:
            break
        root_path = Path(root)
        depth = len(root_path.parts) - base_depth
        valid_dirs = [
            d
            for d in dirs
            if d not in SKIP_DIR_NAMES and not d.startswith(".") and depth < max_depth
        ]
        if depth <= 2 and len(valid_dirs) > 1:
            valid_dirs.sort(key=lambda d: dir_mtime(root_path, d), reverse=True)
        dirs[:] = valid_dirs

        for fname in files:
            if fname.startswith(".") or fname == ".DS_Store":
                continue
            fpath = root_path / fname
            try:
                mtime = fpath.stat().st_mtime
                if mtime >= since_ts:
                    rel = str(fpath.relative_to(workspace))
                    candidates.append((mtime, rel))
            except Exception:
                continue

    candidates.sort(key=lambda x: x[0], reverse=True)
    for _, rel in candidates[:12]:
        add_rel(rel)
    return merged[:12]


def load_state(ctx_dir: Path) -> Dict[str, Any]:
    sp = ctx_dir / STATE_FILE
    if not sp.exists():
        return {}
    try:
        return json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(ctx_dir: Path, state: Dict[str, Any]) -> None:
    sp = ctx_dir / STATE_FILE
    sp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_activity_entries(text: str) -> List[str]:
    parts = re.split(r"(?m)(?=^### \[)", text)
    return [p.strip() for p in parts if p.strip().startswith("### [")]


def emit(output: Optional[str]) -> None:
    if output is not None:
        print(output)


def handle_stop(payload: Dict[str, Any], adapter: BaseAdapter) -> None:
    if adapter.should_skip_stop(payload):
        emit(adapter.format_stop_output())
        return

    workspace = is_safe_workspace(adapter.resolve_cwd(payload))
    if not workspace:
        emit(adapter.format_stop_output())
        return

    turn = adapter.extract_turn(payload, workspace, HOME)
    now_ts = time.time()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    ctx_dir = workspace / CONTEXT_DIR_NAME
    ctx_dir.mkdir(parents=True, exist_ok=True)
    lock_path = ctx_dir / ".sync.lock"

    with open(lock_path, "w", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            state = load_state(ctx_dir)
            last_ts = float(state.get("last_sync_ts") or (now_ts - 1800))
            changed_files = detect_changed_files(
                workspace,
                max(last_ts - 5, now_ts - 86400),
                turn.changed_files,
            )

            if not turn.user_prompt and not turn.assistant_summary and not changed_files:
                state["last_sync_ts"] = now_ts
                save_state(ctx_dir, state)
                emit(adapter.format_stop_output())
                return

            turn_sig = f"{adapter.name}:{turn.session_short_id}:{turn.user_prompt[:80]}:{turn.assistant_summary[:80]}"
            if state.get("last_sig") == turn_sig and (now_ts - float(state.get("last_sync_ts") or 0)) < 60:
                emit(adapter.format_stop_output())
                return

            lines = [f"### [{now_str}] {adapter.display_name} (`{turn.session_short_id}`)"]
            if turn.user_prompt:
                lines.append(f"- **用户请求**：{turn.user_prompt}")
            if turn.assistant_summary:
                lines.append(f"- **处理结论**：{turn.assistant_summary}")
            if changed_files:
                files_md = ", ".join(f"`{f}`" for f in changed_files)
                lines.append(f"- **近期变动文件**：{files_md}")
            else:
                lines.append("- **近期变动文件**：（本轮无文件改动）")
            new_entry = "\n".join(lines)

            act_path = ctx_dir / ACTIVITY_FILE
            existing_entries: List[str] = []
            if act_path.exists():
                existing_entries = parse_activity_entries(act_path.read_text(encoding="utf-8", errors="ignore"))

            updated_entries = [new_entry] + existing_entries[: MAX_ACTIVITY_ENTRIES - 1]
            act_content = ACTIVITY_HEADER.rstrip() + "\n\n" + "\n\n".join(updated_entries) + "\n"
            act_path.write_text(act_content, encoding="utf-8")

            state["last_sync_ts"] = now_ts
            state["last_agent"] = adapter.display_name
            state["last_session"] = turn.session_short_id
            state["last_sig"] = turn_sig
            save_state(ctx_dir, state)
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    emit(adapter.format_stop_output())


def build_startup_context(workspace: Path) -> Optional[str]:
    ctx_dir = workspace / CONTEXT_DIR_NAME
    if not ctx_dir.exists() or not ctx_dir.is_dir():
        return None

    sections: List[str] = []
    handoff_path = ctx_dir / HANDOFF_FILE
    activity_path = ctx_dir / ACTIVITY_FILE
    decisions_path = ctx_dir / DECISIONS_FILE

    if handoff_path.exists():
        txt = handoff_path.read_text(encoding="utf-8", errors="ignore").strip()
        if txt:
            if len(txt) > MAX_HANDOFF_INJECT_CHARS:
                txt = txt[:MAX_HANDOFF_INJECT_CHARS].rstrip() + "\n\n...(已截断，完整内容请直接读取 `.agent-context/HANDOFF.md`)"
            sections.append(f"## 当前交接单 (`.agent-context/HANDOFF.md`)\n\n{txt}")

    if activity_path.exists():
        entries = parse_activity_entries(activity_path.read_text(encoding="utf-8", errors="ignore"))
        if entries:
            selected = "\n\n".join(entries[:INJECT_ACTIVITY_ENTRIES])
            if len(selected) > MAX_ACTIVITY_INJECT_CHARS:
                selected = selected[:MAX_ACTIVITY_INJECT_CHARS].rstrip() + "\n\n...(更多记录见 `.agent-context/RECENT_ACTIVITY.md`)"
            sections.append(f"## 近期跨工具活动轨迹 (`.agent-context/RECENT_ACTIVITY.md`)\n\n{selected}")

    if not sections:
        return None

    footer_notes = [
        f"工作区共享上下文目录: `{ctx_dir}`",
        "规则提醒：请先对齐上述交接单与其他工具的近期活动再继续工作；完成阶段性节点或用户要求同步时，请更新 `.agent-context/HANDOFF.md`。",
    ]
    if decisions_path.exists() and decisions_path.stat().st_size > 120:
        footer_notes.append("如需查阅历史重大约定，可按需读取 `.agent-context/DECISIONS.md`。")

    header = "[Cross-Agent Context Sync | 多 Agent 共享工作区上下文]\n" + "\n".join(footer_notes)
    return header + "\n\n" + "\n\n---\n\n".join(sections)


def handle_session_start(payload: Dict[str, Any], adapter: BaseAdapter) -> None:
    workspace = is_safe_workspace(adapter.resolve_cwd(payload))
    if not workspace:
        emit(adapter.format_session_start(None))
        return
    context_text = build_startup_context(workspace)
    emit(adapter.format_session_start(context_text))


def init_workspace(workspace_str: str, agent_label: str = "Cross-Agent Sync") -> None:
    workspace = is_safe_workspace(workspace_str)
    if not workspace:
        raise ValueError(f"Unsafe or invalid workspace path: {workspace_str}")
    ctx_dir = workspace / CONTEXT_DIR_NAME
    ctx_dir.mkdir(parents=True, exist_ok=True)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    handoff_path = ctx_dir / HANDOFF_FILE
    if not handoff_path.exists():
        handoff_path.write_text(
            HANDOFF_TEMPLATE.format(timestamp=now_str, agent_label=agent_label),
            encoding="utf-8",
        )
    decisions_path = ctx_dir / DECISIONS_FILE
    if not decisions_path.exists():
        decisions_path.write_text(DECISIONS_TEMPLATE, encoding="utf-8")
    activity_path = ctx_dir / ACTIVITY_FILE
    if not activity_path.exists():
        activity_path.write_text(ACTIVITY_HEADER, encoding="utf-8")


def main() -> None:
    valid_names = [a.name for a in BUILTIN_ADAPTERS]
    parser = argparse.ArgumentParser(description="Universal cross-agent context sync hub")
    parser.add_argument("--agent", help=f"Invoking agent adapter ({', '.join(valid_names)})")
    parser.add_argument("--event", choices=["SessionStart", "Stop"], help="Lifecycle event")
    parser.add_argument("--init", metavar="DIR", help="Initialize .agent-context/ in a workspace")
    args = parser.parse_args()

    adapter: Optional[BaseAdapter] = get_adapter(args.agent) if args.agent else None
    try:
        if args.init:
            init_workspace(args.init)
            print(f"Initialized {Path(args.init).resolve() / CONTEXT_DIR_NAME}")
            return

        if not adapter or not args.event:
            return

        payload = read_stdin_json()
        if args.event == "SessionStart":
            handle_session_start(payload, adapter)
        elif args.event == "Stop":
            handle_stop(payload, adapter)
    except Exception as e:
        log_error(f"Unhandled error ({args.agent}/{args.event}): {e}")
        if adapter:
            emit(adapter.format_stop_output() if args.event == "Stop" else adapter.format_session_start(None))
        sys.exit(0)


if __name__ == "__main__":
    main()
