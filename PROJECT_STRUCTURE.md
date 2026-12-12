# AgentCollab 项目结构与审查

## §1 原始需求

2026-12-12：

> 审查并给出建议

2026-12-13：

> 开始改。改完了详细解释怎么用

> 继续

2026-12-13：

> 推git

## §2 需求边界与验收标准

- 审查当前目录源码、安装入口、验证配置、协作说明与离线测试；本轮不修复工具逻辑。
- 当前目录及上级未找到 Git 根，不能确定分支、提交历史或已有修改归属；以当前文件为准。
- 问题须提供代码位置、触发条件、影响和建议，区分复现结果与未验证事项。
- 按 AGENTS.md 执行现有离线测试，并记录真实退出码与跳过项。
- README.md 为使用入口，P0-cloud.md 保留历史云端调查记录，不将其历史结论当作本机验证。

## §3 项目结构

- agentctl.py：Git 现场摘要、任务开工/交接快照、验证运行与诊断基线比较。
- tests/test_agentctl.py：任务快照、验证执行、失败恢复等离线验收。
- tests/test_review.py：重复交接、依赖顺序、诊断输出验收。
- tests/test_loc_pilot.py 与 tests/fixtures/：临时仓库本地化交接演练。
- .agentctl/verify.json：本工具语法检查与测试配置。
- install-windows.ps1、cloud-run.sh：Windows 安装与云端启动入口。
- README.md、PROMPTS.md、TASK.template.md、AGENTS.example.md、verify.example.json：接入说明与模板。
- P0-cloud.md：历史云端调查、阶段证据与试点计划。
- MEMORY.md：本机项目任务动态记录。

## §4 计划

- [x] 确认目录与现有规则、文档。
- [x] 阅读主程序、脚本、配置、测试与协作说明。
- [x] 运行现有离线验收，在临时目录复现重点问题。
- [x] 记录问题与改进建议。
- [x] 用户授权后实施修复与回归验证。
- [x] 修复退出码重叠、诊断归因、检查器身份问题，补充使用说明和回归测试。
- [x] 核对 GitHub 远端并发布本次修复。

## §5 已实现

本节记录已完成的审查，不表示缺陷已经修复。

- 2026-12-12：`python -m unittest discover -s tests -v`，Python 3.14.0，退出码 0；13 项测试，12 项通过，1 项跳过（symlinks unavailable），耗时 13.603 秒。
- agentctl.py:555：只在显式提供 fail_exit_codes 时检查重叠。临时配置 pass_exit_codes=[1]、省略 fail_exit_codes，子进程退出 1，被接受并报告 PASS。建议先统一展开两组默认值，再无条件检查交集。
- agentctl.py:609：诊断身份只使用 rule/language/key/path；仅捕获 path/line/message 时，同一路径不同错误得到同一 fingerprint。临时输入 a.py:1 的旧错误和 a.py:20 的新错误，结果均为 `|||a.py`。建议定义明确的稳定诊断 ID，缺乏足够身份字段时标记不可归因，避免以文件级计数代替问题身份。
- agentctl.py:734 与 agentctl.py:800：比较身份仅含检查配置哈希与版本输出。临时 checker.py 从输出 error existing 并退出 1 改为 pass，配置和 Python 版本不变；compare_reports 仍输出 comparable=True、resolved 包含旧问题。建议支持登记检查器及规则文件摘要，版本命令须反映实际检查器版本，证据不足时拒绝作修复归因。
- 2026-12-13：agentctl.py 校验展开后的默认退出码集合不相交；诊断只有稳定 `key` 才生成指纹；`identity_files` 在检查前后计算 SHA-256，比较新版报告、配置、版本和身份文件摘要，不满足条件时拒绝归因。对应测试在 tests/test_review.py，现有基线测试和试点测试已补充身份文件。
- 2026-12-13：README.md 与 verify.example.json 说明并示范新配置。执行 `python -m unittest discover -s tests -v`，退出码 0，20 项中 19 项通过、1 项跳过（symlinks unavailable），耗时 19.336 秒。
- 2026-12-13：本地目录已接入 Git，main 跟踪 origin/main；接入后工作树无差异。`python agentctl.py --help` 与 `git push -u origin main` 均退出 0，推送显示 Everything up-to-date。
- 2026-12-13：接入后运行 `python agentctl.py verify standard tools`，退出码 0，tools.syntax 与 tools.tests 均 PASS；报告编号 `20261212T193857Z-934a9f1b7b9f`（UTC 编号）。

## §6 缺口与下一步

- 已修复原审查发现的三项问题；后续接入真实项目时，需要识别完整的检查器与规则文件集合，并用已知好坏样例核对诊断 `key` 是否稳定。
- 后续在支持符号链接的 Windows 环境补测跳过项；实测安装、重装、PATH 与启动解释器一致性。
- Windows 超时目前只终止直接进程（agentctl.py:617），代码已有子进程提示；建议后续验证孙进程清理并考虑 Job Object。本轮未做进程树实测。
- 未运行安装器，未变更用户 PATH；未运行实际 Codex/DSH 双会话或真实游戏项目。
- 2026-12-12 无 Git 根时选择 AGENTS.md 允许的 unittest 命令；2026-12-13 接入 Git 后已运行本仓库的 agentctl verify。

## §7 需求变更记录

- 2026-12-12：无需求变更。按个人规则新增两份项目记录；工具源码与测试文件未修改。
- 2026-12-13：用户授权修复并要求详细使用说明；原审查结论保留为历史，新增实现与验证证据。
- 2026-12-13：用户要求推送 Git；本地是 ZIP 解压目录，无 `.git`，目标远端核实为 qzy033/agent-collab，使用 GitHub 连接器提交并快进更新 main。
- 2026-12-13：用户明确希望本机能运行 `git push`；已在本地创建 Git 元数据并设 main 跟踪 origin/main，接入时程序文件与远端一致。
