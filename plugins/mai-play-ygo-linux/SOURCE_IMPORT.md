# 源码导入说明

本目录于 2026-10-22 从用户指定的部署目录导入，保留原始源码、作者信息及许可证。插件 `_manifest.json` 声明版本为 1.1.0。

本次包含插件入口、WebUI、查卡、`duel/` 对局模块、`train/` 训练模块、`tools/` 工具、`executors/` 执行器扩展、`tests/` 测试、配置模板和原有文档。101 个原始文件与下载快照的 SHA-256 一致，未修改对局逻辑。

另外保留 `clients/ygopro/server_launcher.py` 这一层启动封装和对应 README。`clients/` 中的 WindBot、MDPro3/YGOPro 客户端本体、二进制、卡库、卡片脚本及旧版本没有纳入本仓库；原始 README 的“随包”说明反映的是服务器部署包，克隆本仓库后需要另行准备这些运行依赖。

生产 `config.toml`、`config_back/`、日志及缓存未导入。开发时从 `config.toml.example` 创建本地配置，不提交真实凭据。模板中的凭据字段为空。

## 开发和安装

1. 克隆本仓库，将本目录放到已安装的 MaiBot 的 `plugins/mai-play-ygo-linux/`。
2. 按 [Linux 运行环境与验证](RUNTIME_SETUP.md) 准备外部依赖。`tools/setup_clients.py` 是 Windows `.exe` 布局的旧工具，不适用于 Linux 安装；本次导入没有执行下载、更新或启动脚本。
3. 按自己的环境填写本地配置。完整游戏运行与部分测试需要宿主 SDK、引擎、WindBot 和卡片数据。

不需要客户端数据的协议测试可在本目录运行：

```text
python tests/test_protocol.py
```

根目录 `combos/` 和 `schemas/` 是之前拟定的格式草案，当前没有接入本插件。它们的自动校验结果不代表插件对局测试结果。

`tests/test_remote.py` 中两个案例依赖未随源码导入的 `clients/ygopro/Data/lflist.conf` 和 `clients/windbot/Decks/AI_BlueEyes.ydk`。仅安装 pytest 后直接运行该文件会有两个数据缺失失败；需要先准备相应依赖，不能将它当作无外部数据的测试。

## 许可证

插件原始许可证保留在 `LICENSE`。执行器扩展的来源见 `executors/README.md` 与 `executors/sources.json`，WindBot 上游 MIT 许可证另保留为 `executors/LICENSE.WindBot`。未将 MaiBot 或 MDPro3 的主体代码导入本项目。
