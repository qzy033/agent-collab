# AgentCollab

在 Git 工作树里把任务交给另一个 Codex 或 DSH 会话。一次可以做完的小改，直接发原始需求、可写范围和验收条件。预计要换手或跨会话时再建任务卡。[日常派工与接手提示词](PROMPTS.md)

## 在云端试用

```sh
cd /workspace/agent-collab
./cloud-run.sh brief
./cloud-run.sh verify standard tools
```

`tools` 运行这个工具仓库的自检。验收代码会建立临时 Git 仓库，项目现场和游戏安装目录都不参与。运行结束后，终端显示每项结果、运行编号和完整报告的位置。

## 将工具带到 Windows

在 GitHub 仓库页面选择 **Code → Download ZIP**，解压后进入 `agent-collab-main` 文件夹，在该文件夹中打开 PowerShell。也可以用 `git clone` 获取仓库。脚本检查 Python 3.11+、Git 和离线自检，然后复制到当前用户的 `%LOCALAPPDATA%\Programs\AgentCollab`，建立 `agentctl` 命令入口并加入用户 PATH。新开的终端会读取更新后的 PATH。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1
& "$env:LOCALAPPDATA\Programs\AgentCollab\agentctl.cmd" --help
```

安装完成后，在自己的 Git 项目目录使用 `agentctl brief`。若当前终端尚未读取新的 PATH，可运行 `& "$env:LOCALAPPDATA\Programs\AgentCollab\agentctl.cmd" brief`。首次接入项目时按下文配置规则和验证器。

### 直接从解压目录运行

需要 Python 3.11 或更高版本、Git 和一个目标项目的 Git 工作树。在解压后的目录打开 PowerShell，自检可直接运行。

```powershell
$pythonExe = (Get-Command python).Source
& $pythonExe --version
git --version
& $pythonExe -m unittest discover -s tests -v
$agentCtl = (Resolve-Path .\agentctl.py).Path
```

接下来切换到项目目录。下面两个路径是示例，换成本机路径即可。给 Codex 和 DSH 使用同一项目专属的状态目录。进程级环境变量只对当前 PowerShell 及其子进程生效，另开的客户端也要能找到同一目录。

```powershell
Set-Location 'D:\Projects\MyMod'
$env:AGENT_STATE_DIR = 'D:\AgentCollabState\MyMod'
git rev-parse --show-toplevel
& $pythonExe $agentCtl brief
```

如采用默认位置，Windows 使用 `%LOCALAPPDATA%\AgentCollab\<repo-key>`，Linux 使用 `$XDG_STATE_HOME/AgentCollab/<repo-key>` 或用户状态目录。同一克隆的不同工作树共享仓库键。

在项目现有规则入口补上测试命令、可写的测试 MOD 目录及只读的原版目录。用两个独立会话打开同一张卡，确认双方能指出可写范围、验收和下一步。项目本地化工具的扫描范围、退出码和用法需实测后登记。[项目入口示例](AGENTS.example.md) · [接入清单](P0-cloud.md)

## 交出进行中的任务

以下以一项需要换手的本地化修复为例，文件名换成项目根目录下的实际相对路径。

```powershell
& $pythonExe $agentCtl checkpoint start LOC-07 --watch 'localisation/A.yml' --watch 'localisation/B.yml'
```

1. 在输出的 `TASK.md` 中填需求原话、保留项和验收。开工时已修改的行也属于需要保护的现场。对需要逐字节核验的非敏感小文本使用 `--watch`，上限 1 MiB。
2. 交出者等写入进程结束，更新卡上的进展、证据、下一步和“待接手 / 无”，运行 `checkpoint handoff LOC-07`，转发输出的指令并确认停写。
3. 接手者读卡，在相同工作树运行 `brief --task LOC-07 --resume`。核对开工至今的提交和交接后的分支、HEAD、两列 Git 状态及关注文件的变化。对未关注文件，路径和状态相同也可能有内容变化。需要时分别看 `git diff -- <路径>`、`git diff --cached -- <路径>`，直接打开未跟踪文件。
4. 确认现场后改为“进行中 / 自己”。退出码 3 时按提示补证。若没有来得及交接，先确认旧执行者停写，利用开工副本、任务卡和当前 Git 现场重建，未能核对的事项留在卡上。

状态目录的 `tasks/<ID>/` 保存卡、`start.json`、`handoff.json` 和开工字节副本。重复开工保留旧记录。跨仓库或工作树迁移时使用新任务 ID。

### 从云端续做到另一台电脑

只搬工具时解压即可。要续做一个**已开始的项目任务**，仅传工具包或任务卡会丢失未提交工作。

1. 源端停写并交接。在可读的归档目录保存任务卡、开工副本、快照、卡内引用的运行目录。通过项目已有传输方式把当前 HEAD 带到本机。
2. 在干净的目标工作树检出相同 HEAD。若有暂存或未暂存改动，在源端用 `git diff --cached --binary --output=索引.patch` 和 `git diff --binary --output=工作区.patch` 分别导出到**工作树外的绝对路径**。目标端对非空的索引补丁执行 `git apply --index <索引.patch>`，再以 `git apply <工作区.patch>` 应用第二份。直接复制 `git ls-files --others --exclude-standard` 所列的任务文件并保留相对路径。冲突状态、子模块、被忽略的必要资源等按项目方式单独迁移。
3. 对照源端分支、HEAD、两列 Git 状态和关注文件字节。Windows 检出设置可能改变换行，须核验原样复制的 BOM 和行尾。任何差异记入卡并归因后再认领。
4. 在目标项目运行 `checkpoint start LOC-07-LOCAL` 并带上需要的 `--watch`。在新卡中引用旧卡和原始副本，保留最初的验收依据。旧快照中的绝对路径属于源工作树。按目标环境重跑受影响的校验。

## 接入验证

在目标项目根目录的 `.agentctl/verify.json` 登记可信校验器，逐项核实固定参数、工作目录、超时、原始退出码和实际覆盖范围。用已知好、坏样例分别试跑。项目已有配置应合并所需条目。[配置格式示例](verify.example.json)

```powershell
& $pythonExe $agentCtl verify standard loc --task LOC-07
# 修复前后采用相同工具、配置与扫描范围。运行编号替换成修复前的实际值。
$baseline = '替换为修复前的运行编号'
& $pythonExe $agentCtl verify standard loc --task LOC-07 --baseline $baseline
```

配置中的 `{python}` 作为首个参数时使用当前解释器。`pass_exit_codes` 默认是 [0]，`fail_exit_codes` 默认是 [1]。遇到未登记的退出码时保留原码和日志，标为待复核。

要使用 `--baseline` 统计“新增、原有、已修复”，每个自动检查还需登记 `identity_files`：列出工作树内的检查脚本和会影响诊断的规则文件，路径相对项目根目录。运行前后都会计算这些文件的 SHA-256；检查器或规则变化时，只显示本轮结果，不把旧问题归为已修复。不要把被扫描的业务文件放进这个列表，否则正常修复也会使两次运行不可比。外部工具还应通过 `version_argv` 返回实际工具版本，不能只用 Python 版本代替；其规则若来自项目外，应先确认两次运行使用了同一规则版本。

`diagnostic_regex` 应捕获稳定的命名组 `key`，例如本地化键或检查器提供的问题 ID；可同时捕获 `rule`、`language`、`path`。`line` 只用于展示行号，移动代码行不会改变问题身份。仅捕获 `path` 或自由文本消息时，仍保存诊断和日志，但不进行新增/已修复归因。调整配置、检查脚本或规则后，请重新运行一次不带 `--baseline` 的检查，并将其运行编号作为新基线；旧版报告也需重新建立基线。[完整配置示例](verify.example.json)

可一次指定多个配置，检查按 quick、standard、full 累加并在本次运行中按 ID 去重。每次运行各有 `runs/<run-id>/summary.json` 及诊断日志。充分核实工具版本、扫描范围和诊断身份后，才使用基线判断新增、原有、已修复的问题。上次通过后若代码、依赖或环境变动，重跑受影响项。人工项在卡中补记场景、实际结果与证据路径。

| 退出码 | 本轮结果 |
|---|---|
| 0 | 命令成功。验证所选必需项均已执行并通过。 |
| 1 | 至少一项实际检查失败，同时查看未运行项。 |
| 2 | 修正参数、配置或任务标识冲突后重试。 |
| 3 | 证据不足，按具体提示处理缺工具、超时、人工项或交接差异。 |

真实 HOI4 试点应查目标语言完整加载范围，按键精确确认唯一定义位置。用开工原始字节证明只删了指定行，并核验用户已有改动。实际客户端、游戏内加载和用量数据需在本地实测。[阶段验收和两个周末的采样表](P0-cloud.md)
## 变更范围检查

在仓库内运行只读的范围检查，例如：
`python agentctl.py scope --allow src --allow tests`

`--allow` 可重复；每项是相对仓库根目录的文件或目录前缀，不是 glob。报告列出 Git 工作区和暂存区状态以及范围外路径，重命名的源路径和目标路径都会检查。
退出码 0 表示无范围外路径，1 表示发现范围外路径，2 表示参数错误，3 表示运行失败。JSON 写到标准输出，提示写到标准错误。

结果包含任务开始前已有的改动；它不检查文件内容、忽略的文件或已提交的变更，也不阻止修改。请结合 `git diff`、`git diff --cached` 和人工审查判断，不要据此删除或回滚别人的工作。

## 协作 Skill

仓库内的 `.agents/skills/agent-collab/SKILL.md` 提供任务卡、检查点、范围复核、验证和交接的代理操作指南。它是项目内文件，不会自动安装到全局，也不会自动触发钩子；请按客户端支持情况启用，并结合项目规则使用。