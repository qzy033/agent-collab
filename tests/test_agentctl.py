import json
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


TOOL = Path(__file__).resolve().parents[1] / "agentctl.py"


class AgentCtlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="协作 test ")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "HOI4 项目"
        self.repo.mkdir()
        self.state = self.base / "state"
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "A 中文.yml").write_bytes(b"\xef\xbb\xbfline1\r\nline2\r\n")
        (self.repo / "rename me.txt").write_text("rename", encoding="utf-8")
        (self.repo / "delete me.txt").write_text("delete", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True,
                              capture_output=True, text=True).stdout

    def cli(self, *args, cwd=None):
        env = {**os.environ, "AGENT_STATE_DIR": str(self.state)}
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd or self.repo,
                              env=env, capture_output=True, text=True, encoding="utf-8")

    def task_dir(self):
        return self.state / "tasks" / "LOC-07"

    def test_existing_modifications_and_byte_copy_survive_retry(self):
        path = self.repo / "A 中文.yml"
        path.write_bytes(path.read_bytes() + b"user edit\r\n")
        self.git("add", "A 中文.yml")
        path.write_bytes(path.read_bytes() + b"unstaged\r\n")
        self.git("mv", "rename me.txt", "renamed file.txt")
        (self.repo / "delete me.txt").unlink()
        (self.repo / "untracked 中文.txt").write_text("new", encoding="utf-8")
        before = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                                cwd=self.repo, check=True, capture_output=True).stdout
        p = self.cli("checkpoint", "start", "LOC-07", "--watch", "A 中文.yml")
        self.assertEqual(p.returncode, 0, p.stderr)
        start = json.loads((self.task_dir() / "start.json").read_text())
        status = start["snapshot"]["status"]
        self.assertIn({"xy": "MM", "path": "A 中文.yml"}, status)
        self.assertTrue(any(x["xy"] == "R " and x["path"] == "renamed file.txt" and x["from"] == "rename me.txt" for x in status))
        self.assertTrue(any(x["xy"] == "??" and x["path"] == "untracked 中文.txt" for x in status))
        saved = self.task_dir() / "baseline" / start["watch"][0]["baseline_file"]
        self.assertEqual(saved.read_bytes(), path.read_bytes())
        card = self.task_dir() / "TASK.md"
        card.write_text("my card", encoding="utf-8")
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07").returncode, 0)
        self.assertEqual(card.read_text(encoding="utf-8"), "my card")
        after = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                               cwd=self.repo, check=True, capture_output=True).stdout
        self.assertEqual(before, after)
        self.assertEqual(self.cli("checkpoint", "handoff", "LOC-07").returncode, 0)
        self.assertEqual(self.cli("brief", "--task", "LOC-07", "--resume").returncode, 0)
        path.write_bytes(path.read_bytes() + b"later\r\n")
        drift = self.cli("brief", "--task", "LOC-07", "--resume")
        self.assertEqual(drift.returncode, 3)
        self.assertIn("内容或索引漂移", drift.stdout)

    def test_committed_change_and_missing_handoff(self):
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07").returncode, 0)
        (self.repo / "new.txt").write_text("committed", encoding="utf-8")
        self.git("add", "new.txt")
        self.git("commit", "-qm", "more")
        result = self.cli("brief", "--task", "LOC-07", "--resume")
        self.assertEqual(result.returncode, 3)
        self.assertIn("new.txt", result.stdout)
        self.assertIn("交接待重建", result.stdout)

    def test_verify_pass_fail_missing_timeout_and_dedup(self):
        config = self.repo / ".agentctl" / "verify.json"
        config.parent.mkdir()
        checks = {
            "profiles": {
                "loc": [
                    {"id": "common", "level": "quick", "argv": [sys.executable, "-c", "print('ok')"]},
                    {"id": "bad", "level": "standard", "argv": [sys.executable, "-c", "print('error key=foo'); exit(1)"]},
                    {"id": "missing", "level": "standard", "argv": ["unfindable-agentctl-test-binary"]},
                ],
                "tools": [
                    {"id": "common", "level": "quick", "argv": [sys.executable, "-c", "print('ok')"]},
                ],
            }
        }
        config.write_text(json.dumps(checks), encoding="utf-8")
        quick = self.cli("verify", "quick", "loc", "tools")
        self.assertEqual(quick.returncode, 0)
        run = self.state / "runs" / quick.stdout.split("运行: ")[1].split()[0]
        summary = json.loads((run / "summary.json").read_text())
        self.assertEqual([x["id"] for x in summary["checks"]], ["common"])
        result = self.cli("verify", "standard", "loc")
        self.assertEqual(result.returncode, 1, result.stderr)
        run = self.state / "runs" / result.stdout.split("运行: ")[1].split()[0]
        summary = json.loads((run / "summary.json").read_text())
        self.assertEqual([x["status"] for x in summary["checks"]], ["PASS", "FAIL", "NOT_RUN"])
        self.assertEqual(self.cli("verify", "standard", "unknown").returncode, 2)
        checks["profiles"]["loc"] = [{"id": "slow", "level": "quick", "argv": [sys.executable, "-c", "import time; time.sleep(2)"], "timeout": 0.1}]
        config.write_text(json.dumps(checks), encoding="utf-8")
        self.assertEqual(self.cli("verify", "quick", "loc").returncode, 3)
        checks["profiles"]["loc"] = [{"id": "game", "level": "full", "manual": "load test MOD"}]
        config.write_text(json.dumps(checks), encoding="utf-8")
        self.assertEqual(self.cli("verify", "quick", "loc").returncode, 3)  # Empty level.
        manual = self.cli("verify", "full", "loc")
        self.assertEqual(manual.returncode, 3)
        self.assertIn("必需人工验证", manual.stdout)

    def test_reject_path_escape_and_conflicting_worktree(self):
        self.assertEqual(self.cli("checkpoint", "start", "../escape").returncode, 2)
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07", "--watch", "../outside").returncode, 2)
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07").returncode, 0)
        second = self.base / "other-worktree"
        self.git("worktree", "add", "-q", "-b", "other", str(second))
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07", cwd=second).returncode, 2)

    def test_baseline_counts_new_diagnostic_and_manual_is_incomplete(self):
        cfg = self.repo / ".agentctl" / "verify.json"
        cfg.parent.mkdir()
        checker = self.repo / "checker.py"
        checker.write_text("print(open('findings.txt').read())\nraise SystemExit(1)\n", encoding="utf-8")
        findings = self.repo / "findings.txt"
        findings.write_text("error: loc: old\n", encoding="utf-8")
        checks = {"profiles": {"loc": [
            {"id": "loc.keys", "level": "standard", "argv": [sys.executable, "checker.py"],
             "version_argv": [sys.executable, "-c", "print('v1')"],
             "identity_files": ["checker.py"],
             "diagnostic_regex": "error: (?P<rule>[^:]+): (?P<key>.+)"},
            {"id": "loc.game", "level": "full", "manual": "check game"},
        ]}}
        cfg.write_text(json.dumps(checks), encoding="utf-8")
        first = self.cli("verify", "standard", "loc")
        self.assertEqual(first.returncode, 1, first.stderr)
        old_run = first.stdout.split("运行: ")[1].split()[0]
        findings.write_text("error: loc: old\nerror: loc: new\n", encoding="utf-8")
        second = self.cli("verify", "standard", "loc", "--baseline", old_run)
        self.assertEqual(second.returncode, 1, second.stderr)
        new_run = second.stdout.split("运行: ")[1].split()[0]
        report = json.loads((self.state / "runs" / new_run / "summary.json").read_text())
        self.assertTrue(report["baseline"]["comparable"])
        self.assertEqual(report["baseline"]["new"], {"loc.keys|loc||new|": 1})
        self.assertEqual(self.cli("verify", "full", "loc").returncode, 1)

    def test_external_symlink_is_not_copied(self):
        target = self.base / "private.txt"
        target.write_text("outside", encoding="utf-8")
        link = self.repo / "external.txt"
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlinks unavailable")
        result = self.cli("checkpoint", "start", "LOC-07", "--watch", "external.txt")
        self.assertEqual(result.returncode, 0, result.stderr)
        start = json.loads((self.task_dir() / "start.json").read_text())
        self.assertEqual(start["watch"][0]["content"], "not_compared_symlink")
        self.assertFalse((self.task_dir() / "baseline").exists())

    def test_interrupted_start_detects_same_status_content_change(self):
        path = self.repo / "A 中文.yml"
        path.write_bytes(path.read_bytes() + b"first\r\n")
        self.assertEqual(self.cli("checkpoint", "start", "LOC-07", "--watch", "A 中文.yml").returncode, 0)
        start_path = self.task_dir() / "start.json"
        start = json.loads(start_path.read_text(encoding="utf-8"))
        start["phase"] = "incomplete"
        start_path.write_text(json.dumps(start), encoding="utf-8")
        path.write_bytes(path.read_bytes() + b"second\r\n")
        retry = self.cli("checkpoint", "start", "LOC-07", "--watch", "A 中文.yml")
        self.assertEqual(retry.returncode, 3)
        self.assertIn("内容或索引已变", retry.stderr)

    def test_failed_atomic_replace_keeps_last_handoff(self):
        spec = importlib.util.spec_from_file_location("agentctl", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = self.base / "handoff.json"
        target.write_text('{"old": true}', encoding="utf-8")
        with mock.patch.object(module.os, "replace", side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                module.atomic_json(target, {"new": True})
        self.assertEqual(target.read_text(encoding="utf-8"), '{"old": true}')


    def test_scope_checks_rename_origin_and_untracked(self):
        self.git("mv", "rename me.txt", "within.txt")
        (self.repo / "within-new.txt").write_text("new", encoding="utf-8")
        result = self.cli("scope", "--allow", "within.txt", "--allow", "within-new.txt")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["outside_scope"], ["rename me.txt"])
        self.assertIn("within-new.txt", [item["path"] for item in report["status"]])
        result = self.cli("scope", "--allow", "within.txt", "--allow", "within-new.txt", "--allow", "rename me.txt")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["outside_scope"], [])
        self.assertEqual(self.cli("scope", "--allow", "../outside").returncode, 2)

    def test_scope_directory_boundary(self):
        (self.repo / "src").mkdir()
        (self.repo / "src-other").mkdir()
        (self.repo / "src" / "inside.txt").write_text("in", encoding="utf-8")
        (self.repo / "src-other" / "outside.txt").write_text("out", encoding="utf-8")
        result = self.cli("scope", "--allow", "src")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["outside_scope"], ["src-other/outside.txt"])

if __name__ == "__main__":
    unittest.main()
