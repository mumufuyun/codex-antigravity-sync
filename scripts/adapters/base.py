"""Base adapter interface and shared config/transcript helpers for cross-agent sync."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MD_MARKER_START = "<!-- codex-antigravity-sync:start -->"
MD_MARKER_END = "<!-- codex-antigravity-sync:end -->"
HASH_MARKER_START = "# >>> codex-antigravity-sync:start >>>"
HASH_MARKER_END = "# <<< codex-antigravity-sync:end <<<"

TAIL_READ_BYTES = 262144  # 256 KB fast tail scan
WIDE_TAIL_READ_BYTES = 2097152  # 2 MB fallback for long turns
MAX_USER_SNIPPET_CHARS = 240
MAX_ASSISTANT_SNIPPET_CHARS = 420

CONTEXT_DIR_NAME = ".agent-context"


@dataclass
class TurnSummary:
    session_short_id: str = "unknown"
    user_prompt: str = ""
    assistant_summary: str = ""
    changed_files: List[str] = field(default_factory=list)


@dataclass
class CheckResult:
    label: str
    status: str  # "OK", "WARN", "FAIL", "INFO"
    detail: str = ""


def clean_text(text: str, max_chars: int) -> str:
    if not text:
        return ""
    text = re.sub(r"<[A-Z_]+>.*?</[A-Z_]+>", " ", text, flags=re.S)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…"
    return text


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
                f.readline()  # discard partial first line
            data = f.read().decode("utf-8", errors="ignore")
    except Exception:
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


def normalize_workspace_relpath(raw_path: str, workspace: Path) -> Optional[str]:
    if not raw_path:
        return None
    try:
        p = Path(raw_path).expanduser()
        p = (workspace / p).resolve() if not p.is_absolute() else p.resolve()
        rel = str(p.relative_to(workspace))
        if rel.startswith(CONTEXT_DIR_NAME + "/") or rel == CONTEXT_DIR_NAME:
            return None
        return rel
    except Exception:
        return None


def write_text(path: Path, content: str, dry_run: bool = False) -> None:
    if dry_run:
        print(f"[dry-run] write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def upsert_marked_block(
    path: Path,
    body: str,
    marker_start: str = MD_MARKER_START,
    marker_end: str = MD_MARKER_END,
    separator: str = "\n\n---\n\n",
    dry_run: bool = False,
) -> None:
    block = f"{marker_start}\n{body.strip()}\n{marker_end}\n"
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if marker_start in existing and marker_end in existing:
            pre = existing.split(marker_start, 1)[0].rstrip()
            post = existing.split(marker_end, 1)[1].lstrip()
            pieces = [p for p in (pre, block.strip(), post) if p]
            updated = "\n\n".join(pieces) + "\n"
        else:
            sep = separator if existing.strip() else ""
            updated = existing.rstrip() + sep + block
    else:
        updated = block
    write_text(path, updated, dry_run=dry_run)


def remove_marked_block(
    path: Path,
    marker_start: str = MD_MARKER_START,
    marker_end: str = MD_MARKER_END,
    strip_trailing_hr: bool = True,
    dry_run: bool = False,
) -> None:
    if not path.exists():
        return
    existing = path.read_text(encoding="utf-8")
    if marker_start not in existing or marker_end not in existing:
        return
    pre = existing.split(marker_start, 1)[0].rstrip()
    if strip_trailing_hr and pre.endswith("---"):
        pre = pre[:-3].rstrip()
    post = existing.split(marker_end, 1)[1].lstrip()
    pieces = [p for p in (pre, post) if p]
    updated = ("\n\n".join(pieces) + "\n") if pieces else ""
    write_text(path, updated, dry_run=dry_run)


def is_our_codex_hook_group(group: Any, agent_name: str) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    if not isinstance(hooks, list):
        return False
    needle = f"--agent {agent_name}"
    return any(
        isinstance(h, dict)
        and "sync_context.py" in str(h.get("command", ""))
        and needle in str(h.get("command", ""))
        for h in hooks
    )


def merge_codex_style_hooks(
    hooks_path: Path,
    sync_script: Path,
    agent_name: str,
    description: str,
    dry_run: bool = False,
) -> None:
    """Safely merge SessionStart & Stop hooks into a Codex-schema hooks.json."""
    data: Dict[str, Any] = {}
    if hooks_path.exists():
        try:
            loaded = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception as e:
            backup = hooks_path.with_suffix(".json.bak")
            if not dry_run:
                shutil.copy2(hooks_path, backup)
            print(f"[warn] Existing {hooks_path} could not be parsed ({e}); backed up to {backup}")
            data = {}

    if not data.get("description"):
        data["description"] = description

    hooks_map = data.get("hooks")
    if not isinstance(hooks_map, dict):
        hooks_map = {}

    start_group = {
        "matcher": "startup|resume|clear|compact|fork",
        "hooks": [
            {
                "type": "command",
                "command": f"python3 {sync_script} --agent {agent_name} --event SessionStart",
                "timeout": 10,
            }
        ],
    }
    prompt_group = {
        "hooks": [
            {
                "type": "command",
                "command": f"python3 {sync_script} --agent {agent_name} --event PromptSync",
                "timeout": 10,
            }
        ],
    }
    stop_group = {
        "hooks": [
            {
                "type": "command",
                "command": f"python3 {sync_script} --agent {agent_name} --event Stop",
                "timeout": 10,
            }
        ],
    }

    for event_name, new_group in (
        ("SessionStart", start_group),
        ("UserPromptSubmit", prompt_group),
        ("Stop", stop_group),
    ):
        existing = hooks_map.get(event_name)
        if not isinstance(existing, list):
            existing = []
        filtered = [g for g in existing if not is_our_codex_hook_group(g, agent_name)]
        filtered.append(new_group)
        hooks_map[event_name] = filtered

    data["hooks"] = hooks_map
    write_text(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry_run=dry_run)


def remove_codex_style_hooks(hooks_path: Path, agent_name: str, dry_run: bool = False) -> None:
    if not hooks_path.exists():
        return
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        hooks_map = data.get("hooks") if isinstance(data, dict) else None
        if not isinstance(hooks_map, dict):
            return
        for event_name in list(hooks_map.keys()):
            entries = hooks_map.get(event_name)
            if isinstance(entries, list):
                remaining = [g for g in entries if not is_our_codex_hook_group(g, agent_name)]
                if remaining:
                    hooks_map[event_name] = remaining
                else:
                    del hooks_map[event_name]
        if not hooks_map:
            if dry_run:
                print(f"[dry-run] rm {hooks_path}")
            else:
                hooks_path.unlink()
        else:
            data["hooks"] = hooks_map
            write_text(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry_run=dry_run)
    except Exception as e:
        print(f"[warn] Skipped cleaning {hooks_path}: {e}")


class BaseAdapter:
    """Contract every agent adapter must implement."""

    name: str = ""
    aliases: Tuple[str, ...] = ()
    display_name: str = ""

    # --- Runtime hook methods ---
    def resolve_cwd(self, payload: Dict[str, Any]) -> Optional[str]:
        cwd = payload.get("cwd")
        return cwd.strip() if isinstance(cwd, str) and cwd.strip() else None

    def resolve_session_id(self, payload: Dict[str, Any]) -> str:
        for key in ("session_id", "sessionId", "conversationId", "conversation_id"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:16]
        return "unknown"

    def should_skip_stop(self, payload: Dict[str, Any]) -> bool:
        return bool(payload.get("stop_hook_active"))

    def extract_turn(self, payload: Dict[str, Any], workspace: Path, home: Path) -> TurnSummary:
        raise NotImplementedError

    def format_session_start(self, context_text: Optional[str]) -> Optional[str]:
        if not context_text:
            return None
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context_text,
                }
            },
            ensure_ascii=False,
        )

    def format_prompt_sync(self, context_text: Optional[str]) -> Optional[str]:
        if not context_text:
            return None
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": context_text,
                }
            },
            ensure_ascii=False,
        )

    def format_stop_output(self) -> Optional[str]:
        return None

    # --- Install / Uninstall / Doctor methods ---
    def is_installed(self, home: Path) -> bool:
        raise NotImplementedError

    def install(
        self,
        home: Path,
        sync_script: Path,
        protocol_md: str,
        handoff_skill_md: str,
        dry_run: bool = False,
    ) -> List[str]:
        raise NotImplementedError

    def uninstall(self, home: Path, dry_run: bool = False) -> None:
        raise NotImplementedError

    def doctor(self, home: Path) -> List[CheckResult]:
        raise NotImplementedError
