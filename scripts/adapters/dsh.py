"""DeepSeek Harness (dsh / Desktop App) adapter (~/.dsh/).

Uses the official built-in `@deepseek-ai/dsh-hooks-codex` bridge plugin mounted
via `~/.dsh/profiles/<profile>/cordis.patch.yml`, pointing to `~/.dsh/hooks.json`.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List

from .base import (
    CheckResult,
    HASH_MARKER_END,
    HASH_MARKER_START,
    merge_codex_style_hooks,
    remove_codex_style_hooks,
    remove_marked_block,
    upsert_marked_block,
    write_text,
)
from .codex import CodexAdapter


class DeepSeekHarnessAdapter(CodexAdapter):
    name = "dsh"
    aliases = ("deepseek", "deepseek-harness")
    display_name = "DeepSeek Harness"

    def _dsh_home(self, home: Path) -> Path:
        return home / ".dsh"

    def _profile_patch_files(self, home: Path) -> List[Path]:
        profiles_dir = self._dsh_home(home) / "profiles"
        if profiles_dir.exists():
            found = sorted(
                p / "cordis.patch.yml"
                for p in profiles_dir.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            )
            if found:
                return found
        return [profiles_dir / "desktop" / "cordis.patch.yml"]

    def _build_cordis_patch_block(self, hooks_path: Path) -> str:
        return (
            "- insert:\n"
            "    - id: cross-agent-sync-hooks\n"
            '      name: "@deepseek-ai/dsh-hooks-codex"\n'
            "      config:\n"
            f"        configPath: {hooks_path}"
        )

    def _upsert_cordis_patch(self, patch_path: Path, hooks_path: Path, dry_run: bool) -> None:
        block = f"{HASH_MARKER_START}\n{self._build_cordis_patch_block(hooks_path)}\n{HASH_MARKER_END}\n"
        if patch_path.exists():
            existing = patch_path.read_text(encoding="utf-8")
            if HASH_MARKER_START in existing and HASH_MARKER_END in existing:
                pre = existing.split(HASH_MARKER_START, 1)[0].rstrip()
                post = existing.split(HASH_MARKER_END, 1)[1].lstrip()
                pieces = [p for p in (pre, block.strip(), post) if p]
                updated = "\n\n".join(pieces) + "\n"
            else:
                # Handle empty `[]` YAML patch file cleanly
                non_comment = [
                    ln.strip()
                    for ln in existing.splitlines()
                    if ln.strip() and not ln.strip().startswith("#")
                ]
                if non_comment == ["[]"]:
                    comments = [ln for ln in existing.splitlines() if ln.strip().startswith("#")]
                    prefix = ("\n".join(comments) + "\n") if comments else ""
                    updated = prefix + block
                else:
                    sep = "\n" if existing.endswith("\n") else "\n\n"
                    updated = (existing + sep + block) if existing.strip() else block
        else:
            updated = block
        write_text(patch_path, updated, dry_run=dry_run)

    def _remove_cordis_patch(self, patch_path: Path, dry_run: bool) -> None:
        if not patch_path.exists():
            return
        existing = patch_path.read_text(encoding="utf-8")
        if HASH_MARKER_START not in existing or HASH_MARKER_END not in existing:
            return
        pre = existing.split(HASH_MARKER_START, 1)[0].rstrip()
        post = existing.split(HASH_MARKER_END, 1)[1].lstrip()
        pieces = [p for p in (pre, post) if p]
        body = "\n\n".join(pieces)
        non_comment = [
            ln.strip()
            for ln in body.splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        if not non_comment:
            updated = (body + "\n[]\n") if body else "[]\n"
        else:
            updated = body + "\n"
        write_text(patch_path, updated, dry_run=dry_run)

    def is_installed(self, home: Path) -> bool:
        return self._dsh_home(home).exists()

    def install(
        self,
        home: Path,
        sync_script: Path,
        protocol_md: str,
        handoff_skill_md: str,
        dry_run: bool = False,
    ) -> List[str]:
        dhome = self._dsh_home(home)
        hooks_path = dhome / "hooks.json"
        agents_path = dhome / "AGENTS.md"
        skill_path = dhome / "skills" / "handoff" / "SKILL.md"

        merge_codex_style_hooks(
            hooks_path=hooks_path,
            sync_script=sync_script,
            agent_name=self.name,
            description="Cross-agent context sync for DeepSeek Harness",
            dry_run=dry_run,
        )
        upsert_marked_block(agents_path, protocol_md, dry_run=dry_run)
        write_text(skill_path, handoff_skill_md, dry_run=dry_run)

        summary = [
            f"DSH hooks          : {hooks_path}",
            f"DSH rules          : {agents_path}",
            f"DSH handoff skill  : {skill_path}",
        ]
        for patch_path in self._profile_patch_files(home):
            self._upsert_cordis_patch(patch_path, hooks_path, dry_run=dry_run)
            summary.append(f"DSH Cordis patch   : {patch_path}")
        return summary

    def uninstall(self, home: Path, dry_run: bool = False) -> None:
        dhome = self._dsh_home(home)
        remove_codex_style_hooks(dhome / "hooks.json", self.name, dry_run=dry_run)
        remove_marked_block(dhome / "AGENTS.md", dry_run=dry_run)
        for patch_path in self._profile_patch_files(home):
            self._remove_cordis_patch(patch_path, dry_run=dry_run)
        skill_dir = dhome / "skills" / "handoff"
        if skill_dir.exists():
            if dry_run:
                print(f"[dry-run] rm -rf {skill_dir}")
            else:
                shutil.rmtree(skill_dir)

    def doctor(self, home: Path) -> List[CheckResult]:
        dhome = self._dsh_home(home)
        hooks_path = dhome / "hooks.json"
        agents_path = dhome / "AGENTS.md"
        skill_path = dhome / "skills" / "handoff" / "SKILL.md"

        results: List[CheckResult] = []
        if not hooks_path.exists():
            results.append(CheckResult("DSH hooks.json", "FAIL", "missing"))
        else:
            try:
                json.loads(hooks_path.read_text(encoding="utf-8"))
                results.append(CheckResult("DSH hooks.json", "OK", str(hooks_path)))
            except Exception as e:
                results.append(CheckResult("DSH hooks.json", "FAIL", f"invalid JSON: {e}"))

        for patch_path in self._profile_patch_files(home):
            ok = patch_path.exists() and (
                "cross-agent-sync-hooks" in patch_path.read_text(encoding="utf-8", errors="ignore")
            )
            results.append(
                CheckResult(f"DSH Cordis patch ({patch_path.parent.name})", "OK" if ok else "FAIL", str(patch_path))
            )

        agents_ok = agents_path.exists() and (
            "Cross-Agent Context Sync Protocol" in agents_path.read_text(encoding="utf-8", errors="ignore")
        )
        results.append(CheckResult("DSH AGENTS.md protocol", "OK" if agents_ok else "FAIL", str(agents_path)))
        results.append(CheckResult("DSH handoff skill", "OK" if skill_path.exists() else "FAIL", str(skill_path)))
        return results
