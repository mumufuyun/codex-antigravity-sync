"""Antigravity adapter (native global plugin under ~/.gemini/config/plugins/cross-agent-sync/)."""

from __future__ import annotations

import json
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
    clean_text,
    normalize_workspace_relpath,
    read_tail_jsonl,
    unquote_arg,
    write_text,
)

PLUGIN_NAME = "cross-agent-sync"
WRITE_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}


class AntigravityAdapter(BaseAdapter):
    name = "agy"
    aliases = ("antigravity",)
    display_name = "Antigravity"

    def resolve_cwd(self, payload: Dict[str, Any]) -> Optional[str]:
        cwd = super().resolve_cwd(payload)
        if cwd:
            return cwd
        ws = payload.get("workspacePaths")
        if isinstance(ws, list) and ws and isinstance(ws[0], str) and ws[0].strip():
            return ws[0].strip()
        return None

    def should_skip_stop(self, payload: Dict[str, Any]) -> bool:
        return bool(payload.get("continuationActive"))

    def extract_turn(self, payload: Dict[str, Any], workspace: Path, home: Path) -> TurnSummary:
        conv_id = str(payload.get("conversationId") or "unknown")
        short_id = conv_id[:8]
        user_text = str(payload.get("lastUserInput") or "")
        assistant_text = ""

        records = read_tail_jsonl(payload.get("transcriptPath"), TAIL_READ_BYTES)
        for rec in reversed(records):
            rtype = rec.get("type")
            content = rec.get("content")
            if not assistant_text and rtype == "PLANNER_RESPONSE" and isinstance(content, str) and content.strip():
                assistant_text = content
            if not user_text and rtype == "USER_INPUT" and isinstance(content, str) and content.strip():
                user_text = content
            if user_text and assistant_text:
                break

        # Extract edited files from the current turn's tool calls
        turn_records: List[Dict[str, Any]] = []
        for rec in reversed(records):
            turn_records.append(rec)
            if rec.get("type") == "USER_INPUT":
                break

        changed: List[str] = []
        seen = set()
        for rec in reversed(turn_records):
            tcs = rec.get("tool_calls")
            if not isinstance(tcs, list):
                continue
            for tc in tcs:
                if not isinstance(tc, dict) or tc.get("name") not in WRITE_TOOLS:
                    continue
                args = tc.get("args")
                if not isinstance(args, dict):
                    continue
                for k in ("Path", "TargetFile", "path", "file_path"):
                    if k in args:
                        rel = normalize_workspace_relpath(unquote_arg(args[k]), workspace)
                        if rel and rel not in seen:
                            seen.add(rel)
                            changed.append(rel)
                        break

        return TurnSummary(
            session_short_id=short_id,
            user_prompt=clean_text(user_text, MAX_USER_SNIPPET_CHARS),
            assistant_summary=clean_text(assistant_text, MAX_ASSISTANT_SNIPPET_CHARS),
            changed_files=changed[:12],
        )

    def format_session_start(self, context_text: Optional[str]) -> Optional[str]:
        if not context_text:
            return "{}"
        return json.dumps(
            {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": context_text,
                        }
                    }
                ]
            },
            ensure_ascii=False,
        )

    def format_prompt_sync(self, context_text: Optional[str]) -> Optional[str]:
        return self.format_session_start(context_text)

    def format_stop_output(self) -> Optional[str]:
        return "{}"

    def _plugin_dir(self, home: Path) -> Path:
        return home / ".gemini" / "config" / "plugins" / PLUGIN_NAME

    def is_installed(self, home: Path) -> bool:
        return (home / ".gemini" / "config").exists() or (home / ".gemini" / "antigravity").exists()

    def install(
        self,
        home: Path,
        sync_script: Path,
        protocol_md: str,
        handoff_skill_md: str,
        dry_run: bool = False,
    ) -> List[str]:
        pdir = self._plugin_dir(home)
        plugin_json = {
            "name": PLUGIN_NAME,
            "description": "Global cross-agent context synchronization across Antigravity, Codex, Kimi Code, DeepSeek Harness, and custom adapters.",
        }
        hooks_json = {
            PLUGIN_NAME: {
                "enabled": True,
                "SessionStart": [
                    {
                        "type": "command",
                        "command": f"python3 {sync_script} --agent agy --event SessionStart",
                        "timeout": 10,
                    }
                ],
                "PreInvocation": [
                    {
                        "type": "command",
                        "command": f"python3 {sync_script} --agent agy --event PromptSync",
                        "timeout": 10,
                    }
                ],
                "Stop": [
                    {
                        "type": "command",
                        "command": f"python3 {sync_script} --agent agy --event Stop",
                        "timeout": 10,
                    }
                ],
            }
        }
        write_text(pdir / "plugin.json", json.dumps(plugin_json, ensure_ascii=False, indent=2) + "\n", dry_run)
        write_text(pdir / "hooks.json", json.dumps(hooks_json, ensure_ascii=False, indent=2) + "\n", dry_run)
        write_text(pdir / "rules" / "AGENTS.md", protocol_md.strip() + "\n", dry_run)
        write_text(pdir / "skills" / "handoff" / "SKILL.md", handoff_skill_md, dry_run)
        return [f"Antigravity plugin : {pdir}"]

    def uninstall(self, home: Path, dry_run: bool = False) -> None:
        pdir = self._plugin_dir(home)
        if pdir.exists():
            if dry_run:
                print(f"[dry-run] rm -rf {pdir}")
            else:
                shutil.rmtree(pdir)

    def doctor(self, home: Path) -> List[CheckResult]:
        pdir = self._plugin_dir(home)
        results: List[CheckResult] = []
        for fname in ("plugin.json", "hooks.json"):
            p = pdir / fname
            if not p.exists():
                results.append(CheckResult(f"Antigravity {fname}", "FAIL", "missing"))
            else:
                try:
                    json.loads(p.read_text(encoding="utf-8"))
                    results.append(CheckResult(f"Antigravity {fname}", "OK", str(p)))
                except Exception as e:
                    results.append(CheckResult(f"Antigravity {fname}", "FAIL", f"invalid JSON: {e}"))

        rules_p = pdir / "rules" / "AGENTS.md"
        results.append(CheckResult("Antigravity global rules", "OK" if rules_p.exists() else "FAIL", str(rules_p)))
        skill_p = pdir / "skills" / "handoff" / "SKILL.md"
        results.append(CheckResult("Antigravity handoff skill", "OK" if skill_p.exists() else "FAIL", str(skill_p)))
        return results
