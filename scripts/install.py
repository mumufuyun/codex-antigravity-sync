#!/usr/bin/env python3
"""Multi-agent installer, diagnostics (`--doctor`), and uninstaller for codex-antigravity-sync.

Auto-detects installed agents on the user's machine (Antigravity, Codex,
Kimi Code, DeepSeek Harness) or targets an explicit list via `--agents`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import List

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters import BUILTIN_ADAPTERS, detect_installed_adapters, resolve_adapters  # noqa: E402


def load_template(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def sync_engine_files(home: Path, dry_run: bool) -> Path:
    sync_home = home / ".agent-sync"
    sync_script = sync_home / "sync_context.py"
    src_script = SCRIPT_DIR / "sync_context.py"
    src_adapters = SCRIPT_DIR / "adapters"
    dst_adapters = sync_home / "adapters"

    if dry_run:
        print(f"[dry-run] copy {src_script} -> {sync_script}")
        print(f"[dry-run] sync {src_adapters} -> {dst_adapters}")
        return sync_script

    sync_home.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_script, sync_script)
    mode = sync_script.stat().st_mode
    sync_script.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if dst_adapters.exists():
        shutil.rmtree(dst_adapters)
    shutil.copytree(src_adapters, dst_adapters, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return sync_script


def cmd_list(home: Path) -> None:
    print("Supported built-in adapters:")
    for adapter in BUILTIN_ADAPTERS:
        status = "detected" if adapter.is_installed(home) else "not detected"
        aliases = f" (aliases: {', '.join(adapter.aliases)})" if adapter.aliases else ""
        print(f"  - {adapter.name:<6} {adapter.display_name:<18} [{status}]{aliases}")


def cmd_install(home: Path, agents_spec: str | None, dry_run: bool) -> None:
    adapters = resolve_adapters(agents_spec, home)
    sync_script = sync_engine_files(home, dry_run=dry_run)
    protocol_md = load_template("templates/AGENTS_PROTOCOL.md")
    handoff_skill_md = load_template("skills/handoff/SKILL.md")

    print(f"Installing cross-agent sync for: {', '.join(a.display_name for a in adapters)}")
    print(f"  - Sync engine      : {sync_script}")

    for adapter in adapters:
        lines = adapter.install(
            home=home,
            sync_script=sync_script,
            protocol_md=protocol_md,
            handoff_skill_md=handoff_skill_md,
            dry_run=dry_run,
        )
        for ln in lines:
            print(f"  - {ln}")

    names = {a.name for a in adapters}
    print("\nPost-install notes:")
    if "codex" in names:
        print("  * Codex Desktop App: open Settings -> Hooks to trust ~/.codex/hooks.json (keep Local mode, not Worktree).")
    if "agy" in names:
        print("  * Antigravity      : plugin auto-loads on next session (toggle anytime in Settings -> Plugins).")
    if "kimi" in names:
        print("  * Kimi Code        : restart / open a new session so ~/.kimi-code/config.toml [[hooks]] takes effect.")
    if "dsh" in names:
        print("  * DeepSeek Harness : restart DeepSeek Harness so cordis.patch.yml loads @deepseek-ai/dsh-hooks-codex.")


def cmd_uninstall(home: Path, agents_spec: str | None, dry_run: bool) -> None:
    adapters = resolve_adapters(agents_spec or "all", home)
    for adapter in adapters:
        adapter.uninstall(home=home, dry_run=dry_run)

    # Only remove shared engine when uninstalling all adapters
    if not agents_spec or agents_spec.strip().lower() in ("all", "auto"):
        sync_home = home / ".agent-sync"
        for target in (sync_home / "sync_context.py", sync_home / "adapters"):
            if target.exists():
                if dry_run:
                    print(f"[dry-run] rm -rf {target}")
                elif target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()

    print(f"Uninstall complete for: {', '.join(a.display_name for a in adapters)}")
    print("Workspace `.agent-context/` files were left untouched.")


def cmd_doctor(home: Path, agents_spec: str | None) -> int:
    adapters = resolve_adapters(agents_spec, home)
    sync_home = home / ".agent-sync"
    sync_script = sync_home / "sync_context.py"
    error_log = sync_home / "error.log"

    failures: List[str] = []

    def report(label: str, status: str, detail: str = "") -> None:
        suffix = f" ({detail})" if detail else ""
        print(f"[{status}] {label}{suffix}")
        if status == "FAIL":
            failures.append(label)

    report("Python >= 3.9", "OK" if sys.version_info >= (3, 9) else "FAIL", sys.version.split()[0])
    report("Sync engine", "OK" if sync_script.exists() else "FAIL", str(sync_script))
    report("Sync engine executable", "OK" if os.access(sync_script, os.X_OK) else "FAIL")
    report("Adapters bundle", "OK" if (sync_home / "adapters").is_dir() else "FAIL", str(sync_home / "adapters"))

    for adapter in adapters:
        for chk in adapter.doctor(home):
            report(chk.label, chk.status, chk.detail)

    if error_log.exists() and error_log.stat().st_size > 0:
        report("Hook error log", "WARN", f"non-empty: {error_log}")
    else:
        report("Hook error log", "OK", "no errors recorded")

    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Install, verify, or uninstall universal cross-agent context sync."
    )
    parser.add_argument(
        "--agents",
        default=None,
        help="Comma-separated adapters (e.g. agy,codex,kimi,dsh), 'auto' (default), or 'all'",
    )
    parser.add_argument("--list", action="store_true", help="List built-in adapters and auto-detection status")
    parser.add_argument("--doctor", action="store_true", help="Verify installation health and trust status")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed hooks, rules blocks, and skills")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    parser.add_argument("--home", type=Path, default=Path.home(), help="Override target home directory (for testing)")
    args = parser.parse_args()

    home = args.home.expanduser().resolve()
    if args.list:
        cmd_list(home)
        return
    if args.doctor:
        sys.exit(cmd_doctor(home, args.agents))
    if args.uninstall:
        cmd_uninstall(home, args.agents, dry_run=args.dry_run)
        return
    cmd_install(home, args.agents, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
