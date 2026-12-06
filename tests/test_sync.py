#!/usr/bin/env python3
"""End-to-end automated tests for codex-antigravity-sync."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = REPO_ROOT / "scripts" / "sync_context.py"
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.py"


class TestCrossAgentSync(unittest.TestCase):
    def test_installer_doctor_uninstall_isolated_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_home.mkdir()

            # Pre-seed existing Codex AGENTS.md and hooks.json to verify non-destructive merge
            codex_dir = fake_home / ".codex"
            codex_dir.mkdir()
            (codex_dir / "AGENTS.md").write_text("1. My existing custom rule\n", encoding="utf-8")
            (codex_dir / "hooks.json").write_text(
                json.dumps(
                    {
                        "hooks": {
                            "PreToolUse": [
                                {
                                    "matcher": "Bash",
                                    "hooks": [{"type": "command", "command": "echo ok"}],
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )

            # Install
            res = subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Installation complete!", res.stdout)

            # Verify existing user rule & hook preserved
            agents_txt = (codex_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("1. My existing custom rule", agents_txt)
            self.assertIn("Cross-Agent Context Sync Protocol", agents_txt)

            hooks_data = json.loads((codex_dir / "hooks.json").read_text(encoding="utf-8"))
            self.assertIn("PreToolUse", hooks_data["hooks"])
            self.assertIn("SessionStart", hooks_data["hooks"])
            self.assertIn("Stop", hooks_data["hooks"])

            # Idempotent re-install should not duplicate entries
            subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            hooks_data2 = json.loads((codex_dir / "hooks.json").read_text(encoding="utf-8"))
            self.assertEqual(len(hooks_data2["hooks"]["SessionStart"]), 1)
            self.assertEqual(len(hooks_data2["hooks"]["Stop"]), 1)

            # Doctor should pass (exit 0)
            doc = subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--doctor", "--home", str(fake_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(doc.returncode, 0, doc.stdout + doc.stderr)

            # Uninstall should remove only our entries and preserve user rules/hooks
            subprocess.run(
                [sys.executable, str(INSTALL_SCRIPT), "--uninstall", "--home", str(fake_home)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse((fake_home / ".gemini" / "config" / "plugins" / "cross-agent-sync").exists())
            self.assertFalse((fake_home / ".agent-sync" / "sync_context.py").exists())
            agents_after = (codex_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("1. My existing custom rule", agents_after)
            self.assertNotIn("Cross-Agent Context Sync Protocol", agents_after)
            hooks_after = json.loads((codex_dir / "hooks.json").read_text(encoding="utf-8"))
            self.assertIn("PreToolUse", hooks_after["hooks"])
            self.assertNotIn("SessionStart", hooks_after["hooks"])
            self.assertNotIn("Stop", hooks_after["hooks"])

    def test_bidirectional_roundtrip(self) -> None:
        # Use a workspace under REPO_ROOT parent (outside /tmp, which is safely blocked)
        with tempfile.TemporaryDirectory(prefix=".tmp-sync-e2e-", dir=str(REPO_ROOT)) as ws:
            ws_path = Path(ws)
            (ws_path / "app.py").write_text("print('hi')\n", encoding="utf-8")

            # Fake Antigravity transcript
            agy_t = ws_path / ".agy_transcript.jsonl"
            agy_t.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "Implement parser"}),
                        json.dumps(
                            {
                                "type": "PLANNER_RESPONSE",
                                "tool_calls": [
                                    {
                                        "name": "edit_file",
                                        "args": {"Path": json.dumps(str(ws_path / "app.py"))},
                                    }
                                ],
                            }
                        ),
                        json.dumps({"type": "PLANNER_RESPONSE", "content": "Implemented parser in app.py."}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # 1. Init workspace
            subprocess.run([sys.executable, str(SYNC_SCRIPT), "--init", ws], check=True, capture_output=True)

            # 2. Antigravity Stop
            agy_stop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "agy", "--event", "Stop"],
                input=json.dumps(
                    {
                        "conversationId": "11112222-3333",
                        "cwd": ws,
                        "workspacePaths": [ws],
                        "transcriptPath": str(agy_t),
                        "lastUserInput": "Implement parser",
                        "continuationActive": False,
                    }
                ),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(json.loads(agy_stop.stdout), {})

            # 3. Codex SessionStart receives Antigravity context
            codex_start = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "codex", "--event", "SessionStart"],
                input=json.dumps({"session_id": "aaaa1111", "cwd": ws, "source": "startup"}),
                text=True,
                capture_output=True,
                check=True,
            )
            codex_out = json.loads(codex_start.stdout)
            ctx = codex_out["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Implement parser", ctx)
            self.assertIn("app.py", ctx)

            # 4. Codex Stop writes back with transcript user prompt + apply_patch file
            codex_t = ws_path / ".codex_transcript.jsonl"
            codex_t.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "response_item",
                                "payload": {
                                    "type": "message",
                                    "role": "user",
                                    "content": [{"type": "input_text", "text": "Add unit tests"}],
                                },
                            }
                        ),
                        json.dumps(
                            {
                                "type": "response_item",
                                "payload": {
                                    "type": "custom_tool_call",
                                    "name": "apply_patch",
                                    "input": "*** Add File: test_app.py\n+assert True\n",
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            codex_stop = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "codex", "--event", "Stop"],
                input=json.dumps(
                    {
                        "session_id": "aaaa1111-bbbb",
                        "cwd": ws,
                        "transcript_path": str(codex_t),
                        "stop_hook_active": False,
                        "last_assistant_message": "Added unit tests in test_app.py.",
                    }
                ),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(codex_stop.stdout.strip(), "")

            # 5. Antigravity SessionStart receives both Codex and Antigravity entries
            agy_start = subprocess.run(
                [sys.executable, str(SYNC_SCRIPT), "--agent", "agy", "--event", "SessionStart"],
                input=json.dumps({"conversationId": "99998888", "cwd": ws, "workspacePaths": [ws]}),
                text=True,
                capture_output=True,
                check=True,
            )
            agy_out = json.loads(agy_start.stdout)
            msg = agy_out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("Add unit tests", msg)
            self.assertIn("test_app.py", msg)
            self.assertIn("Implement parser", msg)


if __name__ == "__main__":
    unittest.main()
