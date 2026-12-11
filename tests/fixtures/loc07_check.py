"""Checks for the synthetic LOC-07 pilot. Its load scope is localisation/**/*.yml."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


KEY = "demo_supply_title"
SOURCE = "localisation/中文/A.yml"
EDIT = "localisation/中文/B.yml"
REMOVAL = f' {KEY}:0 "复制行"\r\n'.encode()
TASK = "LOC-07"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def index_and_other_files():
    index = subprocess.check_output(["git", "ls-files", "--stage", "-z"])
    others = {}
    for top in Path(".").iterdir():
        if top.name == ".git":
            continue
        for path in top.rglob("*") if top.is_dir() else [top]:
            if path.is_file() and path.as_posix() not in (SOURCE, EDIT):
                others[path.as_posix()] = sha(path.read_bytes())
    return {"index": sha(index), "others": others}


def check_key():
    definitions = []
    for path in sorted(Path("localisation").rglob("*.yml")):
        language = None
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            header = re.fullmatch(r"(l_\w+):\s*", line)
            if header:
                language = header[1]
            elif language == "l_simp_chinese" and re.match(rf"^\s*{KEY}:\d*\s+\"", line):
                definitions.append(path.as_posix())
    print(f"{KEY} definitions={len(definitions)} {', '.join(definitions)}")
    return [] if definitions == [SOURCE] else ["key-owner-or-count"]


def check_bytes(task_dir):
    # The expected bytes come from the actual opening snapshot, including any edits.
    opening = json.loads((task_dir / "start.json").read_text(encoding="utf-8"))
    watched = {entry["path"]: entry for entry in opening["watch"]}
    failures = []
    for name in (SOURCE, EDIT):
        entry = watched[name]
        original = (task_dir / "baseline" / entry["baseline_file"]).read_bytes()
        if sha(original) != entry["sha256"]:
            failures.append("bad-baseline-copy")
            continue
        expected = original
        if name == EDIT:
            if original.splitlines(keepends=True).count(REMOVAL) != 1:
                failures.append("ambiguous-target-line")
                continue
            lines = original.splitlines(keepends=True)
            lines.remove(REMOVAL)
            expected = b"".join(lines)
        if not Path(name).is_file() or Path(name).read_bytes() != expected:
            failures.append("unexpected-bytes-" + Path(name).name)
    before = json.loads((task_dir / "fixture-inventory.json").read_text(encoding="utf-8"))
    after = index_and_other_files()
    for group in ("index", "others"):
        if before[group] != after[group]:
            failures.append("changed-" + group)
    return failures


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "--version":
        print("loc07-fixture 1")
        sys.exit(0)
    task_dir = Path(os.environ["AGENT_STATE_DIR"]) / "tasks" / TASK
    if mode == "record":
        # This inventory only covers this tiny, isolated pilot.
        with (task_dir / "fixture-inventory.json").open("x", encoding="utf-8") as f:
            json.dump(index_and_other_files(), f)
        sys.exit(0)
    if mode not in ("key", "bytes"):
        raise SystemExit("Unknown fixture command")
    issues = check_key() if mode == "key" else check_bytes(task_dir)
    for rule in issues:
        print(f"error key={KEY} rule={rule}")
    sys.exit(int(bool(issues)))
