# 运行依赖基线（2026-10-22）

通过已有 SSH 主机密钥校验连接服务器，在实际 MaiBot Docker 容器内执行只读采集。检查脚本经 stdin 运行，没有安装到容器、修改配置或重启服务。采集使用容器 `/MaiMBot/.venv/bin/python`，配置来自安装目录 `config.toml`；未导出配置全文或任何密钥。

| 项目 | 采集结果 |
| --- | --- |
| 平台 | Linux x86_64 |
| Python | 3.13.14 |
| MaiBot 项目声明 | 1.1.4，Python >=3.12 |
| 已安装 maibot-plugin-sdk | 2.7.1 |
| Pillow / Playwright | 12.2.0 / 1.58.0 |
| 插件声明 | 1.1.0 |
| 磁盘配置模式 | 公共服 0x1362 |
| 所选 WindBot | clients/windbot-0x1362/WindBot |
| 两份运行包声明 | net8.0，包含 Microsoft.NETCore.App 8.0.32 |
| 训练台 / WebUI | 关闭 / 开启 |
| 三份 cards.cdb | SHA-256 相同 |

完整文件大小、SHA-256 与缺失项见 [机器可读基线](runtime-baseline-2026-10-22.json)。哈希是部署文件的身份记录，不等于构建可复现或对局验证通过。

**两份 `WindBot` 启动文件哈希相同，实际 `WindBot.dll` 哈希不同**。辨别版本必须包含 DLL、运行时配置、补丁与资源，不能只比较启动器：

```text
本地 DLL   69c710e5c01a676baa10a9e2ec853a465fc9c585cbfe8bc192fc087905c7c5b4
公共服 DLL 703476260a7f10c7844b6097facc082b7a0845d606dbb717d211c5bdce7e1543
cards.cdb  a873286f37264908d57b4b5495d7113daa4d01ad88a6cee0970c98ac6b404a12
```

下列原始文件从部署目录逐字复制，保留构建历史，未重新执行其下载、构建或覆盖步骤：

- [本地 WindBot 说明](windbot-local.original.md)：来源为 `clients/windbot/README.md`。
- [本地 Linux 构建说明](windbot-local-build.original.md)：来源为 `clients/windbot/BUILD.md`。
- [公共服 WindBot 说明](windbot-public.original.md)：来源为 `clients/windbot-0x1362/README.md`。

原始文档中的相对链接对应原部署目录。公共服说明记录了 Brain 补丁及额外兼容修复，但没有完整固定源码提交和构建清单；本地构建说明还从浮动 master 获取 SQLite 源码、使用浮动 SDK 镜像。因此这些文档目前不能保证重建出相同 DLL。下一步需找回源码树、全部修改及固定版本，再在独立环境重建并验证。

本次没有启动测试对局、验证 Brain 通道或执行完整插件测试。pytest 在采集解释器中未安装，历史“293 passed”没有在本次复核。该快照不能证明服务进程正在使用相同磁盘配置。
