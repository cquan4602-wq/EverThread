"""Runs the DeepSeek Harness connector integration check (needs Node.js)."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DshPluginTests(unittest.TestCase):
    def test_multistep_turn_keeps_memory(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not installed")
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.run(
                [node, str(Path(__file__).with_name("test_dsh_plugin.mjs")), home, sys.executable],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip().startswith("{")]
        result = json.loads(lines[-1])
        for key in (
            "lock_recovery",
            "step1_has_memory",
            "step2_has_memory",
            "stop_saved_reply",
            "turn2_has_new_memory",
            "concurrent_keeps_memory",
            "history_not_poisoned",
            "steer_drops_old_project",
        ):
            self.assertTrue(result[key], msg=f"{key} failed: {result}")


if __name__ == "__main__":
    unittest.main()
