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
               "identity_files": [".agentctl/verify.json"],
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

    def comparison_fixture(self):
        (self.repo / "checker.py").write_text(
            "from pathlib import Path\n"
            "text = Path('findings.txt').read_text()\n"
            "print(text)\nraise SystemExit(1 if text.strip() else 0)\n", encoding="utf-8")
        (self.repo / "rules.txt").write_text("rules-v1", encoding="utf-8")
        (self.repo / "findings.txt").write_text("a.py:1: error old\n", encoding="utf-8")
        check = {"id": "scan", "level": "quick", "argv": ["{python}", "checker.py"],
                 "version_argv": ["{python}", "--version"],
                 "identity_files": ["checker.py", "rules.txt"],
                 "diagnostic_regex": r"(?P<path>\S+):(?P<line>\d+): error (?P<key>\S+)"}
        self.set_config([check])
        return check

    def verification_report(self, baseline=None, code=1):
        args = ["verify", "quick", "tools"]
        if baseline:
            args.extend(["--baseline", baseline])
        run = self.cli(*args, code=code).split()[1]
        return json.loads((self.state / "runs" / run / "summary.json").read_text(encoding="utf-8"))

    def test_exit_code_overlap_including_defaults(self):
        base = {"id": "exit", "level": "quick", "argv": ["{python}", "-c", "raise SystemExit(1)"]}
        for extra in ({"pass_exit_codes": [1]}, {"fail_exit_codes": [0]},
                      {"pass_exit_codes": [7], "fail_exit_codes": [7]}):
            with self.subTest(extra=extra):
                self.set_config([dict(base, **extra)])
                self.cli("verify", "quick", "tools", code=2)
        self.set_config([dict(base, pass_exit_codes=[1], fail_exit_codes=[2])])
        self.cli("verify", "quick", "tools")

    def test_path_only_diagnostics_are_not_comparable(self):
        check = self.comparison_fixture()
        check["diagnostic_regex"] = r"(?P<path>\S+):(?P<line>\d+): error (?P<message>.*)"
        self.set_config([check])
        old = self.verification_report()
        (self.repo / "findings.txt").write_text("a.py:20: error unrelated\n")
        new = self.verification_report(old["run_id"])
        self.assertFalse(new["baseline"]["comparable"])
        self.assertNotIn("fingerprint", new["checks"][0]["diagnostics"][0])

    def test_stable_keys_distinguish_replacement_and_ignore_line_moves(self):
        self.comparison_fixture()
        old = self.verification_report()
        (self.repo / "findings.txt").write_text("a.py:20: error old\n")
        moved = self.verification_report(old["run_id"])["baseline"]
        self.assertTrue(moved["comparable"])
        self.assertEqual(sum(moved["existing"].values()), 1)
        self.assertEqual(moved["new"], {})
        (self.repo / "findings.txt").write_text("a.py:20: error unrelated\n")
        replaced = self.verification_report(old["run_id"])["baseline"]
        self.assertEqual(sum(replaced["new"].values()), 1)
        self.assertEqual(sum(replaced["resolved"].values()), 1)
        (self.repo / "findings.txt").write_text("")
        fixed = self.verification_report(old["run_id"], code=0)["baseline"]
        self.assertTrue(fixed["comparable"])
        self.assertEqual(sum(fixed["resolved"].values()), 1)

    def test_checker_or_rules_changes_block_resolution_claim(self):
        self.comparison_fixture()
        old = self.verification_report()
        (self.repo / "rules.txt").write_text("rules-v2")
        changed = self.verification_report(old["run_id"])["baseline"]
        self.assertFalse(changed["comparable"])
        (self.repo / "rules.txt").write_text("rules-v1")
        (self.repo / "checker.py").write_text("pass\n")
        noop = self.verification_report(old["run_id"], code=0)["baseline"]
        self.assertFalse(noop["comparable"])
        self.assertNotIn("resolved", noop)

    def test_missing_identity_and_legacy_reports_require_new_baseline(self):
        check = self.comparison_fixture()
        del check["identity_files"]
        self.set_config([check])
        old = self.verification_report()
        self.assertFalse(self.verification_report(old["run_id"])["baseline"]["comparable"])
        self.comparison_fixture()
        old = self.verification_report()
        del old["identity_version"]
        path = self.state / "runs" / old["run_id"] / "summary.json"
        path.write_text(json.dumps(old), encoding="utf-8")
        result = self.verification_report(old["run_id"])["baseline"]
        self.assertFalse(result["comparable"])
        self.assertIn("重新建立基线", result["reason"])

    def test_identity_changes_during_check_are_not_comparable(self):
        self.comparison_fixture()
        old = self.verification_report()
        script = self.repo / "checker.py"
        script.write_text("from pathlib import Path\nPath('rules.txt').write_text('changed')\n")
        result = self.verification_report(old["run_id"], code=0)
        self.assertIsNone(result["checks"][0]["identity_files_sha256"])
        self.assertFalse(result["baseline"]["comparable"])

    def test_invalid_identity_files_are_rejected(self):
        check = self.comparison_fixture()
        outside = self.repo.parent / "outside.txt"
        outside.write_text("outside")
        for values in ([], "checker.py", ["missing.py"], ["."], ["../outside.txt"], [str(outside)]):
            with self.subTest(values=values):
                self.set_config([dict(check, identity_files=values)])
                self.cli("verify", "quick", "tools", code=2)
