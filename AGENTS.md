# AgentCollab 工具仓库规则

在此工作树内修改工具时，保留已有改动。先读 `README.md`，按影响范围运行 `python agentctl.py verify standard tools` 或 `python -m unittest discover -s tests -v`。报告改动位置、验证结果和未验证项。

项目地图：`agentctl.py` 是入口；`tests/` 是离线临时 Git 仓库验收；`.agentctl/verify.json` 是本仓库自检配置；`PROMPTS.md` 是日常协作提示词；`P0-cloud.md` 记录云端与本地边界。

此仓库不包含 HOI4 游戏原版、测试 MOD 或本地化校验器。接入真正的游戏项目时，先核实该项目的规则、校验命令、游戏和测试目录，再使用 `AGENTS.example.md` 补充它的权威规则入口。
