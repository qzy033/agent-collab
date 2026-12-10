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
    raw = git(cwd, "rev-parse", flag).decode("utf-8", "surrogateescape").strip()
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


def task_dir(state: Path, task: str) -> Path:
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (not TASK_ID.fullmatch(task) or task in (".", "..") or task.endswith((".", " "))
            or task.split(".")[0].upper() in reserved):
        raise UsageError("任务 ID 只能是单一名称，不能含路径分隔符、控制字符或首尾句点")
    return state / "tasks" / task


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
    if rel == ".":
        raise UsageError("--watch 必须指向文件")
    # Keep the original path so a symlink is never copied as an ordinary file.
    return rel, raw


def index_blob(root: Path, rel: str) -> str | None:
    raw = git(root, "ls-files", "--stage", "-z", "--", rel)
    matches = []
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, _, name = row.partition(b"\t")
        if name.decode("utf-8", "surrogateescape") == rel:
            fields = meta.split()
            if len(fields) >= 3:
                matches.append({"stage": fields[2].decode(), "blob": fields[1].decode()})
    return matches[0]["blob"] if len(matches) == 1 and matches[0]["stage"] == "0" else None


def watch_entry(root: Path, rel: str, copy_to: Path | None = None) -> dict:
    _, target = resolve_watch(root, rel)
    item = {"path": rel, "index_blob": index_blob(root, rel)}
    if target.is_symlink():
        item["content"] = "not_compared_symlink"
    elif not target.exists():
        item["content"] = "missing"
    elif not target.is_file():
        item["content"] = "not_compared_non_regular"
    elif target.stat().st_size > MAX_WATCH:
        item["content"] = "not_compared_over_1MiB"
    else:
        data = target.read_bytes()
        item.update({"content": "compared", "sha256": sha(data), "bytes": len(data)})
        if copy_to is not None:
            copy_to.parent.mkdir(parents=True, exist_ok=True)
            with copy_to.open("xb") as f:
                f.write(data)
            item["baseline_file"] = copy_to.name
    return item


def atomic_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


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


def checkpoint_start(root: Path, common: Path, state: Path, task: str, watched: list[str]) -> int:
    td = task_dir(state, task)
    snap = snapshot(root, common)
    requested = list(dict.fromkeys(resolve_watch(root, x)[0] for x in watched))
    existing = read_json(td / "start.json")
    if existing:
        if existing["snapshot"]["worktree"] != str(root):
            raise UsageError("任务 ID 已属于另一工作树: " + str(td))
        if existing.get("phase") == "complete":
            print("已有开工基线，未覆盖:", td / "start.json")
            return 0
        if existing["snapshot"]["head"] != snap["head"] or existing["snapshot"]["status"] != snap["status"]:
            print("开工记录未完成且现场已变；请人工核对原始基线:", td, file=sys.stderr)
            return 3
        requested = existing["watch_paths"]
        if existing.get("watch_initial") != [watch_entry(root, rel) for rel in requested]:
            print("中断后关注文件内容或索引已变；请人工重核开工基线:", td, file=sys.stderr)
            return 3
    else:
        td.mkdir(parents=True, exist_ok=True)
        existing = {"phase": "incomplete", "snapshot": snap, "watch_paths": requested,
                    "watch_initial": [watch_entry(root, rel) for rel in requested]}
        try:
            with (td / "start.json").open("x", encoding="utf-8") as f:
                json.dump(existing, f, ensure_ascii=False, indent=2)
        except FileExistsError:
            raise UsageError("另一进程正在建立该任务基线")
    entries = []
    baseline = td / "baseline"
    for rel in requested:
        dest = baseline / (sha(rel.encode("utf-8", "surrogateescape")) + ".bin")
        prior = dest.read_bytes() if dest.exists() else None
        entry = watch_entry(root, rel, dest if prior is None else None)
        expected = existing["watch_initial"][len(entries)]
        if (entry["content"] != expected["content"] or entry.get("sha256") != expected.get("sha256")
                or entry["index_blob"] != expected["index_blob"]):
            print("采集期间关注文件已变；请人工重核开工基线:", rel, file=sys.stderr)
            return 3
        if prior is not None:
            if entry.get("sha256") != sha(prior):
                print("开工副本与当前文件不一致，需重核:", rel, file=sys.stderr)
                return 3
            entry["baseline_file"] = dest.name
        entries.append(entry)
    existing.update({"phase": "complete", "watch": entries})
    atomic_json(td / "start.json", existing)
    card = td / "TASK.md"
    try:
        with card.open("x", encoding="utf-8", newline="\n") as f:
            f.write(initial_card(task))
    except FileExistsError:
        pass
    print("开工基线:", td / "start.json")
    print("任务卡:", card)
    return 0


def checkpoint_handoff(root: Path, common: Path, state: Path, task: str, watched: list[str]) -> int:
    td = task_dir(state, task)
    start = read_json(td / "start.json")
    if not start or start.get("phase") != "complete":
        print("缺少完整开工基线；请先核对现场并运行 checkpoint start", file=sys.stderr)
        return 3
    if start["snapshot"]["worktree"] != str(root):
        raise UsageError("任务 ID 已属于另一工作树: " + str(td))
    paths = list(dict.fromkeys(start["watch_paths"] + [resolve_watch(root, x)[0] for x in watched]))
    handoff = {"snapshot": snapshot(root, common), "watch_paths": paths,
               "watch": [watch_entry(root, rel) for rel in paths]}
    atomic_json(td / "handoff.json", handoff)
    invoke = [sys.executable, str(Path(__file__).resolve()), "brief", "--task", task, "--resume"]
    call = subprocess.list2cmdline(invoke) if os.name == "nt" else shlex.join(invoke)
    print("交接快照:", td / "handoff.json")
    print("接手指令: 在工作树", root, "读取", td / "TASK.md", "并运行:", call)
    return 0


def committed_paths(root: Path, start_head: str | None, current_head: str | None) -> tuple[str, list[str]]:
    if not start_head or not current_head:
        return "缺少可比提交", []
    if start_head == current_head:
        return "相同 HEAD", []
    p = subprocess.run(["git", "merge-base", "--is-ancestor", start_head, current_head], cwd=root)
    if p.returncode:
        return "历史分叉或基线不可解析，需复核", []
    raw = git(root, "diff", "--name-only", "-z", start_head, current_head)
    return "可比", [x.decode("utf-8", "surrogateescape") for x in raw.split(b"\0") if x]


def brief(root: Path, common: Path, state: Path, task: str | None, resume: bool) -> int:
    if resume and not task:
        raise UsageError("--resume 需要 --task ID")
    current = snapshot(root, common)
    counts: dict[str, int] = {}
    for row in current["status"]:
        xy = row["xy"]
        kind = "未跟踪" if xy == "??" else "冲突" if "U" in xy or xy in ("AA", "DD") else "其他修改"
        counts[kind] = counts.get(kind, 0) + 1
    print("工作树:", root, "\nGit 公共目录:", common)
    print("分支:", current["branch"] or "(detached)", "\nHEAD:", current["head"] or "(无提交)")
    print("工作区状态:", counts, "共", len(current["status"]), "项")
    for row in current["status"][:12]:
        print(" ", row["xy"], row["path"], "← " + row["from"] if "from" in row else "")
    if len(current["status"]) > 12:
        print(f"  显示 12/{len(current['status'])}；完整清单在 Git 状态中")
    if not task:
        return 0
    td = task_dir(state, task)
    print("任务卡:", td / "TASK.md", "\n开工基线:", td / "start.json", "\n交接快照:", td / "handoff.json")
    if not resume:
        return 0
    start = read_json(td / "start.json")
    handoff = read_json(td / "handoff.json")
    incomplete = False
    if not start or start.get("phase") != "complete":
        print("开工基线缺失或未完成，需重建")
        incomplete = True
    else:
        relation, paths = committed_paths(root, start["snapshot"]["head"], current["head"])
        print("开工 → 当前提交:", relation, "路径", paths[:12], f"显示 {min(12,len(paths))}/{len(paths)}")
        if relation not in ("相同 HEAD", "可比"):
            incomplete = True
        prior_status = {(x["path"], x["xy"], x.get("from")) for x in start["snapshot"]["status"]}
        print("开工时已有修改:", len(prior_status), "项；归属需执行者核实")
    if not handoff:
        print("交接待重建；已有开工基线可供复核")
        return 3
    old = handoff["snapshot"]
    if old["worktree"] != str(root) or old["git_common_dir"] != str(common):
        print("工作树身份变化，暂停接手")
        return 3
    if old["branch"] != current["branch"] or old["head"] != current["head"]:
        print("交接后分支或 HEAD 漂移:", old["branch"], old["head"], "→", current["branch"], current["head"])
        incomplete = True
    before = {(x["path"], x["xy"], x.get("from")) for x in old["status"]}
    after = {(x["path"], x["xy"], x.get("from")) for x in current["status"]}
    if before != after:
        print("交接后路径/状态漂移；新增或变更:", sorted(after-before)[:12], "消失:", sorted(before-after)[:12])
        incomplete = True
    baseline_by_path = {x["path"]: x for x in start.get("watch", [])} if start else {}
    for old_entry in handoff["watch"]:
        rel = old_entry["path"]
        fresh = watch_entry(root, rel)
        if old_entry.get("sha256") != fresh.get("sha256") or old_entry["content"] != fresh["content"] or old_entry["index_blob"] != fresh["index_blob"]:
            print("交接后内容或索引漂移:", rel)
            incomplete = True
        elif fresh["content"] != "compared":
            print("内容未比对:", rel, fresh["content"])
        if rel not in baseline_by_path:
            print("无开工副本:", rel)
        elif baseline_by_path[rel].get("sha256") != fresh.get("sha256"):
            print("相对开工内容已变:", rel)
    if not handoff["watch"] and before == after:
        print("仅核对路径/状态；未关注文件的内容须按需核对")
    return 3 if incomplete else 0


LEVELS = {"quick": 0, "standard": 1, "full": 2}
SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)\S+"),
    re.compile(r"(?i)\b(token|api[_-]?key|password|secret)\s*[:=]\s*\S+"),
]


def redact(line: str) -> str:
    line = SECRET_PATTERNS[0].sub(r"\1[REDACTED]", line)
    line = SECRET_PATTERNS[1].sub(lambda m: m.group(1) + "=[REDACTED]", line)
    return line


def verify_config(root: Path, level: str, names: list[str]) -> list[dict]:
    config_path = root / ".agentctl" / "verify.json"
    config = read_json(config_path)
    if not isinstance(config, dict) or not isinstance(config.get("profiles"), dict):
        raise UsageError("缺少验证配置: " + str(config_path))
    unknown = [x for x in names if x not in config["profiles"]]
    if unknown:
        raise UsageError("未知配置: " + ", ".join(unknown))
    found: dict[str, dict] = {}
    for name in names:
        profile = config["profiles"][name]
        if not isinstance(profile, list):
            raise UsageError("配置必须是检查列表: " + name)
        for check in profile:
            if not isinstance(check, dict) or not isinstance(check.get("id"), str):
                raise UsageError("检查缺少 ID: " + name)
            if check.get("level") not in LEVELS:
                raise UsageError("检查层级无效: " + check["id"])
            if LEVELS[check["level"]] > LEVELS[level]:
                continue
            cid = check["id"]
            if cid in found:
                if found[cid] != check:
                    raise UsageError("共享检查 ID 的定义不一致: " + cid)
                continue
            if "manual" not in check:
                argv = check.get("argv")
                if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
                    raise UsageError("检查 argv 必须是非空参数数组: " + cid)
            if not isinstance(check.get("timeout", 120), (int, float)) or check.get("timeout", 120) <= 0:
                raise UsageError("超时必须大于零: " + cid)
            if not isinstance(check.get("pass_exit_codes", [0]), list):
                raise UsageError("pass_exit_codes 必须是数组: " + cid)
            if not all(isinstance(x, int) for x in check.get("pass_exit_codes", [0])):
                raise UsageError("pass_exit_codes 必须是整数数组: " + cid)
            for field in ("version_argv", "depends_on"):
                if field in check and (not isinstance(check[field], list) or not all(isinstance(x, str) and x for x in check[field])):
                    raise UsageError(field + " 必须是字符串数组: " + cid)
            if "diagnostic_regex" in check:
                try:
                    re.compile(check["diagnostic_regex"])
                except (TypeError, re.error) as exc:
                    raise UsageError("诊断正则无效: " + cid) from exc
            cwd = (root / check.get("cwd", ".")).resolve()
            if not cwd.is_relative_to(root) or not cwd.is_dir():
                raise UsageError("检查工作目录不存在或位于工作树外: " + cid)
            found[cid] = check
    return list(found.values())


def diagnostics(log: str, check: dict) -> list[dict]:
    pattern = check.get("diagnostic_regex")
    regex = re.compile(pattern) if pattern else None
    out = []
    for line in log.splitlines():
        match = regex.search(line) if regex else None
        if regex and not match:
            continue
        if not regex and not re.search(r"(?i)\b(error|fail(?:ed)?|warning)\b", line):
            continue
        fields = match.groupdict() if match else {}
        fields = {k: v for k, v in fields.items() if v is not None}
        if "line" in fields:
            fields["line_number"] = fields.pop("line")
        fields["line"] = line[:2000]
        fields["fingerprint"] = "|".join(str(fields.get(k, "")) for k in ("rule", "language", "key", "path")) if match else re.sub(r"\bline\s+\d+\b|:\d+(?::\d+)?", ":#", line, flags=re.I)
        out.append(fields)
    return out


def run_check(root: Path, check: dict, run_dir: Path) -> dict:
    cid = check["id"]
    result = {"id": cid, "status": "NOT_RUN", "raw_exit": None, "reason": None,
              "command": check.get("argv"), "duration_s": 0, "diagnostics": []}
    if check.get("manual"):
        result["reason"] = "必需人工验证: " + str(check["manual"])
        return result
    argv = check["argv"]
    cwd = (root / check.get("cwd", ".")).resolve()
    log_path = run_dir / (sha(cid.encode())[:16] + ".log")
    result["log"] = str(log_path)
    started = time.monotonic()
    creation = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    try:
        with log_path.open("w", encoding="utf-8", newline="\n") as logfile:
            p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace", **creation)
            reader_error = []

            def stream():
                try:
                    assert p.stdout is not None
                    for line in p.stdout:
                        safe = redact(line)
                        logfile.write(safe)
                        result["diagnostics"].extend(diagnostics(safe, check))
                    logfile.flush()
                except Exception as exc:
                    reader_error.append(str(exc))

            reader = threading.Thread(target=stream, daemon=True)
            reader.start()
            try:
                p.wait(timeout=check.get("timeout", 120))
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    p.kill()
                else:
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                result["reason"] = "超时；只终止本次启动的进程组，测试输出仍需核对"
            reader.join(timeout=10)
            if reader.is_alive() or reader_error:
                result["reason"] = "日志读取未完成: " + (reader_error[0] if reader_error else "读取线程未退出")
            result["raw_exit"] = p.returncode
            if result["reason"] is None:
                result["status"] = "PASS" if p.returncode in check.get("pass_exit_codes", [0]) else "FAIL"
    except FileNotFoundError:
        result["reason"] = "已登记的检查工具缺失: " + argv[0]
    except OSError as exc:
        result["reason"] = "运行错误: " + str(exc)
    result["duration_s"] = round(time.monotonic() - started, 3)
    return result


def tool_version(root: Path, check: dict) -> str | None:
    argv = check.get("version_argv")
    if not argv:
        return None
    try:
        p = subprocess.run(argv, cwd=(root / check.get("cwd", ".")).resolve(),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5,
                           text=True, encoding="utf-8", errors="replace")
        value = redact(p.stdout.strip())[:500]
        return value if p.returncode == 0 and value else "版本无法取得"
    except (OSError, subprocess.TimeoutExpired):
        return "版本无法取得"


def verify(root: Path, common: Path, state: Path, level: str, names: list[str], task: str | None,
           baseline: str | None) -> int:
    checks = verify_config(root, level, names)  # Validate before running anything.
    if task:
        task_dir(state, task)
    old = None
    if baseline:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", baseline):
            raise UsageError("基线运行编号无效")
        old = read_json(state / "runs" / baseline / "summary.json")
        if not old:
            raise UsageError("基线运行不存在: " + baseline)
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    run_dir = state / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    snap = snapshot(root, common)
    results = []
    for check in checks:
        deps = check.get("depends_on", [])
        unmet = [x for x in deps if not any(y["id"] == x and y["status"] == "PASS" for y in results)]
        if unmet:
            results.append({"id": check["id"], "status": "NOT_RUN", "raw_exit": None,
                            "reason": "依赖未通过: " + ", ".join(unmet), "diagnostics": []})
        else:
            results.append(run_check(root, check, run_dir))
        results[-1]["tool_version"] = tool_version(root, check) if results[-1]["status"] in ("PASS", "FAIL") else None
        results[-1]["config_sha256"] = sha(json.dumps(check, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    failed = any(x["status"] == "FAIL" for x in results)
    incomplete = not results or any(x["status"] == "NOT_RUN" for x in results)
    code = 1 if failed else 3 if incomplete else 0
    all_diag = [{"check": r["id"], **d} for r in results for d in r["diagnostics"]]
    report = {"run_id": run_id, "created_at": now(), "task": task, "profiles": names,
              "level": level, "snapshot": snap, "status": "FAIL" if failed else "INCOMPLETE" if incomplete else "PASS",
              "exit_code": code, "checks": results, "diagnostic_count": len(all_diag)}
    if old:
        versions_known = all(x.get("tool_version") not in (None, "版本无法取得") for x in results if x.get("command"))
        compatible = (versions_known and old.get("profiles") == names and old.get("level") == level
                      and old.get("snapshot", {}).get("git_common_dir") == str(common)
                      and [(x["id"], x.get("config_sha256"), x.get("tool_version")) for x in old.get("checks", [])]
                      == [(x["id"], x.get("config_sha256"), x.get("tool_version")) for x in results])
        report["baseline"] = {"run_id": baseline, "comparable": compatible}
        if compatible:
            old_counts = Counter(r["id"] + "|" + d["fingerprint"] for r in old["checks"] for d in r.get("diagnostics", []))
            new_counts = Counter(d["check"] + "|" + d["fingerprint"] for d in all_diag)
            report["baseline"].update({"new": dict(new_counts - old_counts), "resolved": dict(old_counts - new_counts)})
        else:
            report["baseline"]["reason"] = "项目、配置、工具版本、层级或检查集合不同，无法归因"
    atomic_json(run_dir / "summary.json", report)
    print("运行:", run_id, "结果:", report["status"], "退出码:", code)
    for r in results:
        print(" ", r["id"], r["status"], r.get("reason") or "")
    for d in all_diag[:8]:
        print(" 诊断:", d["check"], d["line"][:300] + ("…" if len(d["line"]) > 300 else ""))
    print(f"诊断显示 {min(8,len(all_diag))}/{len(all_diag)}；完整证据: {run_dir / 'summary.json'}")
    if old:
        print("基线:", report["baseline"])
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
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
    sys.exit(main())
