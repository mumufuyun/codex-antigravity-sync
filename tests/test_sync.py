#!/usr/bin/env python3
"""End-to-end automated tests for multi-agent sync (Antigravity, Codex, Kimi Code, DeepSeek Harness)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = REPO_ROOT / "scripts" / "sync_context.py"
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.py"


class TestMultiAgentSync(unittest.TestCase):
    def test_installer_auto_detect_merge_doctor_uninstall_all_4_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_home.mkdir()

            # Pre-seed all 4 tools with existing configs to verify auto-detect & non-destructive merge
            (fake_home / ".gemini" / "config").mkdir(parents=True)

            codex_dir = fake_home / ".codex"
            codex_dir.mkdir()
            (codex_dir / "AGENTS.md").write_text("1. Existing Codex rule\n", encoding="utf-8")
            (codex_dir / "hooks.json").write_text(
                json.dumps(
                    {
                        "hooks": {
                            "PreToolUse": [
                                {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo keep"}]}
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )

            kimi_dir = fake_home / ".kimi-code"
            kimi_dir.mkdir()
            (kimi_dir / "config.toml").write_text(
                'default_model = "kimi-code/k3"\n\n[models."kimi-code/k3"]\nmodel = "k3"\n',
                encoding="utf-8",
            )

            dsh_profile = fake_home / ".dsh" / "profiles" / "desktop"
            dsh_profile.mkdir(parents=True)
            (dsh_profile / "cordis.patch.yml").write_text(
                "- id: ui-chat\n  name: '@deepseek-ai/dsh-client-ui-chat'\n  config:\n    transcriptView: standard\n",
                encoding="utf-8",
            )

            # 1. Auto-detect install all 4 tools
            res = subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            for label in ("Antigravity", "Codex", "Kimi Code", "DeepSeek Harness"):
                self.assertIn(label, res.stdout)

            # Verify non-destructive merges
            self.assertIn("1. Existing Codex rule", (codex_dir / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn("default_model = \"kimi-code/k3\"", (kimi_dir / "config.toml").read_text(encoding="utf-8"))
            self.assertIn("--agent kimi --event SessionStart", (kimi_dir / "config.toml").read_text(encoding="utf-8"))
            patch_txt = (dsh_profile / "cordis.patch.yml").read_text(encoding="utf-8")
            self.assertIn("ui-chat", patch_txt)
            self.assertIn("@deepseek-ai/dsh-hooks-codex", patch_txt)

            # 2. Idempotent re-install
            subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                (kimi_dir / "config.toml").read_text(encoding="utf-8").count("--agent kimi --event SessionStart"),
                1,
            )
            self.assertEqual(
                (dsh_profile / "cordis.patch.yml").read_text(encoding="utf-8").count("cross-agent-sync-hooks"),
                1,
            )

            # 3. Doctor passes (exit 0)
            doc = subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--doctor", "--home", str(fake_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(doc.returncode, 0, doc.stdout + doc.stderr)

            # 4. Clean uninstall preserves user configs
            subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--uninstall", "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse((fake_home / ".agent-sync" / "sync_context.py").exists())
            self.assertFalse((fake_home / ".gemini" / "config" / "plugins" / "cross-agent-sync").exists())
            self.assertIn("1. Existing Codex rule", (codex_dir / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertNotIn("Cross-Agent Context Sync Protocol", (codex_dir / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn("default_model", (kimi_dir / "config.toml").read_text(encoding="utf-8"))
            self.assertNotIn("sync_context.py", (kimi_dir / "config.toml").read_text(encoding="utf-8"))
            self.assertIn("ui-chat", (dsh_profile / "cordis.patch.yml").read_text(encoding="utf-8"))
            self.assertNotIn("cross-agent-sync-hooks", (dsh_profile / "cordis.patch.yml").read_text(encoding="utf-8"))

    def test_four_way_bidirectional_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".tmp-sync-e2e-", dir=str(REPO_ROOT)) as ws:
            ws_path = Path(ws)
            (ws_path / "app.py").write_text("print('v1')\n", encoding="utf-8")

            subprocess.run([sys.executable, str(SYNC_SCRIPT), "--init", ws], check=True, capture_output=True)

            # 1. Antigravity Stop
            agy_t = ws_path / ".agy.jsonl"
            agy_t.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "Build parser"}),
                        json.dumps(
                            {
                                "type": "PLANNER_RESPONSE",
                                "tool_calls": [
                                    {"name": "edit_file", "args": {"Path": json.dumps(str(ws_path / "app.py"))}}
                                ],
                            }
                        ),
                        json.dumps({"type": "PLANNER_RESPONSE", "content": "Built parser in app.py."}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "agy", "--event", "Stop"],
                input=json.dumps(
                    {
                        "conversationId": "11112222-3333",
                        "cwd": ws,
                        "workspacePaths": [ws],
                        "transcriptPath": str(agy_t),
                        "lastUserInput": "Build parser",
                        "continuationActive": False,
                    }
                ),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(json.loads(res.stdout), {})

            # 2. Kimi Code SessionStart receives Antigravity turn, then Kimi Stop records wire.jsonl turn
            kimi_start = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "kimi", "--event", "SessionStart"],
                input=json.dumps({"sessionId": "kimi-9999", "cwd": ws, "hookEventName": "SessionStart"}),
                text=True,
                capture_output=True,
                check=True,
            )
            kimi_ctx = json.loads(kimi_start.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Build parser", kimi_ctx)
            self.assertIn("app.py", kimi_ctx)

            kimi_wire = ws_path / ".kimi_wire.jsonl"
            kimi_wire.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "turn.prompt", "input": [{"type": "text", "text": "Refactor CLI flags"}]}),
                        json.dumps({"type": "file_history.tracked", "path": str(ws_path / "cli.py")}),
                        json.dumps(
                            {
                                "type": "context.append_message",
                                "message": {
                                    "role": "assistant",
                                    "content": [{"type": "text", "text": "Refactored CLI flags in cli.py."}],
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            kimi_stop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "kimi", "--event", "Stop"],
                input=json.dumps({"sessionId": "kimi-9999", "cwd": ws, "transcriptPath": str(kimi_wire)}),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(kimi_stop.stdout.strip(), "")

            # 3. DeepSeek Harness SessionStart receives both, then DSH Stop records turn
            dsh_start = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "dsh", "--event", "SessionStart"],
                input=json.dumps({"session_id": "dsh-7777", "cwd": ws, "source": "startup"}),
                text=True,
                capture_output=True,
                check=True,
            )
            dsh_ctx = json.loads(dsh_start.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Refactor CLI flags", dsh_ctx)
            self.assertIn("cli.py", dsh_ctx)

            dsh_stop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "dsh", "--event", "Stop"],
                input=json.dumps(
                    {
                        "session_id": "dsh-7777",
                        "cwd": ws,
                        "stop_hook_active": False,
                        "last_assistant_message": "Verified edge cases and updated README.",
                    }
                ),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(dsh_stop.stdout.strip(), "")

            # 4. Codex SessionStart sees Antigravity + Kimi Code + DeepSeek Harness!
            codex_start = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "codex", "--event", "SessionStart"],
                input=json.dumps({"session_id": "codex-5555", "cwd": ws, "source": "startup"}),
                text=True,
                capture_output=True,
                check=True,
            )
            codex_ctx = json.loads(codex_start.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Antigravity", codex_ctx)
            self.assertIn("Kimi Code", codex_ctx)
            self.assertIn("DeepSeek Harness", codex_ctx)

            # 5. Immediately firing PromptSync on Codex (same session, no new external changes) -> zero-cost no-op!
            codex_noop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "codex", "--event", "PromptSync"],
                input=json.dumps({"session_id": "codex-5555", "cwd": ws}),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(codex_noop.stdout.strip(), "")

            # 6. Now Codex does a turn (Stop), and an ALREADY-OPEN Antigravity old session (11112222-3333) sends a prompt
            subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "codex", "--event", "Stop"],
                input=json.dumps(
                    {
                        "session_id": "codex-5555",
                        "cwd": ws,
                        "stop_hook_active": False,
                        "last_assistant_message": "Codex completed API migration.",
                    }
                ),
                text=True,
                capture_output=True,
                check=True,
            )
            agy_delta = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "agy", "--event", "PromptSync"],
                input=json.dumps({"conversationId": "11112222-3333", "cwd": ws, "workspacePaths": [ws]}),
                text=True,
                capture_output=True,
                check=True,
            )
            agy_delta_msg = json.loads(agy_delta.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("Cross-Agent Incremental Sync", agy_delta_msg)
            self.assertIn("Codex completed API migration.", agy_delta_msg)
            # Must NOT echo Antigravity's own old entry back!
            self.assertNotIn("Built parser in app.py.", agy_delta_msg)

            # 7. Next PreInvocation inside the SAME Antigravity turn -> instant {} no-op!
            agy_noop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "agy", "--event", "PromptSync"],
                input=json.dumps({"conversationId": "11112222-3333", "cwd": ws, "workspacePaths": [ws]}),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(json.loads(agy_noop.stdout), {})

            # 8. Brand-new (very old pre-existing) Kimi session with NO watermark yet -> automatic one-time catch-up!
            old_kimi = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "kimi", "--event", "PromptSync"],
                input=json.dumps({"sessionId": "ancient-kimi-0001", "cwd": ws}),
                text=True,
                capture_output=True,
                check=True,
            )
            old_kimi_msg = json.loads(old_kimi.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Cross-Agent Catch-Up Sync", old_kimi_msg)
            self.assertIn("Codex completed API migration.", old_kimi_msg)

            # Second turn in that same ancient Kimi session with no external changes -> empty no-op!
            old_kimi_noop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "kimi", "--event", "PromptSync"],
                input=json.dumps({"sessionId": "ancient-kimi-0001", "cwd": ws}),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(old_kimi_noop.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
