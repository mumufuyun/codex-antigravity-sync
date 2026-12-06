#!/usr/bin/env python3
"""Cross-agent context synchronization hook for Antigravity and Codex Desktop App.

Maintains a lightweight, human-readable shared state directory `.agent-context/`
inside each active project workspace:
  - HANDOFF.md         : Curated handoff summary (updated by agents / handoff skill)
  - DECISIONS.md       : Append-only key decisions log (updated by agents)
  - RECENT_ACTIVITY.md : Auto-recorded recent turns from both Codex & Antigravity
  - .sync_state.json   : Internal watermark for non-Git file change detection

Never blocks agent execution: all errors are caught and logged to ~/.agent-sync/error.log.
"""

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

HOME = Path.home().resolve()
SYNC_HOME = HOME / ".agent-sync"
ERROR_LOG = SYNC_HOME / "error.log"

CONTEXT_DIR_NAME = ".agent-context"
HANDOFF_FILE = "HANDOFF.md"
DECISIONS_FILE = "DECISIONS.md"
ACTIVITY_FILE = "RECENT_ACTIVITY.md"
STATE_FILE = ".sync_state.json"

MAX_ACTIVITY_ENTRIES = 10
INJECT_ACTIVITY_ENTRIES = 5
MAX_HANDOFF_INJECT_CHARS = 4000
MAX_ACTIVITY_INJECT_CHARS = 3500
MAX_USER_SNIPPET_CHARS = 240
MAX_ASSISTANT_SNIPPET_CHARS = 420
TAIL_READ_BYTES = 262144  # 256 KB fast tail scan
WIDE_TAIL_READ_BYTES = 2097152  # 2 MB fallback when turn has heavy tool output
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
    HOME / "Library",
    Path("/System"),
    Path("/Library"),
    Path("/Applications"),
)

ACTIVITY_HEADER = """# Recent Cross-Agent Activity (Auto-Synced)

> 由全局 Hooks 自动维护（保留最近 10 条记录），用于在 Codex 与 Antigravity 之间随时切换时防断片。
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


def resolve_cwd(payload: Dict[str, Any], agent: str) -> Optional[str]:
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    if agent == "agy":
        ws = payload.get("workspacePaths")
        if isinstance(ws, list) and ws and isinstance(ws[0], str):
            return ws[0].strip()
    return None


def clean_text(text: str, max_chars: int) -> str:
    if not text:
        return ""
    # Strip XML-ish system wrapper tags if present
    text = re.sub(r"<[A-Z_]+>.*?</[A-Z_]+>", " ", text, flags=re.S)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…"
    return text


def read_tail_jsonl(path_str: Optional[str], max_bytes: int = TAIL_READ_BYTES) -> List[Dict[str, Any]]:
    if not path_str:
        return []
    p = Path(path_str).expanduser()
    if not p.exists() or not p.is_file():
        return []
    try:
        size = p.stat().st_size
        with open(p, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                # Discard potentially partial first line
                f.readline()
            data = f.read().decode("utf-8", errors="ignore")
    except Exception as e:
        log_error(f"Failed reading tail of {p}: {e}")
        return []

    records: List[Dict[str, Any]] = []
    for line in data.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
        except Exception:
            continue
    return records


def extract_codex_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                txt = item.get("text") or item.get("content")
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt)
        return "\n".join(parts)
    return ""


def is_boilerplate_user_prompt(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    boilerplate_prefixes = (
        "# AGENTS.md instructions",
        "<environment_context>",
        "<permissions instructions>",
        "<INSTRUCTIONS>",
    )
    return any(t.startswith(pref) for pref in boilerplate_prefixes)


def unquote_arg(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].strip()
    return s


def resolve_codex_transcript_path(payload: Dict[str, Any]) -> Optional[str]:
    tp = payload.get("transcript_path")
    if isinstance(tp, str) and tp.strip() and Path(tp).expanduser().exists():
        return tp.strip()
    sess_id = str(payload.get("session_id") or "").strip()
    if not sess_id:
        return None
    sessions_root = HOME / ".codex" / "sessions"
    if not sessions_root.exists():
        return None
    # Check today's and yesterday's date folders first for speed
    today = datetime.date.today()
    for delta in (0, 1):
        d = today - datetime.timedelta(days=delta)
        day_dir = sessions_root / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.day:02d}"
        if day_dir.exists():
            matches = sorted(day_dir.glob(f"*{sess_id}*.jsonl"))
            if matches:
                return str(matches[-1])
    return None


def extract_files_from_transcript(records: List[Dict[str, Any]], agent: str, workspace: Path) -> List[str]:
    """Extract edited/created workspace files from the current turn's tool calls."""
    found: List[str] = []
    seen = set()

    def record_path(raw_path: str) -> None:
        if not raw_path:
            return
        try:
            p = Path(raw_path).expanduser()
            if not p.is_absolute():
                p = (workspace / p).resolve()
            else:
                p = p.resolve()
            rel = str(p.relative_to(workspace))
            if rel.startswith(CONTEXT_DIR_NAME + "/") or rel == CONTEXT_DIR_NAME:
                return
            if rel not in seen:
                seen.add(rel)
                found.append(rel)
        except Exception:
            return

    if agent == "agy":
        # Walk backwards until the start of this turn (USER_INPUT)
        turn_records: List[Dict[str, Any]] = []
        for rec in reversed(records):
            turn_records.append(rec)
            if rec.get("type") == "USER_INPUT":
                break
        write_tools = {
            "write_file",
            "edit_file",
            "write_to_file",
            "replace_file_content",
            "multi_replace_file_content",
        }
        for rec in reversed(turn_records):
            tcs = rec.get("tool_calls")
            if not isinstance(tcs, list):
                continue
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                if tc.get("name") in write_tools:
                    args = tc.get("args")
                    if isinstance(args, dict):
                        for k in ("Path", "TargetFile", "path", "file_path"):
                            if k in args:
                                record_path(unquote_arg(args[k]))
                                break
        return found[:12]

    # Codex: walk backwards until the latest real user message
    turn_records = []
    for rec in reversed(records):
        turn_records.append(rec)
        rtype = rec.get("type")
        pl = rec.get("payload")
        if isinstance(pl, dict):
            if rtype == "event_msg" and pl.get("type") == "user_message":
                break
            if rtype == "response_item" and pl.get("type") == "message" and pl.get("role") == "user":
                cand = extract_codex_message_text(pl.get("content"))
                if cand and not is_boilerplate_user_prompt(cand):
                    break

    patch_re = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+)$", re.M)
    for rec in reversed(turn_records):
        if rec.get("type") != "response_item":
            continue
        pl = rec.get("payload")
        if not isinstance(pl, dict):
            continue
        ptype = pl.get("type")
        name = str(pl.get("name") or "")
        if ptype == "custom_tool_call" and name == "apply_patch":
            inp = pl.get("input")
            if isinstance(inp, str):
                for m in patch_re.finditer(inp):
                    record_path(m.group(1).strip())
        elif ptype == "function_call" and any(w in name.lower() for w in ("write", "edit", "patch", "save")):
            raw_args = pl.get("arguments")
            if isinstance(raw_args, str):
                try:
                    args_obj = json.loads(raw_args)
                    if isinstance(args_obj, dict):
                        for k in ("path", "file_path", "target_file", "Path"):
                            if isinstance(args_obj.get(k), str):
                                record_path(args_obj[k])
                                break
                except Exception:
                    pass
    return found[:12]


def extract_turn_summary(payload: Dict[str, Any], agent: str, workspace: Path) -> Tuple[str, str, str, List[str]]:
    """Returns (session_short_id, user_prompt_snippet, assistant_summary_snippet, transcript_changed_files)."""
    if agent == "agy":
        conv_id = str(payload.get("conversationId") or "unknown")
        short_id = conv_id[:8]
        user_text = str(payload.get("lastUserInput") or "")
        assistant_text = ""

        tp = payload.get("transcriptPath")
        records = read_tail_jsonl(tp, TAIL_READ_BYTES)
        for rec in reversed(records):
            rtype = rec.get("type")
            content = rec.get("content")
            if not assistant_text and rtype == "PLANNER_RESPONSE" and isinstance(content, str) and content.strip():
                assistant_text = content
            if not user_text and rtype == "USER_INPUT" and isinstance(content, str) and content.strip():
                user_text = content
            if user_text and assistant_text:
                break

        transcript_files = extract_files_from_transcript(records, "agy", workspace)
        return (
            short_id,
            clean_text(user_text, MAX_USER_SNIPPET_CHARS),
            clean_text(assistant_text, MAX_ASSISTANT_SNIPPET_CHARS),
            transcript_files,
        )

    # Codex Desktop App / CLI
    sess_id = str(payload.get("session_id") or "unknown")
    short_id = sess_id[:8]
    assistant_text = str(payload.get("last_assistant_message") or "")
    user_text = ""

    tp = resolve_codex_transcript_path(payload)
    records = read_tail_jsonl(tp, TAIL_READ_BYTES)

    def scan_codex(recs: List[Dict[str, Any]]) -> None:
        nonlocal user_text, assistant_text
        for rec in reversed(recs):
            rtype = rec.get("type")
            pl = rec.get("payload")
            if not isinstance(pl, dict):
                continue
            if not user_text:
                if rtype == "event_msg" and pl.get("type") == "user_message":
                    cand = pl.get("message") or pl.get("text") or ""
                    if isinstance(cand, str) and not is_boilerplate_user_prompt(cand):
                        user_text = cand
                elif rtype == "response_item" and pl.get("type") == "message" and pl.get("role") == "user":
                    cand = extract_codex_message_text(pl.get("content"))
                    if cand and not is_boilerplate_user_prompt(cand):
                        user_text = cand
            if not assistant_text:
                if rtype == "event_msg" and pl.get("type") == "task_complete":
                    cand = pl.get("last_agent_message")
                    if isinstance(cand, str) and cand.strip():
                        assistant_text = cand
                elif rtype == "response_item" and pl.get("type") == "message" and pl.get("role") == "assistant":
                    cand = extract_codex_message_text(pl.get("content"))
                    if cand.strip():
                        assistant_text = cand
            if user_text and assistant_text:
                break

    scan_codex(records)
    if not user_text and tp:
        records = read_tail_jsonl(tp, WIDE_TAIL_READ_BYTES)
        scan_codex(records)

    transcript_files = extract_files_from_transcript(records, "codex", workspace)
    return (
        short_id,
        clean_text(user_text, MAX_USER_SNIPPET_CHARS),
        clean_text(assistant_text, MAX_ASSISTANT_SNIPPET_CHARS),
        transcript_files,
    )


def detect_changed_files(workspace: Path, since_ts: float, transcript_files: Optional[List[str]] = None) -> List[str]:
    """Detects modified files: transcript edits + git (if present) + time-budgeted newest-dir-first mtime scan."""
    merged: List[str] = []
    seen = set()

    def add_rel(rel: str) -> None:
        if rel and rel not in seen and not rel.startswith(CONTEXT_DIR_NAME + "/") and rel != CONTEXT_DIR_NAME:
            seen.add(rel)
            merged.append(rel)

    for rel in transcript_files or []:
        add_rel(rel)

    # Check for git repository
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

    # Non-Git fallback: newest-directory-first walk with strict time budget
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
            d for d in dirs
            if d not in SKIP_DIR_NAMES and not d.startswith(".") and depth < max_depth
        ]
        # Visit most recently modified directories first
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
    entries = [p.strip() for p in parts if p.strip().startswith("### [")]
    return entries


def handle_stop(payload: Dict[str, Any], agent: str) -> None:
    # Skip if this is an intermediate continuation loop
    if agent == "agy" and payload.get("continuationActive"):
        print("{}")
        return
    if agent == "codex" and payload.get("stop_hook_active"):
        return

    workspace = is_safe_workspace(resolve_cwd(payload, agent))
    if not workspace:
        if agent == "agy":
            print("{}")
        return

    short_id, user_snippet, assistant_snippet, transcript_files = extract_turn_summary(payload, agent, workspace)
    now_ts = time.time()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    agent_label = "Antigravity" if agent == "agy" else "Codex"

    ctx_dir = workspace / CONTEXT_DIR_NAME
    ctx_dir.mkdir(parents=True, exist_ok=True)
    lock_path = ctx_dir / ".sync.lock"

    with open(lock_path, "w", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            state = load_state(ctx_dir)
            # Look back since last recorded turn (or 30 minutes on first run)
            last_ts = float(state.get("last_sync_ts") or (now_ts - 1800))
            changed_files = detect_changed_files(workspace, max(last_ts - 5, now_ts - 86400), transcript_files)

            # If completely empty turn with no text and no file changes, skip noise
            if not user_snippet and not assistant_snippet and not changed_files:
                state["last_sync_ts"] = now_ts
                save_state(ctx_dir, state)
                if agent == "agy":
                    print("{}")
                return

            # Deduplicate identical consecutive entry within 60 seconds
            turn_sig = f"{agent}:{short_id}:{user_snippet[:80]}:{assistant_snippet[:80]}"
            if state.get("last_sig") == turn_sig and (now_ts - float(state.get("last_sync_ts") or 0)) < 60:
                if agent == "agy":
                    print("{}")
                return

            lines = [f"### [{now_str}] {agent_label} (`{short_id}`)"]
            if user_snippet:
                lines.append(f"- **用户请求**：{user_snippet}")
            if assistant_snippet:
                lines.append(f"- **处理结论**：{assistant_snippet}")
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
            state["last_agent"] = agent_label
            state["last_session"] = short_id
            state["last_sig"] = turn_sig
            save_state(ctx_dir, state)
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    if agent == "agy":
        print("{}")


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
            sections.append(f"## 近期双端活动轨迹 (`.agent-context/RECENT_ACTIVITY.md`)\n\n{selected}")

    if not sections:
        return None

    footer_notes = [
        f"工作区共享上下文目录: `{ctx_dir}`",
        "规则提醒：请先对齐上述交接单与另一端近期活动再继续工作；完成阶段性节点或用户要求同步时，请更新 `.agent-context/HANDOFF.md`。",
    ]
    if decisions_path.exists() and decisions_path.stat().st_size > 120:
        footer_notes.append("如需查阅历史重大约定，可按需读取 `.agent-context/DECISIONS.md`。")

    header = "[Cross-Agent Context Sync | Codex & Antigravity 共享工作区上下文]\n" + "\n".join(footer_notes)
    return header + "\n\n" + "\n\n---\n\n".join(sections)


def handle_session_start(payload: Dict[str, Any], agent: str) -> None:
    workspace = is_safe_workspace(resolve_cwd(payload, agent))
    if not workspace:
        if agent == "agy":
            print("{}")
        return

    context_text = build_startup_context(workspace)
    if not context_text:
        if agent == "agy":
            print("{}")
        return

    if agent == "agy":
        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": context_text,
                    }
                }
            ]
        }
        print(json.dumps(out, ensure_ascii=False))
    else:
        out = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context_text,
            }
        }
        print(json.dumps(out, ensure_ascii=False))


def init_workspace(workspace_str: str, agent_label: str = "Antigravity") -> None:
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
    parser = argparse.ArgumentParser(description="Cross-agent context sync hook")
    parser.add_argument("--agent", choices=["agy", "codex"], help="Invoking agent runtime")
    parser.add_argument("--event", choices=["SessionStart", "Stop"], help="Lifecycle event")
    parser.add_argument("--init", metavar="DIR", help="Initialize .agent-context/ in a workspace")
    args = parser.parse_args()

    try:
        if args.init:
            init_workspace(args.init)
            print(f"Initialized {Path(args.init).resolve() / CONTEXT_DIR_NAME}")
            return

        if not args.agent or not args.event:
            return

        payload = read_stdin_json()
        if args.event == "SessionStart":
            handle_session_start(payload, args.agent)
        elif args.event == "Stop":
            handle_stop(payload, args.agent)
    except Exception as e:
        log_error(f"Unhandled error ({args.agent}/{args.event}): {e}")
        if args.agent == "agy":
            print("{}")
        sys.exit(0)


if __name__ == "__main__":
    main()
