"""Kimi Code (Desktop App & CLI) adapter (~/.kimi-code/)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import (
    BaseAdapter,
    CheckResult,
    HASH_MARKER_END,
    HASH_MARKER_START,
    MAX_ASSISTANT_SNIPPET_CHARS,
    MAX_USER_SNIPPET_CHARS,
    TAIL_READ_BYTES,
    TurnSummary,
    WIDE_TAIL_READ_BYTES,
    clean_text,
    normalize_workspace_relpath,
    read_tail_jsonl,
    remove_marked_block,
    upsert_marked_block,
    write_text,
)


def extract_kimi_parts_text(parts: Any) -> str:
    if isinstance(parts, str):
        return parts
    if isinstance(parts, list):
        out: List[str] = []
        for item in parts:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                itype = item.get("type")
                if itype in (None, "text", "input_text", "output_text"):
                    txt = item.get("text") or item.get("content")
                    if isinstance(txt, str) and txt.strip():
                        out.append(txt)
        return "\n".join(out)
    return ""


def resolve_kimi_wire_path(payload: Dict[str, Any], home: Path) -> Optional[str]:
    for key in ("transcriptPath", "transcript_path", "wirePath", "wire_path"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip() and Path(val).expanduser().exists():
            return val.strip()

    sess_id = str(payload.get("sessionId") or payload.get("session_id") or "").strip()
    if not sess_id:
        return None
    sessions_root = home / ".kimi-code" / "sessions"
    if not sessions_root.exists():
        return None

    # Kimi Code stores sessions at ~/.kimi-code/sessions/<wd_id>/session_<uuid>/agents/main/wire.jsonl
    for pattern in (
        f"*/session_{sess_id}/agents/main/wire.jsonl",
        f"*/{sess_id}/agents/main/wire.jsonl",
        f"*/*{sess_id}*/agents/main/wire.jsonl",
    ):
        matches = sorted(sessions_root.glob(pattern))
        if matches:
            return str(matches[-1])
    return None


class KimiCodeAdapter(BaseAdapter):
    name = "kimi"
    aliases = ("kimi-code", "kimicode")
    display_name = "Kimi Code"

    def should_skip_stop(self, payload: Dict[str, Any]) -> bool:
        return bool(payload.get("stopHookActive") or payload.get("stop_hook_active"))

    def extract_turn(self, payload: Dict[str, Any], workspace: Path, home: Path) -> TurnSummary:
        sess_id = str(payload.get("sessionId") or payload.get("session_id") or "unknown")
        short_id = sess_id[:8]
        user_text = str(payload.get("lastUserInput") or payload.get("prompt") or "")
        assistant_text = str(
            payload.get("lastAssistantMessage")
            or payload.get("last_assistant_message")
            or payload.get("response")
            or ""
        )

        wp = resolve_kimi_wire_path(payload, home)
        records = read_tail_jsonl(wp, TAIL_READ_BYTES)

        def scan(recs: List[Dict[str, Any]]) -> None:
            nonlocal user_text, assistant_text
            for rec in reversed(recs):
                rtype = rec.get("type")
                if not user_text:
                    if rtype == "turn.prompt":
                        cand = extract_kimi_parts_text(rec.get("input"))
                        if cand.strip():
                            user_text = cand
                    elif rtype == "context.append_message":
                        msg = rec.get("message")
                        if isinstance(msg, dict) and msg.get("role") == "user":
                            cand = extract_kimi_parts_text(msg.get("content"))
                            if cand.strip():
                                user_text = cand
                if not assistant_text and rtype == "context.append_message":
                    msg = rec.get("message")
                    if isinstance(msg, dict) and msg.get("role") == "assistant":
                        cand = extract_kimi_parts_text(msg.get("content"))
                        if cand.strip():
                            assistant_text = cand
                if user_text and assistant_text:
                    break

        scan(records)
        if (not user_text or not assistant_text) and wp:
            records = read_tail_jsonl(wp, WIDE_TAIL_READ_BYTES)
            scan(records)

        # Extract modified files from file_history.tracked events in the latest turn
        turn_records: List[Dict[str, Any]] = []
        for rec in reversed(records):
            turn_records.append(rec)
            if rec.get("type") == "turn.prompt":
                break

        changed: List[str] = []
        seen = set()
        for rec in reversed(turn_records):
            if rec.get("type") == "file_history.tracked":
                raw = rec.get("path")
                if isinstance(raw, str):
                    rel = normalize_workspace_relpath(raw, workspace)
                    if rel and rel not in seen:
                        seen.add(rel)
                        changed.append(rel)

        return TurnSummary(
            session_short_id=short_id,
            user_prompt=clean_text(user_text, MAX_USER_SNIPPET_CHARS),
            assistant_summary=clean_text(assistant_text, MAX_ASSISTANT_SNIPPET_CHARS),
            changed_files=changed[:12],
        )

    def format_session_start(self, context_text: Optional[str]) -> Optional[str]:
        if not context_text:
            return None
        # Verified against Kimi Code's hook output schema: { hookSpecificOutput: { additionalContext } }
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "additionalContext": context_text,
                }
            },
            ensure_ascii=False,
        )

    def format_prompt_sync(self, context_text: Optional[str]) -> Optional[str]:
        return self.format_session_start(context_text)

    def _kimi_home(self, home: Path) -> Path:
        return home / ".kimi-code"

    def is_installed(self, home: Path) -> bool:
        return self._kimi_home(home).exists()

    def _build_toml_hooks_block(self, sync_script: Path) -> str:
        start_cmd = f"python3 {sync_script} --agent kimi --event SessionStart"
        prompt_cmd = f"python3 {sync_script} --agent kimi --event PromptSync"
        stop_cmd = f"python3 {sync_script} --agent kimi --event Stop"
        return (
            "[[hooks]]\n"
            'event = "SessionStart"\n'
            f'command = "{start_cmd}"\n'
            "timeout = 10\n\n"
            "[[hooks]]\n"
            'event = "UserPromptSubmit"\n'
            f'command = "{prompt_cmd}"\n'
            "timeout = 10\n\n"
            "[[hooks]]\n"
            'event = "Stop"\n'
            f'command = "{stop_cmd}"\n'
            "timeout = 10"
        )

    def install(
        self,
        home: Path,
        sync_script: Path,
        protocol_md: str,
        handoff_skill_md: str,
        dry_run: bool = False,
    ) -> List[str]:
        khome = self._kimi_home(home)
        cfg_path = khome / "config.toml"
        agents_path = khome / "AGENTS.md"
        skill_path = khome / "skills" / "handoff" / "SKILL.md"

        upsert_marked_block(
            cfg_path,
            self._build_toml_hooks_block(sync_script),
            marker_start=HASH_MARKER_START,
            marker_end=HASH_MARKER_END,
            separator="\n\n",
            dry_run=dry_run,
        )
        upsert_marked_block(agents_path, protocol_md, dry_run=dry_run)
        write_text(skill_path, handoff_skill_md, dry_run=dry_run)
        return [
            f"Kimi Code hooks    : {cfg_path} ([[hooks]])",
            f"Kimi Code rules    : {agents_path}",
            f"Kimi Code skill    : {skill_path}",
        ]

    def uninstall(self, home: Path, dry_run: bool = False) -> None:
        khome = self._kimi_home(home)
        remove_marked_block(
            khome / "config.toml",
            marker_start=HASH_MARKER_START,
            marker_end=HASH_MARKER_END,
            strip_trailing_hr=False,
            dry_run=dry_run,
        )
        remove_marked_block(khome / "AGENTS.md", dry_run=dry_run)
        skill_dir = khome / "skills" / "handoff"
        if skill_dir.exists():
            if dry_run:
                print(f"[dry-run] rm -rf {skill_dir}")
            else:
                shutil.rmtree(skill_dir)

    def doctor(self, home: Path) -> List[CheckResult]:
        khome = self._kimi_home(home)
        cfg_path = khome / "config.toml"
        agents_path = khome / "AGENTS.md"
        skill_path = khome / "skills" / "handoff" / "SKILL.md"

        results: List[CheckResult] = []
        if not cfg_path.exists():
            results.append(CheckResult("Kimi Code config.toml hooks", "FAIL", "config.toml missing"))
        else:
            txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
            ok = (
                "--agent kimi --event SessionStart" in txt
                and "--agent kimi --event PromptSync" in txt
                and "--agent kimi --event Stop" in txt
            )
            results.append(CheckResult("Kimi Code config.toml hooks", "OK" if ok else "FAIL", str(cfg_path)))

        agents_ok = agents_path.exists() and (
            "Cross-Agent Context Sync Protocol" in agents_path.read_text(encoding="utf-8", errors="ignore")
        )
        results.append(CheckResult("Kimi Code AGENTS.md protocol", "OK" if agents_ok else "FAIL", str(agents_path)))
        results.append(CheckResult("Kimi Code handoff skill", "OK" if skill_path.exists() else "FAIL", str(skill_path)))
        return results
