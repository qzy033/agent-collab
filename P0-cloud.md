# P0 云端调查记录

2026-12-10。当前工作区是新建的 Linux 云端工作区，原本没有 Git 项目。用户选择先在云端建立可迁移的独立工具，之后接入本地环境。

云端交付工作树为 `/workspace/agent-collab`，本地 Git 分支为 `main`，无远端。自检配置为 `.agentctl/verify.json`；从该工作树运行 `python agentctl.py verify standard tools` 已完成语法与 8 个离线验收用例。状态与验证报告保存在 `/workspace/shared/agent-collab-state`。

| 已有能力和证据 | 复用或缺口 | 本地接入时准确路径或命令 |
|---|---|---|
| 附件为 v0.2 实施计划，已读正文 | 复用其 §4–7 的任务卡、快照、验证契约 | 本目录 `README.md`、`agentctl.py` |
| 云端有 Python 3.12.14 和 Git 2.56.1，离线测试可运行 | 复用 Python 标准库与 Git | 云端命令为 `python --version`、`git --version`；Windows 本机版本待核实 |
| `/workspace` 原先没有 Git 工作树、`AGENTS.md` 或任务卡 | 本目录提供工具与规则示例；真实项目入口待填 | 目标项目根目录、适用规则和工作树待填 |
| 当前环境是 Linux；本地目标是 Windows | 云端用临时 Git 仓库验证行为；Windows 文件系统与 PowerShell 须本机复测 | `%LOCALAPPDATA%` 或 `AGENT_STATE_DIR` 的实际路径待填 |
| 连接的 GitHub 中有两个 HOI4 仓库，但没有证据证明它们是目标项目 | 不擅自改动或选定其中一个 | 目标仓库或本地工作树待填 |
| 没有 HOI4 游戏目录、测试 MOD、`validate_loc.py` 或 DSH 本地客户端 | `loc` 校验配置暂为示例；不执行真实 DSH 计费调用 | 校验器帮助、退出码、游戏目录及 DSH 入口待核实 |

## 阶段文件与验收

| 阶段 | 云端交付 | 接入目标项目后还需确认 | 回滚 |
|---|---|---|---|
| P1 | `AGENTS.example.md`、任务卡模板（由 `checkpoint start` 生成） | 项目权威规则入口、Codex/DSH 各自实际加载内容 | 删除项目新增的简短规则和模板；原规则备份复原 |
| P2 | `agentctl.py` 的 `brief`、`checkpoint`、临时 Git 仓库测试 | 两个客户端能读写同一状态目录，停写交接流程 | 停用命令；保留任务卡与快照供人工核对 |
| P3 | `verify`、配置样例、通过/失败/缺工具/超时测试 | 真实 `loc` 等入口、范围、诊断格式、游戏内测试 | 移除项目 `.agentctl/verify.json`，回用原校验命令 |

首个本地试点建议为计划 §6 的重复本地化键任务。须在项目实际加载范围内证明目标键恰好定义一次，并用开工原始字节核对只删除指定行。当前没有项目文件，尚未执行此试点。
