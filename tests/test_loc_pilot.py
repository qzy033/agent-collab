"""The v0.2 §6 pilot, including bad fixes that must fail acceptance."""

import codecs
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class LocPilot(unittest.TestCase):
    def test_loc07_offline_handoff(self):
        with tempfile.TemporaryDirectory(prefix="LOC-07 ") as temp:
            self.repo = Path(temp) / "试点"
            self.repo.mkdir()
            self.state = Path(temp) / "state"
            self.env = dict(os.environ, PYTHONUTF8="1", AGENT_STATE_DIR=str(self.state))
            self.run_command("git", "init", "-q")
            self.run_command("git", "config", "core.autocrlf", "false")
            shutil.copy(ROOT / "tests/fixtures/loc07_check.py", self.repo / "check.py")
            checks = [{"id": "loc." + mode, "level": "standard",
                       "argv": [sys.executable, "check.py", mode],
                       "version_argv": [sys.executable, "check.py", "--version"],
                       "identity_files": ["check.py"],
                       "diagnostic_regex": r"^error key=(?P<key>\S+) rule=(?P<rule>.*)$"}
                      for mode in ("key", "bytes")]
            (self.repo / ".agentctl").mkdir()
            (self.repo / ".agentctl/verify.json").write_text(
                json.dumps({"profiles": {"loc": checks}}), encoding="utf-8")
            folder = self.repo / "localisation/中文"
            folder.mkdir(parents=True)
            a, b, c = (folder / f"{name}.yml" for name in "ABC")
            header = codecs.BOM_UTF8 + b"l_simp_chinese:\r\n"
            key = "demo_supply_title"
            source_line = f' {key}:0 "保留来源"\r\n'.encode()
            removed_line = f' {key}:0 "复制行"\r\n'.encode()
            a.write_bytes(header + source_line)
            b.write_bytes(header + removed_line)
            c.write_bytes(header + f' {key}_desc:0 "注释文本 {key}"\r\n'.encode())
            (folder.parent / "english.yml").write_bytes(
                codecs.BOM_UTF8 + f'l_english:\r\n {key}:0 "Supply"\r\n'.encode())
            self.run_command("git", "add", ".")
            self.run_command("git", "-c", "user.name=Pilot", "-c", "user.email=pilot@example.invalid",
                             "commit", "-qm", "Fixture baseline")
            staged = b' staged_user:0 "index"\r\n'
            prior_edit = ' prior_edit:0 "队友已有改动"\r\n'.encode()
            b.write_bytes(b.read_bytes() + staged)
            self.run_command("git", "add", "--", str(b.relative_to(self.repo)))
            b.write_bytes(b.read_bytes() + prior_edit)
            note = self.repo / "笔记.txt"
            note.write_bytes(b"untracked, belongs to teammate\n")

            self.cli("checkpoint", "start", "LOC-07", "--watch", a.relative_to(self.repo).as_posix(),
                     "--watch", b.relative_to(self.repo).as_posix())
            card = self.state / "tasks/LOC-07/TASK.md"
            handoff = ("# LOC-07\n待接手 / 无\n仅删 B 的复制行，保留已暂存与未暂存改动。\n"
                       "A1 简中全目录只有 A 定义该键。A2 其余字节与暂存区不变。\n")
            self.run_command(sys.executable, "check.py", "record")
            before = self.verify(expected=("FAIL", "FAIL"))
            # Edit the working file without staging, preserving its exact existing bytes.
            lines = b.read_bytes().splitlines(keepends=True)
            del lines[lines.index(removed_line)]
            b.write_bytes(b"".join(lines))
            card.write_text(handoff + f"开工验证 {before['run_id']}。下一步核验 A1、A2。\n", encoding="utf-8")
            contents = card.read_bytes()
            self.cli("checkpoint", "handoff", "LOC-07")
            self.cli("brief", "--task", "LOC-07", "--resume")
            self.assertEqual(card.read_bytes(), contents)
            after = self.verify(expected=("PASS", "PASS"), baseline=before["run_id"])
            self.assertTrue(after["baseline"]["comparable"])
            self.assertEqual(sum(after["baseline"]["resolved"].values()), 2)
            key_log = Path(after["checks"][0]["log"]).read_text(encoding="utf-8")
            self.assertIn("definitions=1 localisation/中文/A.yml", key_log)
            self.assertEqual(b.read_bytes(), header + staged + prior_edit)

            # Removing both definitions, or moving the sole definition to C, breaks A1.
            a.write_bytes(header)
            self.verify(expected=("FAIL", "FAIL"))
            c.write_bytes(c.read_bytes() + source_line)
            self.verify(expected=("FAIL", "FAIL"))
            self.run_command("git", "restore", "--worktree", "--", str(c.relative_to(self.repo)))
            a.write_bytes(header + source_line)

            # A1 still passes after collateral changes; each must fail A2.
            good = b.read_bytes()
            for candidate in (good.removeprefix(codecs.BOM_UTF8), good.replace(b"\r\n", b"\n"),
                              good.replace(prior_edit, b"")):
                b.write_bytes(candidate)
                self.verify(expected=("PASS", "FAIL"))
            b.write_bytes(good)
            note.write_bytes(b"overwritten untracked content\n")
            self.verify(expected=("PASS", "FAIL"))
            note.write_bytes(b"untracked, belongs to teammate\n")
            self.run_command("git", "add", "--", str(b.relative_to(self.repo)))
            self.verify(expected=("PASS", "FAIL"))

    def run_command(self, *args, code=0):
        result = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def cli(self, *args, code=0):
        self.run_command(sys.executable, str(ROOT / "agentctl.py"), *args, code=code)

    def verify(self, *, expected, baseline=None):
        runs = self.state / "runs"
        prior = set(runs.glob("*/summary.json"))
        args = ["verify", "standard", "loc", "--task", "LOC-07"]
        if baseline:
            args.extend(["--baseline", baseline])
        self.cli(*args, code=int("FAIL" in expected))
        added = set(runs.glob("*/summary.json")) - prior
        self.assertEqual(len(added), 1)
        report = json.loads(added.pop().read_text(encoding="utf-8"))
        self.assertEqual(report["task"], "LOC-07")
        self.assertEqual(tuple(check["status"] for check in report["checks"]), expected)
        return report


if __name__ == "__main__":
    unittest.main()
