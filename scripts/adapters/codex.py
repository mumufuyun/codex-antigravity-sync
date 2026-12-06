"""OpenAI Codex (Desktop App / CLI) adapter."""

from __future__ import annotations

import datetime
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import (
    BaseAdapter,
    CheckResult,
    MAX_ASSISTANT_SNIPPET_CHARS,
    MAX_USER_SNIPPET_CHARS,
    TAIL_READ_BYTES,
    TurnSummary,
    WIDE_TAIL_READ_BYTES,
    clean_text,
    merge_codex_style_hooks,
    normalize_workspace_relpath,
    read_tail_jsonl,
    remove_codex_style_hooks,
    remove_marked_block,
    upsert_marked_block,
    write_text,
)

PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+)$", re.M)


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
    return any(
        t.startswith(pref)
        for pref in (
            "# AGENTS.md instructions",
            "<environment_context>",
            "<permissions instructions>",
            "<INSTRUCTIONS>",
        )
    )


def resolve_codex_transcript_path(payload: Dict[str, Any], home: Path) -> Optional[str]:
    tp = payload.get("transcript_path")
    if isinstance(tp, str) and tp.strip() and Path(tp).expanduser().exists():
        return tp.strip()
    sess_id = str(payload.get("session_id") or "").strip()
    if not sess_id:
        return None
    sessions_root = home / ".codex" / "sessions"
    if not sessions_root.exists():
        return None
    today = datetime.date.today()
    for delta in (0, 1):
        d = today - datetime.timedelta(days=delta)
        day_dir = sessions_root / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.day:02d}"
        if day_dir.exists():
            matches = sorted(day_dir.glob(f"*{sess_id}*.jsonl"))
            if matches:
                return str(matches[-1])
    return None


class CodexAdapter(BaseAdapter):
    name = "codex"
    aliases = ("codex-cli", "codex-desktop")
    display_name = "Codex"

    def extract_turn(self, payload: Dict[str, Any], workspace: Path, home: Path) -> TurnSummary:
        sess_id = str(payload.get("session_id") or "unknown")
        short_id = sess_id[:8]
        assistant_text = str(payload.get("last_assistant_message") or "")
        user_text = ""

        tp = resolve_codex_transcript_path(payload, home)
        records = read_tail_jsonl(tp, TAIL_READ_BYTES)

        def scan(recs: List[Dict[str, Any]]) -> None:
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

        scan(records)
        if not user_text and tp:
            records = read_tail_jsonl(tp, WIDE_TAIL_READ_BYTES)
            scan(records)

        # Extract edited files from the latest turn's tool calls
        turn_records: List[Dict[str, Any]] = []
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

        changed: List[str] = []
        seen = set()

        def add_path(raw: str) -> None:
            rel = normalize_workspace_relpath(raw, workspace)
            if rel and rel not in seen:
                seen.add(rel)
                changed.append(rel)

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
                    for m in PATCH_FILE_RE.finditer(inp):
                        add_path(m.group(1).strip())
            elif ptype == "function_call" and any(w in name.lower() for w in ("write", "edit", "patch", "save")):
                raw_args = pl.get("arguments")
                if isinstance(raw_args, str):
                    try:
                        args_obj = json.loads(raw_args)
                        if isinstance(args_obj, dict):
                            for k in ("path", "file_path", "target_file", "Path"):
                                if isinstance(args_obj.get(k), str):
                                    add_path(args_obj[k])
                                    break
                    except Exception:
                        pass

        return TurnSummary(
            session_short_id=short_id,
            user_prompt=clean_text(user_text, MAX_USER_SNIPPET_CHARS),
            assistant_summary=clean_text(assistant_text, MAX_ASSISTANT_SNIPPET_CHARS),
            changed_files=changed[:12],
        )

    def is_installed(self, home: Path) -> bool:
        return (home / ".codex").exists()

    def install(
        self,
        home: Path,
        sync_script: Path,
        protocol_md: str,
        handoff_skill_md: str,
        dry_run: bool = False,
    ) -> List[str]:
        codex_home = home / ".codex"
        hooks_path = codex_home / "hooks.json"
        agents_path = codex_home / "AGENTS.md"
        skill_path = codex_home / "skills" / "handoff" / "SKILL.md"

        merge_codex_style_hooks(
            hooks_path=hooks_path,
            sync_script=sync_script,
            agent_name=self.name,
            description="Cross-agent context sync for Codex",
            dry_run=dry_run,
        )
        upsert_marked_block(agents_path, protocol_md, dry_run=dry_run)
        write_text(skill_path, handoff_skill_md, dry_run=dry_run)
        return [
            f"Codex hooks        : {hooks_path}",
            f"Codex rules        : {agents_path}",
            f"Codex handoff skill: {skill_path}",
        ]

    def uninstall(self, home: Path, dry_run: bool = False) -> None:
        codex_home = home / ".codex"
        remove_codex_style_hooks(codex_home / "hooks.json", self.name, dry_run=dry_run)
        remove_marked_block(codex_home / "AGENTS.md", dry_run=dry_run)
        skill_dir = codex_home / "skills" / "handoff"
        if skill_dir.exists():
            if dry_run:
                print(f"[dry-run] rm -rf {skill_dir}")
            else:
                shutil.rmtree(skill_dir)

    def doctor(self, home: Path) -> List[CheckResult]:
        codex_home = home / ".codex"
        hooks_path = codex_home / "hooks.json"
        agents_path = codex_home / "AGENTS.md"
        skill_path = codex_home / "skills" / "handoff" / "SKILL.md"
        config_toml = codex_home / "config.toml"

        results: List[CheckResult] = []
        if not hooks_path.exists():
            results.append(CheckResult("Codex hooks.json", "FAIL", "missing"))
        else:
            try:
                json.loads(hooks_path.read_text(encoding="utf-8"))
                results.append(CheckResult("Codex hooks.json", "OK", str(hooks_path)))
            except Exception as e:
                results.append(CheckResult("Codex hooks.json", "FAIL", f"invalid JSON: {e}"))

        agents_ok = agents_path.exists() and (
            "Cross-Agent Context Sync Protocol" in agents_path.read_text(encoding="utf-8", errors="ignore")
        )
        results.append(CheckResult("Codex AGENTS.md protocol", "OK" if agents_ok else "FAIL", str(agents_path)))
        results.append(CheckResult("Codex handoff skill", "OK" if skill_path.exists() else "FAIL", str(skill_path)))

        if config_toml.exists():
            toml_txt = config_toml.read_text(encoding="utf-8", errors="ignore")
            trusted_start = "hooks.json:session_start" in toml_txt
            trusted_prompt = "hooks.json:user_prompt_submit" in toml_txt
            trusted_stop = "hooks.json:stop" in toml_txt
            if trusted_start and trusted_prompt and trusted_stop:
                results.append(CheckResult("Codex hooks trust state", "OK", "all 3 hooks trusted in config.toml"))
            else:
                missing = [
                    name
                    for name, ok in (
                        ("SessionStart", trusted_start),
                        ("UserPromptSubmit", trusted_prompt),
                        ("Stop", trusted_stop),
                    )
                    if not ok
                ]
                results.append(
                    CheckResult(
                        "Codex hooks trust state",
                        "WARN",
                        f"pending trust for {', '.join(missing)} -> open Codex Settings -> Hooks to approve",
                    )
                )
        else:
            results.append(CheckResult("Codex config.toml", "INFO", "not found yet"))

        return results
