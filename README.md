# AgentCollab：可迁移的 Git 交接与验证工具

此目录依据《GPT + DSH 多 Agent 协同开发实施计划》v0.2 实现云端独立版本。适用于 Python 3.11+、Git 工作树；仅使用 Python 标准库。`agentctl.py` 从**目标 Git 工作树内**调用，不启动模型，也不访问认证文件。

云端工具仓库自带 `.agentctl/verify.json` 的 `tools` 配置，可运行 `python agentctl.py verify standard tools` 验证工具自身。迁移到 HOI4 项目时，仍须在那个项目建立自己的校验配置；`verify.example.json` 只是格式样例。

在此云端工作区可用 `./cloud-run.sh brief` 或 `./cloud-run.sh verify standard tools`，它会把状态统一放在 `/workspace/shared/agent-collab-state`。迁移到 Windows 后按下文设置 `AGENT_STATE_DIR`，直接调用 `agentctl.py`。

## 三个命令

```sh
python /path/to/agentctl.py brief
python /path/to/agentctl.py checkpoint start LOC-07 --watch 'localisation/A.yml'
python /path/to/agentctl.py checkpoint handoff LOC-07
python /path/to/agentctl.py brief --task LOC-07 --resume
python /path/to/agentctl.py verify standard loc --task LOC-07
```

`brief` 只读，显示工作树、分支、HEAD、变更计数和代表路径。`checkpoint start` 新建唯一任务卡及开工快照；重复调用保留原卡和原始基线。`--watch` 只接受工作树相对路径，显式指定要逐字节保存的小文本，单文件上限 1 MiB。`checkpoint handoff` 原子替换交接快照并输出接手命令。交出前由人确认旧执行者和其他写入进程已停写，更新卡里的进展与下一步。

`brief --resume` 核对交接后的 HEAD、分支、Git 路径与状态，以及关注文件的字节摘要和索引 blob。未关注文件只核对路径与状态；必要时接手者应展开实际文件和 Diff。开工后的提交路径会单独显示。换工作树复用同一个任务 ID 会报冲突。

## 状态目录

两端必须能读写同一状态目录。推荐用环境变量 `AGENT_STATE_DIR` 指定**绝对路径**。未设置时，Windows 使用 `%LOCALAPPDATA%\AgentCollab\<repo-key>`；Linux 使用 `$XDG_STATE_HOME/AgentCollab/<repo-key>` 或用户状态目录。`repo-key` 由规范化的 Git 公共目录路径生成，同一仓库的多个工作树使用同一位置。不同电脑或独立克隆应传递任务卡、快照和必要的未提交文件，并在目标工作树建立新的基线。

```powershell
$env:AGENT_STATE_DIR = 'C:\AgentCollabState\MyMod'
$pythonExe = (Get-Command python).Source
$agentCtl = 'C:\Tools\AgentCollab\agentctl.py'
& $pythonExe $agentCtl brief
```

任务卡在 `tasks/<ID>/TASK.md`，快照在同目录 `start.json` 和 `handoff.json`，关注文件的开工原始字节在 `baseline/`。验证日志和 `summary.json` 在 `runs/<run-id>/`。[TASK.template.md](TASK.template.md) 可供手工建卡参考。不要把含私人文本的状态目录提交到团队仓库。若用项目内的已忽略目录，先核对 `.gitignore` 和两个客户端的访问范围。

## 验证配置

在目标项目根目录创建 `.agentctl/verify.json`。按项目现有入口登记固定参数数组；不要把任务文本拼进命令。配置格式见 [verify.example.json](verify.example.json)。同一次调用内，共享的检查 ID 只执行一次；`quick`、`standard`、`full` 逐层累加。任何未知配置在检查启动前报错。人工检查用 `manual` 描述，会在报告中标为 `NOT_RUN`。诊断正则可用 `rule`、`language`、`key`、`path` 命名捕获组，供基线归因。没有正则时只提取含 error、fail、warning 的行。

`--baseline RUN_ID` 对照相同项目、配置、层级、检查定义与已登记工具版本的报告。若没有可靠的 `version_argv`，会标记“无法归因”。行号只作为定位信息。缺少细粒度诊断时报告仍保留原失败状态，新增错误的归因可能不完整。报告绑定运行时的 Git 状态；工作区改变后应重跑受影响检查。

退出码：`0` 全部必需项通过；`1` 至少一个实际检查失败；`2` 参数或配置错误；`3` 缺工具、超时、人工项待做或接手证据不完整。失败和未运行项可同时出现在同一报告中。

## 迁移到本地项目

1. 把此目录复制到两端能访问的位置，运行 `python --version` 和 `git --version`。确认 Python 3.11+。
2. 在真正的项目工作树调查项目规则、DSH 入口、`validate_loc.py` 的真实范围及退出码、游戏原版目录与测试 MOD 目录；把结果写入项目现有的权威规则入口。可复用 [AGENTS.example.md](AGENTS.example.md) 中的简短执行规则。
3. 设置共享的 `AGENT_STATE_DIR`，在项目里建立 `.agentctl/verify.json`，将样例命令替换为已核实的校验器路径和参数。先用好样例、坏样例分别验证退出码和诊断。
4. 在临时 Git 工作树演练一次 `checkpoint start`、修改、`checkpoint handoff`、`brief --resume`，再试真实小任务。DSH 的实际调用和计费由用户另外决定。

本云端版本没有本地 HOI4 游戏目录或 `validate_loc.py`，因此没有登记真实 `loc` 检查，也没有声称完成游戏内验证。详情见 [P0-cloud.md](P0-cloud.md)。

## 本工具验收

```sh
python -m unittest discover -s tests -v
```

测试在临时 Git 仓库运行，覆盖中文和空格路径、暂存及未暂存同时修改、改名、删除、未跟踪、BOM 和 CRLF 原始字节、重复开工、提交后干净工作区、交接内容漂移、跨工作树冲突，以及验证通过、失败、缺工具、超时与共同检查去重。
