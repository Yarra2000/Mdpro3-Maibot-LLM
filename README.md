# 小蓝 · 龙女仆对局扩展

为已部署的 MaiBot 增加可维护的龙女仆策略数据、对局适配和回归测试。

当前是独立扩展仓库的起点，包含 Combo JSON 草案、校验器和协作说明。已通过 SSH 只读确认线上有昵称为“小蓝”的 MaiBot Docker 容器，其 `pyproject.toml` 声明版本为 1.2.5；打牌接入点仍待定位。这里的 JSON 是本项目拟定的格式，不是 MaiBot 内置配置格式，尚未接入线上执行器。

首阶段目标：让协作者能拉取项目、编写策略草案、运行校验、提交对局问题；完成适配后再进行实际联机测试。

## 文件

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

后续读取已部署的打牌插件，确认扩展应作为其分支、子目录还是独立插件；当前文件可以迁入现有仓库并保留原有历史。

## 当前边界

- 没有实现对局执行器，因此不能据此声称已改善胜率。
- 模板保持禁用，卡号、卡库和规则版本均待核对。
- CI 检查数据结构和引用，不验证卡片效果或路线是否能在游戏内成立。
- 许可证待项目所有者确定；暂未复制第三方实现。
