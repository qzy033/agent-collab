# AgentCollab 项目动态记忆

## 常驻注意事项

- 当前目录在 2026-12-12 检查时没有 Git 根；后续任务需重新核实，不能据此推断改动归属。
- 先读 README.md；P0-cloud.md 为历史云端记录，必须区分历史证据与本机实测。
- 工具修改后按 AGENTS.md 运行现有验收，保留用户已有修改。

## 2026-12-12 22:56 — 当前源码审查与改进建议

- 改动：新增 PROJECT_STRUCTURE.md 与 MEMORY.md；未修改 agentctl.py、安装脚本、配置或测试。
- 原因：用户要求“审查并给出建议”；首次勘察未找到承担完整项目结构与动态记忆职责的等价文件，按个人规则补齐记录。
- 验证：git rev-parse --show-toplevel 与 git status --short 均提示非 Git 仓库；Python 为 C:\Python314\python.exe，版本 3.14.0。运行 python -m unittest discover -s tests -v，退出码 0，13 项中通过 12、跳过 1，耗时 13.603 秒。
- 验证：临时目录直接调用 validate_check/run_check，确认 pass_exit_codes=[1] 与默认失败码 [1] 重叠仍判 PASS；调用 diagnostic 确认同文件不同错误指纹相同；临时检查脚本改为 pass 后调用 compare_reports，确认仍判可比且旧问题标记 resolved。复现脚本退出码 0，临时目录已自动清理。
- 踩坑：无 Git 元数据，无法做差异审查；符号链接测试因环境不支持创建链接而跳过。测试通过不覆盖这三类问题。
- 下次注意：审查结论及建议见 PROJECT_STRUCTURE.md §5–6。优先修正诊断/检查器身份与退出码校验；安装器、进程树清理、实际双客户端交接、真实游戏项目均未验证。未更改 PATH，未运行安装器。

## 2026-12-13 03:26 — 修复验证归因与退出码校验

- 改动：agentctl.py 修复默认退出码交集漏检、仅路径诊断错误归因和检查器变化后误报已修复；tests/test_review.py 新增行为回归，tests/test_agentctl.py、tests/test_loc_pilot.py 更新基线配置；README.md、verify.example.json 补充使用说明，PROJECT_STRUCTURE.md 同步状态。
- 原因：用户授权修复上轮三个已复现问题，并要求详细说明使用方法。
- 验证：运行 `python -m unittest discover -s tests -v`，退出码 0，20 项中 19 项通过、1 项跳过（symlinks unavailable），耗时 19.336 秒。覆盖退出码默认值重叠、仅路径诊断不可归因、稳定 key 对比、脚本/规则变更、运行中变更及旧报告拒绝归因。
- 踩坑：旧报告没有 `identity_version`，需重新建立基线；使用 `--baseline` 的自动检查须登记实际检查器和规则的 `identity_files`，并由校验输出提供稳定 `key`。目录仍无 Git 根，无法做 Git 差异检查；未运行需 Git 工作树的本仓库 verify。
- 下次注意：真实项目的检查器版本、外部规则和诊断身份要单独实测；Windows 安装、符号链接、超时进程树与双客户端交接仍未验证。未运行安装器或更改 PATH。

## 2026-12-13 03:26 — 发布修复到 GitHub

- 改动：准备将本次修复、测试、使用文档与项目记录提交至 qzy033/agent-collab 的 main；更新 PROJECT_STRUCTURE.md 与 MEMORY.md 记录发布需求。
- 原因：用户要求“推git”，本地目录没有 .git 元数据，需与已核实的远端版本对照后发布。
- 验证：GitHub 连接器列出 qzy033/agent-collab，拥有 push 权限；远端 main 在准备时指向 87fec07360ce30c6adc6851fa41efcbf88fb3344。发布结果以本次最终回复的远端 SHA 为准。
- 踩坑：`git ls-remote` 访问 github.com 时 TLS 连接异常；改用已连接的 GitHub 工具提交。未把其他同名公开仓库当成目标。
- 下次注意：本地目录仍无 Git 元数据；后续若要正常运行 git status/push，应从远端重新 clone 或为本地目录建立受控 Git 工作树。

## 2026-12-13 03:38 — 本地目录接入 Git 并验证推送

- 改动：在 E:\project\agent-collab-main 建立 .git，设置 origin 为 qzy033/agent-collab，main 跟踪 origin/main；更新 PROJECT_STRUCTURE.md 与本条记录。程序源码未因接入 Git 而变化。
- 原因：用户明确希望在本地运行 git push，并询问本地运行是否受影响。
- 验证：`git fetch origin main` 取得 25bfd0ac9a3ca560138d4473e573be281cfbb221；`git reset --mixed origin/main` 后 `git status --short` 无输出；`python agentctl.py --help` 退出码 0；`git push -u origin main` 退出码 0，输出 Everything up-to-date；`git diff --check` 无输出。
- 踩坑：初次 HTTPS 查询曾遇 TLS 连接中断，重试时指定 `http.sslBackend=openssl` 成功。原有记录关于“本地没有 Git 根”的描述是当时事实，现已过时。
- 下次注意：后续在此目录可以使用 Git 状态、提交和推送；运行 brief/checkpoint/verify 时需处在实际目标项目的 Git 工作树，并核对该项目规则。符号链接测试仍未在支持该功能的环境补测。
- 补充验证：接入 Git 后运行 `python agentctl.py verify standard tools`，退出码 0，tools.syntax 与 tools.tests 均 PASS；报告编号 `20261212T193857Z-934a9f1b7b9f`（UTC 编号）。
