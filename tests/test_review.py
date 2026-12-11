"""Regressions in repeated handoffs, check ordering and compact verification output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "agentctl.py"


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-qm", "initial")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True)

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, CLI, *args], cwd=self.repo,
                                env=dict(os.environ, AGENT_STATE_DIR=str(self.state)),
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def test_repeated_handoff_retains_added_watch_and_checks_card(self):
        note = self.repo / "后加文件.txt"
        note.write_text("first")
        self.cli("checkpoint", "start", "two")
        self.cli("checkpoint", "handoff", "two", "--watch", note.name)
        self.cli("checkpoint", "handoff", "two")
        note.write_text("later")
        self.assertIn(note.name, self.cli("brief", "--task", "two", "--resume", code=3))
        (self.state / "tasks/two/TASK.md").unlink()
        self.cli("checkpoint", "start", "two", code=3)

    def test_interrupted_opening_repairs_only_verified_bytes(self):
        path = self.repo / "a.yml"
        path.write_bytes(b"initial")
        self.cli("checkpoint", "start", "repair", "--watch", "a.yml")
        td = self.state / "tasks/repair"
        start = json.loads((td / "start.json").read_text(encoding="utf-8"))
        saved = td / "baseline" / start["watch"][0]["baseline_file"]
        start["phase"] = "incomplete"
        (td / "start.json").write_text(json.dumps(start), encoding="utf-8")
        saved.write_bytes(b"ini")
        path.write_bytes(b"another untracked value")
        self.cli("checkpoint", "start", "repair", code=3)
        self.assertEqual(saved.read_bytes(), b"ini")
        path.write_bytes(b"initial")
        self.cli("checkpoint", "start", "repair")
        self.assertEqual(saved.read_bytes(), b"initial")

    def set_config(self, checks):
        path = self.repo / ".agentctl/verify.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"profiles": {"tools": checks}}), encoding="utf-8")

    def test_dependency_order_and_unknown_exit(self):
        first = {"id": "first", "level": "quick", "argv": ["{python}", "-c", "pass"]}
        second = dict(first, id="second", depends_on=["first"])
        self.set_config([second, first])
        self.cli("verify", "quick", "tools")
        first["argv"][-1] = "raise SystemExit(17)"
        self.set_config([second, first])
        output = self.cli("verify", "quick", "tools", code=3)
        self.assertIn("退出码 17", output)
        self.assertIn("second NOT_RUN", output)

    def test_new_diagnostics_first_with_bounded_output(self):
        cfg = {"id": "all", "level": "standard",
               "argv": ["{python}", "-c", "print(open('findings.txt').read()); raise SystemExit(1)"],
               "version_argv": ["{python}", "--version"], "diagnostic_regex": r"^error (?P<key>\S+)"}
        self.set_config([cfg])
        findings = self.repo / "findings.txt"
        findings.write_text("error prior\n" * 40)
        before = self.cli("verify", "standard", "tools", code=1).split()[1]
        findings.write_text("error prior\n" * 40 + "error new\n" * 2)
        after = self.cli("verify", "standard", "tools", "--baseline", before, code=1)
        self.assertIn("新增 all error new", after)
        self.assertIn("8/42", after)
        run = after.split()[1]
        report = json.loads((self.state / "runs" / run / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(report["baseline"]["new"], {"all|||new|": 2})
        self.assertEqual(len(report["checks"][0]["diagnostics"]), 42)
