#!/usr/bin/env python3
"""Small, project-local handoff and verification helper (Python standard library)."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager


MAX_WATCH = 1024 * 1024
TASK_ID = re.compile(r"^[^\\/<>:\"|?*\x00-\x1f.][^\\/<>:\"|?*\x00-\x1f]*$")


class UsageError(Exception):
    pass


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(cwd: Path, *args: str, allow_failure=False) -> bytes:
    cmd = ["git", "--no-optional-locks", *args]
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise UsageError("Git 未安装") from exc
    if p.returncode and not allow_failure:
        raise UsageError("Git 命令失败: " + p.stderr.decode("utf-8", "replace").strip())
    return p.stdout if p.returncode == 0 else b""


def git_path(cwd: Path, flag: str) -> Path:
    raw = git(cwd, "rev-parse", flag).decode("utf-8", "surrogateescape").removesuffix("\n")
    if os.name == "nt":
        raw = raw.removesuffix("\r")
    p = Path(raw)
    return p.resolve() if p.is_absolute() else (cwd / p).resolve()


def worktree() -> tuple[Path, Path]:
    cwd = Path.cwd().resolve()
    root = git_path(cwd, "--show-toplevel")
    common = git_path(cwd, "--git-common-dir")
    return root, common


def state_root(common: Path) -> Path:
    custom = os.getenv("AGENT_STATE_DIR")
    if custom:
        root = Path(custom).expanduser()
        if not root.is_absolute():
            raise UsageError("AGENT_STATE_DIR 必须是绝对路径")
        return root
    base = os.getenv("LOCALAPPDATA") if os.name == "nt" else os.getenv("XDG_STATE_HOME")
    if base:
        parent = Path(base)
    elif os.name == "nt":
        raise UsageError("Windows 缺少 LOCALAPPDATA；请设置 AGENT_STATE_DIR")
    else:
        parent = Path.home() / ".local" / "state"
    key = sha(os.path.normcase(str(common)).encode("utf-8", "surrogateescape"))[:20]
    return parent / "AgentCollab" / key


def state_child(state: Path, *parts: str) -> Path:
    child = state.joinpath(*parts)
    if any(Path(part).anchor or ".." in Path(part).parts for part in parts):
        raise UsageError("状态路径必须位于状态目录内")
    if child.resolve() != state.resolve() / child.relative_to(state):
        raise UsageError("状态路径被重定向: " + str(child))
    return child


def task_dir(state: Path, task: str) -> Path:
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (not TASK_ID.fullmatch(task) or task in (".", "..") or task.endswith((".", " "))
            or task.split(".")[0].upper() in reserved):
        raise UsageError("任务 ID 只能是单一名称，不能含路径分隔符、控制字符或首尾句点")
    td = state / "tasks" / task
    # Tasks may live below a shared state directory, but never follow a redirected task.
    for path in (td.parent, td, td / "baseline", td / "start.json", td / "handoff.json", td / "TASK.md"):
        state_child(state, *path.relative_to(state).parts)
    return td


def status_records(root: Path) -> list[dict]:
    raw = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    tokens = raw.split(b"\0")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    out = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if len(token) < 4 or token[2:3] != b" ":
            raise UsageError("无法解析 Git porcelain -z 状态")
        xy = token[:2].decode("ascii", "replace")
        path = token[3:].decode("utf-8", "surrogateescape")
        record = {"xy": xy, "path": path}
        if "R" in xy or "C" in xy:
            i += 1
            if i >= len(tokens):
                raise UsageError("Git 改名状态缺少原路径")
            record["from"] = tokens[i].decode("utf-8", "surrogateescape")
        out.append(record)
        i += 1
    return out


def snapshot(root: Path, common: Path) -> dict:
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", allow_failure=True)
    head = git(root, "rev-parse", "--verify", "HEAD", allow_failure=True)
    return {
        "captured_at": now(), "worktree": str(root), "git_common_dir": str(common),
        "branch": branch.decode("utf-8", "surrogateescape").strip() or None,
        "head": head.decode("ascii", "replace").strip() or None,
        "status": status_records(root),
    }


def resolve_watch(root: Path, value: str) -> tuple[str, Path]:
    p = Path(value)
    if p.is_absolute() or p.drive:
        raise UsageError("--watch 应使用工作树相对路径: " + value)
    normalized = Path(os.path.normpath(str(p)))
    raw = root / normalized
    try:
        raw.relative_to(root)
        raw.parent.resolve().relative_to(root)
        rel = normalized.as_posix()
    except ValueError as exc:
        raise UsageError("--watch 指向工作树外: " + value) from exc
    if any(os.path.normcase(part) == os.path.normcase(".git") for part in normalized.parts):
        raise UsageError("--watch 只接受工作树文件")
    if rel == ".":
        raise UsageError("--watch 必须指向文件")
    # Keep the original path so a symlink is never copied as an ordinary file.
    return rel, raw


def index_entries(root: Path, paths: list[str]) -> dict:
    entries = {}
    # Limit argument length on Windows; literal pathspecs also support names like "[a]".
    batch = []
    length = 0
    for rel in [*paths, None]:
        if batch and (rel is None or length + len(rel) > 8000):
            raw = git(root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", *batch)
            for row in raw.split(b"\0"):
                if row:
                    meta, name = row.split(b"\t", 1)
                    key = os.path.normcase(name.decode("utf-8", "surrogateescape"))
                    entries.setdefault(key, []).append(meta.decode("ascii"))
            batch, length = [], 0
        if rel is not None:
            batch.append(rel)
            length += len(rel) + 3
    return entries


def watched_files(root: Path, paths: list[str], baseline: Path | None = None, expected=None) -> list[dict]:
    index = index_entries(root, paths)
    results = []
    for rel in paths:
        _, target = resolve_watch(root, rel)
        stages = index.get(os.path.normcase(rel), [])
        blob = stages[0].split()[1] if len(stages) == 1 and stages[0].endswith(" 0") else None
        item = {"path": rel, "index_blob": blob, "index_entries": stages}
        if target.is_symlink():
            item["content"] = "not_compared_symlink"
        elif not target.exists():
            item["content"] = "missing"
        elif not target.is_file():
            item["content"] = "not_compared_non_regular"
        elif target.stat().st_size > MAX_WATCH:
            item["content"] = "not_compared_over_1MiB"
        else:
            with target.open("rb") as f:
                data = f.read(MAX_WATCH + 1)
            if len(data) > MAX_WATCH:
                item["content"] = "not_compared_over_1MiB"
            elif b"\0" in data:
                item["content"] = "not_compared_binary"
            else:
                item.update(content="compared", sha256=sha(data), bytes=len(data))
                if baseline is not None:
                    if file_changed(expected[rel], item):
                        raise OSError("中断或采集期间关注文件内容或索引已变，请重核 " + rel)
                    dest = baseline / (sha(os.fsencode(rel)) + ".bin")
                    if dest.is_symlink():
                        raise UsageError("开工副本路径被重定向: " + str(dest))
                    baseline.mkdir(exist_ok=True)
                    # start.json is still incomplete. Bytes matching its original digest
                    # can restore a copy truncated by an interrupted write.
                    with atomic_output(dest, "wb") as f:
                        f.write(data)
                    item["baseline_file"] = dest.name
        results.append(item)
    return results


@contextmanager
def atomic_output(path: Path, mode: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        options = {} if mode == "wb" else {"encoding": "utf-8", "newline": "\n"}
        with os.fdopen(fd, mode, **options) as f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def atomic_json(path: Path, obj: dict) -> None:
    with atomic_output(path, "w") as f:
        json.dump(obj, f, ensure_ascii=True, indent=2)
        f.write("\n")


def read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError("状态文件损坏: " + str(path)) from exc


def initial_card(task: str) -> str:
    return (f"# {task} <标题>\n"
            "状态 / 写入负责人 ｜ 进行中 / <负责人>\n"
            "目标与原始需求 ｜ <原话或双方可读的来源>\n"
            "允许修改 ｜ <路径或模块，以及须保留的已有修改>\n"
            "验收 ｜ A1 <可观察结果>\n"
            "进展 ｜ <已确认结果>\n证据 ｜ <命令或 run-id、实际结果>\n"
            "下一步 ｜ <可直接开始的动作>\n")


def task_record(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        record = read_json(path)
        snap = record["snapshot"]
        if not all(isinstance(snap[k], str) for k in ("worktree", "git_common_dir")):
            raise ValueError
        if not all(snap[k] is None or isinstance(snap[k], str) for k in ("head", "branch")):
            raise ValueError
        for row in snap["status"]:
            if not (isinstance(row["path"], str) and len(row["xy"]) == 2):
                raise ValueError
        paths = record["watch_paths"]
        if not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
            raise ValueError
        if path.name == "start.json" and record["phase"] not in ("complete", "incomplete"):
            raise ValueError
        field = "watch_initial" if record.get("phase") == "incomplete" else "watch"
        entries = record[field]
        if [x["path"] for x in entries] != paths or not all("content" in x and "index_blob" in x for x in entries):
            raise ValueError
        for x in entries:
            if x["content"] == "compared" and not re.fullmatch(r"[0-9a-f]{64}", x["sha256"]):
                raise ValueError
        return record
    except (UsageError, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise OSError("快照记录不完整，请保留现场并复核 " + str(path)) from exc


def assert_owner(record: dict, root: Path, common: Path) -> None:
    snap = record["snapshot"]
    if Path(snap["worktree"]) != root or Path(snap["git_common_dir"]) != common:
        raise UsageError("任务 ID 已属于另一工作树: " + snap["worktree"])


def watch_paths(root: Path, values: list[str]) -> list[str]:
    paths = {}
    for value in values:
        path, _ = resolve_watch(root, value)
        paths.setdefault(os.path.normcase(path), path)
    return list(paths.values())


def file_changed(old: dict, new: dict) -> bool:
    # Older snapshots recorded stage-zero blobs only. Do not invent missing mode/stage evidence.
    fields = ["content", "sha256", "index_blob"]
    if "index_entries" in old:
        fields.append("index_entries")
    return any(old.get(k) != new.get(k) for k in fields)


def check_copies(td: Path, entries: list[dict]) -> None:
    for entry in entries:
        if entry["content"] != "compared":
            continue
        name = entry.get("baseline_file", "")
        if not re.fullmatch(r"[0-9a-f]{64}\.bin", name):
            raise OSError("基线副本记录缺失: " + entry["path"])
        file = state_child(td, "baseline", name)
        if not file.is_file() or file.stat().st_size > MAX_WATCH or sha(file.read_bytes()) != entry["sha256"]:
            raise OSError("基线副本缺失或与开工摘要不符: " + entry["path"])


def checkpoint_start(root: Path, common: Path, state: Path, task: str, watched: list[str]) -> int:
    td = task_dir(state, task)
    requested = watch_paths(root, watched)
    existing = task_record(td / "start.json")
    card = td / "TASK.md"
    if existing is not None:
        assert_owner(existing, root, common)
        if existing["phase"] == "complete":
            check_copies(td, existing["watch"])
            if not card.is_file():
                raise OSError("任务卡缺失，请从原需求恢复 " + str(card))
            print("已有开工基线，未覆盖:", td / "start.json")
            return 0
    snap = snapshot(root, common)
    if existing is None:
        initial = watched_files(root, requested)
        try:
            td.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise OSError("任务目录已存在但无开工记录，请复核 " + str(td))
        existing = {"phase": "incomplete", "snapshot": snap, "watch_paths": requested, "watch_initial": initial}
        atomic_json(td / "start.json", existing)
    else:
        if any(existing["snapshot"][k] != snap[k] for k in ("branch", "head", "status")):
            raise OSError("开工记录未完成且现场已变，请人工重核基线 " + str(td))
        requested = existing["watch_paths"]
    entries = watched_files(root, requested, td / "baseline", {x["path"]: x for x in existing["watch_initial"]})
    if any(file_changed(old, new) for old, new in zip(existing["watch_initial"], entries)):
        raise OSError("中断或采集期间关注文件内容或索引已变，请重核 " + str(td))
    check_copies(td, entries)
    try:
        with card.open("x", encoding="utf-8", newline="\n") as f:
            f.write(initial_card(task))
    except FileExistsError:
        if not card.is_file():
            raise OSError("任务卡路径不是文件: " + str(card))
    existing.update(phase="complete", watch=entries)
    atomic_json(td / "start.json", existing)
    print("开工基线:", td / "start.json")
    print("任务卡:", card)
    return 0


def resume_command(root: Path, state: Path, task: str) -> str:
    invoke = [sys.executable, str(Path(__file__).resolve()), "brief", "--task", task, "--resume"]
    if os.name == "nt":
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"
        return ("Set-Location -LiteralPath " + quote(root) + "; $env:AGENT_STATE_DIR = " + quote(state)
                + "; & " + " ".join(quote(x) for x in invoke))
    return "cd " + shlex.quote(str(root)) + " && " + shlex.join(["env", "AGENT_STATE_DIR=" + str(state), *invoke])


def checkpoint_handoff(root: Path, common: Path, state: Path, task: str, watched: list[str]) -> int:
    td = task_dir(state, task)
    start = task_record(td / "start.json")
    if not start or start["phase"] != "complete":
        print("缺少完整开工基线；请先核对现场并运行 checkpoint start", file=sys.stderr)
        return 3
    assert_owner(start, root, common)
    if not (td / "TASK.md").is_file():
        raise OSError("交接缺少任务卡: " + str(td / "TASK.md"))
    check_copies(td, start["watch"])
    old = task_record(td / "handoff.json")
    if old:
        assert_owner(old, root, common)
    paths = watch_paths(root, start["watch_paths"] + (old["watch_paths"] if old else []) + watched)
    handoff = {"snapshot": snapshot(root, common), "watch_paths": paths, "watch": watched_files(root, paths)}
    atomic_json(td / "handoff.json", handoff)
    print("任务卡:", td / "TASK.md")
    print("交接快照:", td / "handoff.json")
    print("确认旧执行者已停写后，运行接手命令:")
    print(resume_command(root, state, task))
    return 0


def committed_paths(root: Path, start_head: str | None, current_head: str | None) -> tuple[str, list[str]]:
    if not start_head or not current_head:
        return "缺少可比提交", []
    if start_head == current_head:
        return "相同 HEAD", []
    p = subprocess.run(["git", "merge-base", "--is-ancestor", start_head, current_head], cwd=root)
    if p.returncode:
        return "历史分叉或基线不可解析，需复核", []
    raw = git(root, "diff", "--no-renames", "--name-only", "-z", start_head, current_head, "--")
    return "可比", [x.decode("utf-8", "surrogateescape") for x in raw.split(b"\0") if x]


def display_paths(label: str, items) -> None:
    if not items:
        return
    print(f"{label}（显示 {min(12, len(items))}/{len(items)}）")
    for item in items[:12]:
        line = ascii(item) if any(ord(c) < 32 for c in item) else item
        print(" ", line[:240] + ("…（已截断）" if len(line) > 240 else ""))


def status_label(row: dict) -> str:
    return row["xy"] + " " + row["path"] + (" ← " + row["from"] if "from" in row else "")


def brief(root: Path, common: Path, state: Path, task: str | None, resume: bool) -> int:
    if resume and not task:
        raise UsageError("--resume 需要 --task ID")
    current = snapshot(root, common)
    print("工作树:", root, "\nGit 公共目录:", common)
    print("分支:", current["branch"] or "(detached)", "\nHEAD:", current["head"] or "(无提交)")
    td = task_dir(state, task) if task else None
    start = task_record(td / "start.json") if td and resume else None
    handoff = task_record(td / "handoff.json") if td and resume else None
    for record in (start, handoff):
        if record:
            assert_owner(record, root, common)
    drift = False
    if handoff:
        old = handoff["snapshot"]
        if old["branch"] != current["branch"] or old["head"] != current["head"]:
            print("交接后分支或 HEAD 漂移:", old["branch"], old["head"], "→", current["branch"], current["head"])
            drift = True
    counts = Counter()
    for row in current["status"]:
        xy = row["xy"]
        if xy == "??":
            counts["未跟踪"] += 1
        elif "U" in xy or xy in ("AA", "DD"):
            counts["冲突"] += 1
        else:
            if xy[0] != " ":
                counts["暂存"] += 1
            if xy[1] != " ":
                counts["未暂存"] += 1
    print("工作区状态:", dict(counts), "共", len(current["status"]), "项")
    display_paths("当前路径", [status_label(row) for row in current["status"]])
    if not td:
        return 0
    print("任务卡:", td / "TASK.md", "\n开工基线:", td / "start.json", "\n交接快照:", td / "handoff.json")
    if not resume:
        return 0
    if not (td / "TASK.md").is_file():
        print("任务卡缺失，请从原始需求恢复")
        drift = True
    if not start or start["phase"] != "complete":
        print("开工基线缺失或未完成，请核对开工现场")
        drift = True
    else:
        check_copies(td, start["watch"])
        relation, paths = committed_paths(root, start["snapshot"]["head"], current["head"])
        print("开工 → 当前提交:", relation)
        display_paths("开工至今提交的路径", paths)
        if relation not in ("相同 HEAD", "可比"):
            drift = True
        display_paths("开工时已有修改", [status_label(x) for x in start["snapshot"]["status"]])
    if not handoff:
        print("交接待重建，请确认旧执行者已停写，核对开工记录与当前现场")
        drift = True
    else:
        def rows(snap):
            return {(x["xy"], x["path"], x.get("from", "")) for x in snap["status"]}
        before = rows(handoff["snapshot"])
        after = rows(current)
        for label, changed in (("新增", after - before), ("消失", before - after)):
            display_paths("交接后路径/状态漂移 " + label,
                          [f"{xy} {path}" + (" ← " + src if src else "") for xy, path, src in sorted(changed)])
        drift |= before != after
    base = {x["path"]: x for x in (start or {}).get("watch", [])}
    old = {x["path"]: x for x in (handoff or {}).get("watch", [])}
    observed = watched_files(root, list(dict.fromkeys([*base, *old])))
    drifted, changes = [], []
    for fresh in observed:
        rel = fresh["path"]
        if rel in old and file_changed(old[rel], fresh):
            drifted.append("交接后内容或索引漂移 " + rel)
            drift = True
        if rel not in base:
            changes.append("无开工副本 " + rel)
        elif file_changed(base[rel], fresh):
            state_change = (base[rel]["content"], fresh["content"])
            action = "新增" if state_change[0] == "missing" else "删除" if state_change[1] == "missing" else "变化"
            changes.append("相对开工的内容或索引" + action + " " + rel)
        if fresh["content"] == "missing":
            changes.append("当前缺失 " + rel)
        elif fresh["content"] != "compared":
            changes.append("内容未比对 " + fresh["content"] + " " + rel)
            drift = True
    display_paths("关注路径", drifted + changes)
    print("未关注文件仅核对路径/状态。需要逐字节验收时请查开工副本和对应 Diff。")
    return 3 if drift else 0


LEVELS = {"quick": 0, "standard": 1, "full": 2}
BEARER = re.compile(r"(?i)(authorization\s*:\s*bearer\s+)\S+")
SECRET = r"(?:token|api[_-]?key|password|secret)"
SECRET_VALUE = re.compile(rf"""(?i)(["']?\b{SECRET}["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)""")


def redact(line: str) -> str:
    return SECRET_VALUE.sub(r"\1[REDACTED]", BEARER.sub(r"\1[REDACTED]", line))


def safe_command(argv: list[str]) -> list[str]:
    return ["[REDACTED]" if i and re.fullmatch(rf"(?i)--?{SECRET}", argv[i - 1])
            else redact(arg) for i, arg in enumerate(argv)]


def command(argv: list[str]) -> list[str]:
    return [sys.executable, *argv[1:]] if argv[0] == "{python}" else argv


def validate_check(check: dict, root: Path) -> None:
    import math
    cid = check["id"]
    if "manual" in check:
        if not isinstance(check["manual"], str) or not check["manual"].strip() or "argv" in check:
            raise UsageError(f"{cid} 需要人工场景说明，或单独登记 argv")
    elif "argv" not in check:
        raise UsageError(f"{cid} 缺少 argv")
    for field in ("argv", "version_argv", "depends_on", "identity_files"):
        if field in check:
            values = check[field]
            if (not isinstance(values, list) or (field != "depends_on" and not values)
                    or not all(isinstance(s, str) and s and "\0" not in s for s in values)):
                raise UsageError(f"{cid} 的 {field} 需要字符串数组")
    timeout = check.get("timeout", 120)
    if type(timeout) not in (int, float) or not 0 < timeout < math.inf:
        raise UsageError(f"{cid} 的 timeout 必须是正有限数")
    for field, default in (("pass_exit_codes", [0]), ("fail_exit_codes", [1])):
        codes = check.get(field, default)
        if not isinstance(codes, list) or not all(type(x) is int and x >= 0 for x in codes):
            raise UsageError(f"{cid} 的 {field} 需要非负整数数组")
    if set(check.get("fail_exit_codes", [1])) & set(check.get("pass_exit_codes", [0])):
        raise UsageError(f"{cid} 的通过和失败退出码重叠")
    if not isinstance(check.get("cwd", "."), str) or "\0" in check.get("cwd", "."):
        raise UsageError(f"{cid} 的 cwd 必须是目录路径")
    cwd = (root / check.get("cwd", ".")).resolve()
    if not cwd.is_relative_to(root) or not cwd.is_dir():
        raise UsageError(f"{cid} 的工作目录不存在或位于工作树外")
    for value in check.get("identity_files", []):
        path = Path(value)
        target = (root / path).resolve()
        if path.is_absolute() or path.drive or not target.is_relative_to(root) or not target.is_file():
            raise UsageError(f"{cid} 的 identity_files 必须是工作树内存在的相对文件路径: {value}")
    if "diagnostic_regex" in check:
        try:
            re.compile(check["diagnostic_regex"])
        except (TypeError, re.error) as exc:
            raise UsageError(f"{cid} 的诊断正则无效") from exc


def verify_config(root: Path, level: str, names: list[str]) -> list[dict]:
    from graphlib import CycleError, TopologicalSorter
    config_path = root / ".agentctl" / "verify.json"
    config = read_json(config_path)
    if not isinstance(config, dict) or not isinstance(config.get("profiles"), dict):
        raise UsageError("缺少验证配置: " + str(config_path))
    found = {}
    for name in names:
        if name not in config["profiles"]:
            raise UsageError("未知配置: " + name)
        profile = config["profiles"][name]
        if not isinstance(profile, list):
            raise UsageError("配置必须是检查列表: " + name)
        for check in profile:
            if not isinstance(check, dict) or not isinstance(check.get("id"), str) or not check["id"].strip():
                raise UsageError("检查缺少 ID: " + name)
            cid = check["id"]
            if not isinstance(check.get("level"), str) or check["level"] not in LEVELS:
                raise UsageError("检查层级无效: " + cid)
            if LEVELS[check["level"]] <= LEVELS[level]:
                if cid in found and found[cid] != check:
                    raise UsageError("共享检查 ID 的定义不一致: " + cid)
                validate_check(check, root)
                found[cid] = check
    # Missing/unselected prerequisites are reported by the runner without expanding scope.
    graph = {cid: [dep for dep in chk.get("depends_on", []) if dep in found] for cid, chk in found.items()}
    try:
        return [found[cid] for cid in TopologicalSorter(graph).static_order()]
    except CycleError as exc:
        raise UsageError("验证依赖成环: " + " → ".join(exc.args[1])) from exc


def diagnostic(line: str, regex) -> dict | None:
    match = regex.search(line) if regex else re.search(r"(?i)\b(error|fail(?:ed)?|warning)\b", line)
    if not match:
        return None
    fields = {k: v for k, v in match.groupdict().items() if v is not None}
    if "line" in fields:
        fields["line_number"] = fields.pop("line")
    # A path identifies a file, not an individual finding. The adapter must supply a stable key.
    if fields.get("key"):
        parts = (fields.get(k, "") for k in ("rule", "language", "key", "path"))
        fingerprint = "|".join(s.replace("%", "%25").replace("|", "%7C") for s in parts)
        fields["fingerprint"] = fingerprint
    fields["line"] = line.rstrip("\r\n")
    return fields


def stop_check(proc):
    # POSIX check commands get their own process group. On Windows only the process is owned.
    if os.name == "nt":
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


def run_check(root: Path, check: dict, run_dir: Path, unmet: list[str]) -> dict:
    cid = check["id"]
    cwd = (root / check.get("cwd", ".")).resolve()
    argv = command(check["argv"]) if "argv" in check else []
    result = {"id": cid, "status": "NOT_RUN", "raw_exit": None, "reason": None, "cwd": str(cwd),
              "command": safe_command(argv), "duration_s": 0, "diagnostics": []}
    if unmet or "manual" in check:
        result["reason"] = "依赖未通过或未选择: " + ", ".join(unmet) if unmet else "必需人工验证: " + check["manual"]
        return result
    log_path = run_dir / (sha(cid.encode())[:16] + ".log")
    result["log"] = str(log_path)
    started = time.monotonic()
    timeout = check.get("timeout", 120)
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                start_new_session=os.name != "nt",
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except OSError as exc:
        result["reason"] = f"无法启动 {argv[0]}: {exc}"
        return result

    regex = re.compile(check["diagnostic_regex"]) if "diagnostic_regex" in check else None
    items, reader_error = [], []

    def stream():
        try:
            with proc.stdout as output, log_path.open("w", encoding="utf-8", newline="\n") as logfile:
                for line in output:
                    safe = redact(line)
                    logfile.write(safe)
                    item = diagnostic(safe, regex)
                    if item is not None:
                        items.append(item)
        except (OSError, ValueError) as exc:
            reader_error.append(str(exc))

    reader = threading.Thread(target=stream, daemon=True)
    reader.start()
    try:
        proc.wait(timeout=timeout)
        reader.join(max(0, started + timeout - time.monotonic()))
        if reader.is_alive():
            raise subprocess.TimeoutExpired(argv, timeout)
    except subprocess.TimeoutExpired:
        stop_check(proc)
        reader.join(0.5)
        result["reason"] = "超时，已终止本次检查。后台子进程和测试输出仍需核对。"
    except BaseException:
        stop_check(proc)
        reader.join(0.5)
        raise
    result.update(raw_exit=proc.returncode, duration_s=round(time.monotonic() - started, 3),
                  diagnostics=items.copy())
    if not result["reason"]:
        if reader_error:
            result["reason"] = "未能读取完整日志: " + reader_error[0]
        elif proc.returncode in check.get("pass_exit_codes", [0]):
            result["status"] = "PASS"
        elif proc.returncode in check.get("fail_exit_codes", [1]):
            result["status"] = "FAIL"
        else:
            result["reason"] = f"工具退出码 {proc.returncode} 未登记，需复核日志"
    return result


def tool_version(root: Path, check: dict) -> str | None:
    if not check.get("version_argv"):
        return None
    try:
        p = subprocess.run(command(check["version_argv"]), cwd=(root / check.get("cwd", ".")).resolve(),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=5, text=True, encoding="utf-8", errors="replace")
        value = redact(p.stdout.strip())[:500]
        return value if p.returncode == 0 and value else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def diagnostic_counts(checks: list[dict]) -> Counter:
    return Counter(r["id"] + "|" + d["fingerprint"]
                   for r in checks for d in r["diagnostics"] if d.get("fingerprint"))


def identity_files(root: Path, check: dict) -> dict | None:
    """Hash explicitly declared checker/rule files, never the scanned input files."""
    if not check.get("identity_files"):
        return None
    digests = {}
    try:
        for value in check["identity_files"]:
            target = (root / value).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                return None
            with target.open("rb") as source:
                digests[value] = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        return None
    return digests


def compare_reports(report: dict, old: dict | None, baseline: str) -> dict:
    comparison = {"run_id": baseline, "comparable": False}
    if not old or not isinstance(old, dict):
        return dict(comparison, reason="开工报告缺失或未完成，无法归因")
    if old.get("identity_version") != 2 or report.get("identity_version") != 2:
        return dict(comparison, reason="报告缺少新版身份凭据，请重新建立基线")
    if not isinstance(old.get("snapshot"), dict) or not isinstance(old.get("profiles"), list) or not all(
            isinstance(name, str) for name in old["profiles"]):
        return dict(comparison, reason="开工报告格式不完整，无法归因")
    for field in ("worktree", "git_common_dir"):
        if old.get("snapshot", {}).get(field) != report["snapshot"][field]:
            return dict(comparison, reason="工作树不同，无法归因")
    if old.get("level") != report["level"] or sorted(old.get("profiles", [])) != sorted(report["profiles"]):
        return dict(comparison, reason="验证范围不同，无法归因")
    try:
        for side in (old["checks"], report["checks"]):
            if not side or any(r["status"] not in ("PASS", "FAIL") or not r.get("tool_version")
                               or r.get("tool_version") == "版本无法取得" for r in side):
                return dict(comparison, reason="缺少完整检查或工具版本，无法归因")
            for r in side:
                if not r.get("identity_files_sha256"):
                    return dict(comparison, reason="检查器身份文件未登记、不可读取或运行中变化，无法归因")
                if (r["status"] == "FAIL" and not r["diagnostics"]) or any(
                        not d.get("key") or not d.get("fingerprint") for d in r["diagnostics"]):
                    return dict(comparison, reason="缺少可定位的逐项诊断，无法归因")
        def identity(side):
            return {r["id"]: (r["config_sha256"], r["tool_version"], r["identity_files_sha256"]) for r in side}
        if identity(old["checks"]) != identity(report["checks"]):
            return dict(comparison, reason="检查定义、工具版本或身份文件有变化，无法归因")
        before, after = diagnostic_counts(old["checks"]), diagnostic_counts(report["checks"])
    except (KeyError, TypeError, AttributeError):
        return dict(comparison, reason="开工报告格式不完整，无法归因")
    return dict(comparison, comparable=True, existing=dict(before & after),
                new=dict(after - before), resolved=dict(before - after))


def report_samples(report: dict) -> None:
    comparison = report.get("baseline", {})
    new = Counter(comparison.get("new", {}))
    if comparison.get("comparable"):
        print("基线比较", *(f"{label} {sum(comparison[key].values())}"
              for label, key in (("原有", "existing"), ("新增", "new"), ("已修复", "resolved"))))
    elif comparison:
        print(comparison["reason"])
    fresh, other = [], []
    for r in report["checks"]:
        for item in r["diagnostics"]:
            key = r["id"] + "|" + item.get("fingerprint", "")
            label = r["id"]
            group = other
            if new[key]:
                new[key] -= 1
                label = "新增 " + label
                group = fresh
            if len(group) < 8:
                line = item["line"]
                group.append((label, line[:300] + ("…（已截断）" if len(line) > 300 else "")))
    samples = (fresh + other)[:8]
    for label, line in samples:
        print(" 诊断:", label, line)
    print(f"诊断显示 {len(samples)}/{report['diagnostic_count']}")


def verify(root: Path, common: Path, state: Path, level: str, names: list[str], task: str | None,
           baseline: str | None) -> int:
    names = list(dict.fromkeys(names))
    checks = verify_config(root, level, names)
    if task:
        td = task_dir(state, task)
        start = task_record(td / "start.json")
        if start:
            assert_owner(start, root, common)
    runs = state_child(state, "runs")
    old = None
    if baseline:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", baseline):
            raise UsageError("基线运行编号无效")
        source = state_child(state, "runs", baseline, "summary.json")
        try:
            old = read_json(source)
        except UsageError:
            old = None
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12]
    run_dir = runs / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    snap = snapshot(root, common)
    results = {}
    for check in checks:
        unmet = [x for x in check.get("depends_on", []) if results.get(x, {}).get("status") != "PASS"]
        before_identity = identity_files(root, check)
        result = run_check(root, check, run_dir, unmet)
        result["tool_version"] = tool_version(root, check) if result["status"] in ("PASS", "FAIL") else None
        after_identity = identity_files(root, check)
        result["identity_files_sha256"] = before_identity if before_identity == after_identity else None
        result["config_sha256"] = sha(json.dumps(check, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        results[check["id"]] = result
    statuses = {r["status"] for r in results.values()}
    code = 1 if "FAIL" in statuses else 0 if statuses == {"PASS"} else 3
    report = {"run_id": run_id, "created_at": now(), "identity_version": 2, "task": task, "profiles": names,
              "level": level, "snapshot": snap, "status": {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[code],
              "exit_code": code, "checks": list(results.values()),
              "diagnostic_count": sum(len(r["diagnostics"]) for r in results.values())}
    if not checks:
        report["reason"] = "所选层级和配置未登记检查"
    if baseline:
        report["baseline"] = compare_reports(report, old, baseline)
    target = run_dir / "summary.json"
    atomic_json(target, report)
    print("运行:", run_id, "结果:", report["status"], "退出码:", code)
    if "reason" in report:
        print(report["reason"])
    for r in results.values():
        print(" ", r["id"], r["status"], r["reason"] or "")
    report_samples(report)
    print("完整证据:", target)
    return code


def review_scope(root: Path, allowed: list[str]) -> int:
    prefixes = []
    for raw in allowed:
        value = raw.replace("\\", "/").rstrip("/")
        if not value or value.startswith("/") or ":" in value.split("/")[0] or any(part in ("", ".", "..") for part in value.split("/")):
            raise UsageError("scope paths must be relative, non-empty and contain no dot segments")
        prefixes.append(value)
    records = status_records(root)
    outside = []
    for record in records:
        for path in (record["path"], record.get("from")):
            if path is not None and not any(path == p or path.startswith(p + "/") for p in prefixes):
                outside.append(path)
    print(json.dumps({"status": records, "outside_scope": outside}, ensure_ascii=True, indent=2))
    print("Includes pre-existing changes; does not review content, ignored files or commits.", file=sys.stderr)
    return 1 if outside else 0

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_scope = sub.add_parser("scope")
    p_scope.add_argument("--allow", action="append", required=True)
    p_brief = sub.add_parser("brief")
    p_brief.add_argument("--task")
    p_brief.add_argument("--resume", action="store_true")
    p_cp = sub.add_parser("checkpoint")
    p_cp.add_argument("phase", choices=("start", "handoff"))
    p_cp.add_argument("task")
    p_cp.add_argument("--watch", action="append", default=[])
    p_verify = sub.add_parser("verify")
    p_verify.add_argument("level", choices=tuple(LEVELS))
    p_verify.add_argument("profiles", nargs="+")
    p_verify.add_argument("--task")
    p_verify.add_argument("--baseline")
    args = parser.parse_args(argv)
    try:
        root, common = worktree()
        if args.command == "scope":
            return review_scope(root, args.allow)

        state = state_root(common)
        if args.command == "brief":
            return brief(root, common, state, args.task, args.resume)
        if args.command == "verify":
            return verify(root, common, state, args.level, args.profiles, args.task, args.baseline)
        if args.phase == "start":
            return checkpoint_start(root, common, state, args.task, args.watch)
        return checkpoint_handoff(root, common, state, args.task, args.watch)
    except UsageError as exc:
        print("使用错误:", exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("证据未能完整写入或读取，请检查状态目录并重试:", exc, file=sys.stderr)
        return 3


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
