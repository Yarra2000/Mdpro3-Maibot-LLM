# 小蓝 · 龙女仆对局扩展

现已将 ocgbot-v2 主要功能移植并合并到打牌插件，提供命令、LLM 工具和现有卡组池联动。发送 `/ocg帮助` 使用查卡、抽卡、卡运、猜卡、卡价与饼图，`/卡组查卡 <编号>` 查看小蓝的卡组。安装与兼容说明见 [OCG 卡查与联动](plugins/mai-play-ygo-linux/OCGBOT.md)。

资料卡池默认每 12 小时自动检查更新，新卡同步后进入查卡、抽卡、卡运与猜卡；`/卡池状态` 查看结果，管理员 `/更新卡池` 立即检查。实际对局仍需客户端配套的新卡脚本。

QQ群发送录像后，可按局选择参考方，从证据明确的选卡窗口收录观察案例，后续在本群条件匹配时提供出牌参考；用 `/录像学习` 查看记录。格式支持与指令见 [QQ群录像学习](plugins/mai-play-ygo-linux/REPLAY_LEARNING.md)。

为已部署的 MaiBot 增加可维护的龙女仆策略数据、对局适配和回归测试。

可视化教学入口为小蓝 Web 面板的 **训练与测试**：查看可见局面、点选正确卡牌、保存并启用教学、比较教学关闭／开启的表现。使用步骤和第一版边界见 [可视化教练指南](docs/visual-coach-guide.md)。教学提供出牌参考，不修改模型权重，也不把演练命中当作实战胜率。

已从用户指定部署导入 `mai-play-ygo-linux` 1.1.0 源码，位于 `plugins/mai-play-ygo-linux/`，当前开发版为 1.2.23。包含对局、模型桥接、WebUI、训练、执行器扩展及测试；MaiBot 和 MDPro3 主体代码、客户端二进制、生产配置与日志未纳入。导入范围和安装要求见 [源码导入说明](plugins/mai-play-ygo-linux/SOURCE_IMPORT.md)。群内发送 `/打牌帮助` 可查看指令；独立模型接口的配置见[插件说明](plugins/mai-play-ygo-linux/README.md#llm-全权出牌与赛后复盘实验)。

根目录的 Combo JSON 是此前拟定的执行格式草案，目前仍未接入。现已另行实现插件内的 [Combo 知识格式与五条基础路线](plugins/mai-play-ygo-linux/knowledge/README.md)：作为参考资料接入现有 LLM 决策，默认关闭，需要准确卡库绑定；不直接生成游戏动作。

首阶段目标：让协作者能拉取项目、编写策略草案、运行校验、提交对局问题；完成适配后再进行实际联机测试。

## 文件

- `plugins/mai-play-ygo-linux/`：实际插件源码，原始 README 与许可证一并保留。
- `schemas/combo.schema.json`：JSON Schema 2020-12，格式版本 0.1.0。
- `combos/laundry-summon.template.json`：默认关闭的单步通召模板，不是完整展开路线。
- `scripts/validate_combos.py`：结构和引用校验，不模拟游戏规则。
- `docs/design.md`：数据字段、运行约定和后续任务。
- `docs/operations.md`：Windows、GitHub、Linux 的连接与发布分工。
- `CONTRIBUTING.md`：多人协作方式。

## 本地校验

Windows PowerShell：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe scripts/validate_combos.py
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Linux：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/validate_combos.py
.venv/bin/python -m unittest discover -s tests
```

校验通过只代表文件结构和引用一致。卡片效果、卡号、合法性、路线完成率必须在实际引擎及固定测试局面中验证。

## GitHub Desktop

本项目按私有仓库协作。仓库所有者通过 Settings → Collaborators 邀请指定 GitHub 用户；收到邀请后，协作者才能访问和克隆。

已有本地目录时，用 File → Add local repository 选择本目录。其他协作者在 GitHub Desktop 中使用 File → Clone repository，输入本项目仓库 URL。每个任务创建独立分支，提交修改并 Push，再创建 PR。GitHub Actions 自动校验 JSON 和运行校验器测试。

实际插件位于 `plugins/mai-play-ygo-linux/`，按该目录中的 README 与 SOURCE_IMPORT.md 开发和安装。

Linux 环境准备、两种协议对应的依赖、只读版本清单与测试范围见 [运行环境与验证](plugins/mai-play-ygo-linux/RUNTIME_SETUP.md)。

完整插件回归环境：`python -m pip install -r requirements-plugin-tests.txt`，然后运行 `python -m pytest plugins/mai-play-ygo-linux/tests -q --asyncio-mode=auto`。测试使用合成资源，不要求下载客户端二进制；真实客户端通道另用知识说明中的离线探针验证。

## 当前边界

- Combo 知识已接入决策提示；根目录旧执行草案仍未接入，也没有据此评估胜率改善。
- 模板保持禁用，卡号、卡库和规则版本均待核对。
- CI 检查数据、插件语法与 Windows/Linux 插件回归；真实规则结算和对局强度仍需客户端测试。
- 导入插件保留原始许可证；根目录新增内容的许可证待项目所有者确定。
