#!/usr/bin/env python3
"""Installer, diagnostics (`--doctor`), and uninstaller for codex-antigravity-sync.

Safely installs global cross-agent session & memory synchronization between
OpenAI Codex (Desktop App / CLI) and Google Antigravity without overwriting
existing user rules or hooks.
"""

import argparse
import json
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
MARKER_START = "<!-- codex-antigravity-sync:start -->"
MARKER_END = "<!-- codex-antigravity-sync:end -->"
PLUGIN_NAME = "cross-agent-sync"


def get_paths(home: Path) -> Dict[str, Path]:
    sync_home = home / ".agent-sync"
    agy_plugin = home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
    codex_home = home / ".codex"
    return {
        "home": home,
        "sync_home": sync_home,
        "sync_script": sync_home / "sync_context.py",
        "error_log": sync_home / "error.log",
        "agy_plugin": agy_plugin,
        "agy_plugin_json": agy_plugin / "plugin.json",
        "agy_hooks_json": agy_plugin / "hooks.json",
        "agy_rules_md": agy_plugin / "rules" / "AGENTS.md",
        "agy_handoff_skill": agy_plugin / "skills" / "handoff" / "SKILL.md",
        "codex_home": codex_home,
        "codex_hooks_json": codex_home / "hooks.json",
        "codex_config_toml": codex_home / "config.toml",
        "codex_agents_md": codex_home / "AGENTS.md",
        "codex_handoff_skill": codex_home / "skills" / "handoff" / "SKILL.md",
    }


def load_template(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def write_text(path: Path, content: str, dry_run: bool) -> None:
    if dry_run:
        print(f"[dry-run] write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build_codex_hook_entries(sync_script: Path) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    start_cmd = f"python3 {sync_script} --agent codex --event SessionStart"
    stop_cmd = f"python3 {sync_script} --agent codex --event Stop"
    start_group = {
        "matcher": "startup|resume|clear|compact|fork",
        "hooks": [{"type": "command", "command": start_cmd, "timeout": 10}],
    }
    stop_group = {
        "hooks": [{"type": "command", "command": stop_cmd, "timeout": 10}],
    }
    return start_group, stop_group


def is_our_codex_group(group: Any) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    if not isinstance(hooks, list):
        return False
    return any(
        isinstance(h, dict) and "sync_context.py" in str(h.get("command", ""))
        for h in hooks
    )


def merge_codex_hooks(hooks_path: Path, sync_script: Path, dry_run: bool) -> None:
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
        data["description"] = "Cross-agent context sync between Codex Desktop App and Antigravity"

    hooks_map = data.get("hooks")
    if not isinstance(hooks_map, dict):
        hooks_map = {}

    start_group, stop_group = build_codex_hook_entries(sync_script)

    for event_name, new_group in (("SessionStart", start_group), ("Stop", stop_group)):
        existing = hooks_map.get(event_name)
        if not isinstance(existing, list):
            existing = []
        filtered = [g for g in existing if not is_our_codex_group(g)]
        filtered.append(new_group)
        hooks_map[event_name] = filtered

    data["hooks"] = hooks_map
    write_text(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry_run)


def upsert_marked_block(md_path: Path, protocol_text: str, dry_run: bool) -> None:
    block = f"{MARKER_START}\n{protocol_text.strip()}\n{MARKER_END}\n"
    if md_path.exists():
        existing = md_path.read_text(encoding="utf-8")
        if MARKER_START in existing and MARKER_END in existing:
            pre = existing.split(MARKER_START, 1)[0].rstrip()
            post = existing.split(MARKER_END, 1)[1].lstrip()
            pieces = [p for p in (pre, block.strip(), post) if p]
            updated = "\n\n".join(pieces) + "\n"
        else:
            sep = "\n\n---\n\n" if existing.strip() else ""
            updated = existing.rstrip() + sep + block
    else:
        updated = block
    write_text(md_path, updated, dry_run)


def remove_marked_block(md_path: Path, dry_run: bool) -> None:
    if not md_path.exists():
        return
    existing = md_path.read_text(encoding="utf-8")
    if MARKER_START not in existing or MARKER_END not in existing:
        return
    pre = existing.split(MARKER_START, 1)[0].rstrip()
    if pre.endswith("---"):
        pre = pre[:-3].rstrip()
    post = existing.split(MARKER_END, 1)[1].lstrip()
    pieces = [p for p in (pre, post) if p]
    updated = ("\n\n".join(pieces) + "\n") if pieces else ""
    write_text(md_path, updated, dry_run)


def install(home: Path, dry_run: bool = False) -> None:
    paths = get_paths(home)
    sync_src = REPO_ROOT / "scripts" / "sync_context.py"
    protocol_md = load_template("templates/AGENTS_PROTOCOL.md")
    handoff_skill_md = load_template("skills/handoff/SKILL.md")

    # 1. Install shared sync engine
    if dry_run:
        print(f"[dry-run] copy {sync_src} -> {paths['sync_script']}")
    else:
        paths["sync_home"].mkdir(parents=True, exist_ok=True)
        shutil.copy2(sync_src, paths["sync_script"])
        mode = paths["sync_script"].stat().st_mode
        paths["sync_script"].chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # 2. Install Antigravity global plugin
    plugin_json = {
        "name": PLUGIN_NAME,
        "description": "Global cross-agent context synchronization between Antigravity and Codex Desktop App via workspace .agent-context/ files and lifecycle hooks.",
    }
    agy_hooks_json = {
        PLUGIN_NAME: {
            "enabled": True,
            "SessionStart": [
                {
                    "type": "command",
                    "command": f"python3 {paths['sync_script']} --agent agy --event SessionStart",
                    "timeout": 10,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": f"python3 {paths['sync_script']} --agent agy --event Stop",
                    "timeout": 10,
                }
            ],
        }
    }
    write_text(paths["agy_plugin_json"], json.dumps(plugin_json, ensure_ascii=False, indent=2) + "\n", dry_run)
    write_text(paths["agy_hooks_json"], json.dumps(agy_hooks_json, ensure_ascii=False, indent=2) + "\n", dry_run)
    write_text(paths["agy_rules_md"], protocol_md.strip() + "\n", dry_run)
    write_text(paths["agy_handoff_skill"], handoff_skill_md, dry_run)

    # 3. Install Codex global hooks, rules, and handoff skill
    merge_codex_hooks(paths["codex_hooks_json"], paths["sync_script"], dry_run)
    upsert_marked_block(paths["codex_agents_md"], protocol_md, dry_run)
    write_text(paths["codex_handoff_skill"], handoff_skill_md, dry_run)

    print("Installation complete!")
    print(f"  - Sync engine       : {paths['sync_script']}")
    print(f"  - Antigravity plugin: {paths['agy_plugin']}")
    print(f"  - Codex hooks       : {paths['codex_hooks_json']}")
    print(f"  - Codex rules       : {paths['codex_agents_md']}")
    print(f"  - Codex skill       : {paths['codex_handoff_skill']}")
    print()
    print("Next step (one-time):")
    print("  Open Codex Desktop App -> Settings -> Hooks and trust the new ~/.codex/hooks.json entries.")
    print("  Keep Codex in Local mode (not Worktree mode) when switching back and forth with Antigravity.")


def uninstall(home: Path, dry_run: bool = False) -> None:
    paths = get_paths(home)

    # 1. Remove Antigravity plugin dir
    if paths["agy_plugin"].exists():
        if dry_run:
            print(f"[dry-run] rm -rf {paths['agy_plugin']}")
        else:
            shutil.rmtree(paths["agy_plugin"])

    # 2. Remove our entries from Codex hooks.json
    hooks_path = paths["codex_hooks_json"]
    if hooks_path.exists():
        try:
            data = json.loads(hooks_path.read_text(encoding="utf-8"))
            hooks_map = data.get("hooks") if isinstance(data, dict) else None
            if isinstance(hooks_map, dict):
                for event_name in list(hooks_map.keys()):
                    entries = hooks_map.get(event_name)
                    if isinstance(entries, list):
                        remaining = [g for g in entries if not is_our_codex_group(g)]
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
                    write_text(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry_run)
        except Exception as e:
            print(f"[warn] Skipped cleaning {hooks_path}: {e}")

    # 3. Remove marked block from Codex AGENTS.md
    remove_marked_block(paths["codex_agents_md"], dry_run)

    # 4. Remove Codex handoff skill
    codex_skill_dir = paths["codex_handoff_skill"].parent
    if codex_skill_dir.exists():
        if dry_run:
            print(f"[dry-run] rm -rf {codex_skill_dir}")
        else:
            shutil.rmtree(codex_skill_dir)

    # 5. Remove sync engine
    if paths["sync_script"].exists():
        if dry_run:
            print(f"[dry-run] rm {paths['sync_script']}")
        else:
            paths["sync_script"].unlink()

    print("Uninstall complete. Workspace `.agent-context/` files were left untouched.")


def doctor(home: Path) -> int:
    paths = get_paths(home)
    issues: List[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        icon = "OK" if ok else "FAIL"
        suffix = f" ({detail})" if detail else ""
        print(f"[{icon}] {label}{suffix}")
        if not ok:
            issues.append(label)

    check("Python >= 3.9", sys.version_info >= (3, 9), sys.version.split()[0])
    check("Sync script exists", paths["sync_script"].exists(), str(paths["sync_script"]))
    check("Sync script executable", os.access(paths["sync_script"], os.X_OK))

    for key, label in (
        ("agy_plugin_json", "Antigravity plugin.json"),
        ("agy_hooks_json", "Antigravity hooks.json"),
        ("codex_hooks_json", "Codex hooks.json"),
    ):
        p = paths[key]
        if not p.exists():
            check(label, False, "missing")
        else:
            try:
                json.loads(p.read_text(encoding="utf-8"))
                check(label, True, str(p))
            except Exception as e:
                check(label, False, f"invalid JSON: {e}")

    check("Antigravity global rules", paths["agy_rules_md"].exists(), str(paths["agy_rules_md"]))
    check("Antigravity handoff skill", paths["agy_handoff_skill"].exists(), str(paths["agy_handoff_skill"]))
    check("Codex handoff skill", paths["codex_handoff_skill"].exists(), str(paths["codex_handoff_skill"]))

    codex_agents_ok = paths["codex_agents_md"].exists() and (
        "Cross-Agent Context Sync Protocol" in paths["codex_agents_md"].read_text(encoding="utf-8", errors="ignore")
    )
    check("Codex AGENTS.md protocol", codex_agents_ok, str(paths["codex_agents_md"]))

    if paths["codex_config_toml"].exists():
        toml_txt = paths["codex_config_toml"].read_text(encoding="utf-8", errors="ignore")
        trusted_start = "hooks.json:session_start" in toml_txt
        trusted_stop = "hooks.json:stop" in toml_txt
        if trusted_start and trusted_stop:
            print("[OK] Codex hooks trusted in config.toml")
        else:
            print("[WARN] Codex hooks not yet trusted in config.toml -> open Codex Settings > Hooks to approve")
    else:
        print("[INFO] ~/.codex/config.toml not found (Codex not configured yet)")

    if paths["error_log"].exists() and paths["error_log"].stat().st_size > 0:
        print(f"[WARN] Non-empty error log found at {paths['error_log']}")
    else:
        print("[OK] No hook errors recorded")

    return 1 if issues else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Install, verify, or uninstall codex-antigravity-sync globally."
    )
    parser.add_argument("--doctor", action="store_true", help="Verify installation and trust status")
    parser.add_argument("--uninstall", action="store_true", help="Remove global hooks, plugin, and rules block")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    parser.add_argument("--home", type=Path, default=Path.home(), help="Override target home directory (for testing)")
    args = parser.parse_args()

    home = args.home.expanduser().resolve()
    if args.doctor:
        sys.exit(doctor(home))
    if args.uninstall:
        uninstall(home, dry_run=args.dry_run)
        return
    install(home, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
