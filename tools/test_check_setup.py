#!/usr/bin/env python3
"""Runs check_setup.py on made-up logs."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check_setup.py")
NOW = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def call(number, command, result, tokens=10):
    usage = {"input_tokens": 1, "cache_read_input_tokens": tokens}
    use = {"type": "tool_use", "id": str(number), "name": "Bash", "input": {"command": command}}
    answer = {"type": "tool_result", "tool_use_id": str(number), "content": result}
    return [{"timestamp": NOW, "cwd": "/", "message": {"usage": usage, "content": [use]}},
            {"timestamp": NOW, "message": {"content": [answer]}}]


class CheckSetup(unittest.TestCase):
    def report(self, rows):
        with tempfile.TemporaryDirectory() as home:
            if rows is not None:
                log = Path(home, "projects", "p", "chat.jsonl")
                log.parent.mkdir(parents=True)
                log.write_text("not json\n" + "\n".join(map(json.dumps, rows)))
            before = sorted(Path(home).rglob("*"))
            run = subprocess.run([sys.executable, str(SCRIPT)], env={**os.environ, "CLAUDE_CONFIG_DIR": home},
                                 capture_output=True, text=True)
            self.assertEqual((run.returncode, run.stderr), (0, ""))
            self.assertEqual(before, sorted(Path(home).rglob("*")))
            return run.stdout

    def test_finds_each_problem_without_printing_commands(self):
        refused = ("The server-side auto mode classifier gave no verdict for Bash: a hook changed this call's input "
                   "after auto mode reviewed it")
        out = self.report(call(1, "find / -name private-name", "ok") + call(2, "docker build .", "ok", 200_000)
                          + call(3, "ls", refused) + call(4, "sleep 999", "Command timed out after 2m"))
        self.assertEqual(out.count("\nFOUND"), 5, out)
        self.assertNotIn("private-name", out)

    def test_clean_logs(self):
        out = self.report(call(1, "ls", "a file that says: a hook changed this call's input"))
        self.assertEqual(out.count("\nNOT FOUND"), 5, out)

    def test_no_logs(self):
        self.assertEqual(self.report(None).count("CAN'T CHECK"), 5)


if __name__ == "__main__":
    unittest.main()
