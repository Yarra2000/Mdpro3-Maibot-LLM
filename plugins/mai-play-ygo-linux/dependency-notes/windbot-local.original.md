# clients/windbot —— 本地开房模式的 Linux 出牌大脑（0x1361）

> 连**公共服**（`mygo.superpre.pro:888` 等）请用 `../windbot-0x1362/`：公共服协议是
> 0x1362，这份 0x1361 的客户端会被服务器以版本不兼容拒绝。

这是上游 [IceYGO/windbot](https://github.com/IceYGO/windbot) `v0x1361` 的 Linux
自包含构建。选 `v0x1361` 而不是最新版，是因为 MDPro3 的 `libygoserver.so` 的
`PRO_VERSION` 是 `0x1361`，两者报文布局必须一致。

## 目录

| 文件/目录 | 说明 |
| --- | --- |
| `WindBot` | `dotnet publish -r linux-x64 --self-contained` 产物（.NET 8） |
| `WindBot.runtimeconfig.json` | 已设 `System.Globalization.Invariant=true`，容器没 libicu 也能跑 |
| `cards.cdb` | 与 `../ygopro/cards.cdb` 同一份 |
| `libsqlite3.so` | .NET 的 `DllImport("sqlite3")` 只会在可执行文件目录/系统路径找；容器里没有系统 `libsqlite3.so`，必须放这里 |
| `Decks/` | 53 副上游卡表与出牌脚本（`AI_*.ydk`） |
| `Dialogs/` | 台词包（默认 `default.json`） |
| `LICENSE` | 上游 MIT 许可 |

## 运行

插件会以 `windbot_dir` 为工作目录启动它：

```bash
cd clients/windbot
./WindBot Name=麦麦 Deck=Test Host=127.0.0.1 Port=<闸门端口> \
  HostInfo=<bot 口令> DbPath=<插件目录>/clients/ygopro/cards.cdb Version=0x1361 Chat=false
```

参数都是 `键=值`。`Deck` 必须是已注册的名字；写错不会报错，WindBot 会静默换成
随机脚本。可用名字见 `Game/AI/Decks/*.cs` 的 `[Deck("名字", "AI_卡表", "档位")]`，
插件侧还有一份 `duel/windbot_decks.py` 的映射表。

## 重新编译（换机器/换源码时）

完整步骤见 [`BUILD.md`](BUILD.md)。最短路径：

```bash
# 1) 取 v0x1361 源码
curl -L https://codeload.github.com/IceYGO/windbot/tar.gz/refs/tags/v0x1361 -o windbot.tar.gz
mkdir windbot-src && tar -xzf windbot.tar.gz -C windbot-src --strip-components=1

# 2) 用 .NET 8 构建（需要把 System.Web 服务端模式裁掉，见 BUILD.md）
docker run --rm -v "$PWD/windbot-src:/src" -w /src mcr.microsoft.com/dotnet/sdk:8.0 \
  bash -lc 'dotnet publish WindBot.csproj -c Release -r linux-x64 --self-contained true -o /src/publish'
```

## 许可

上游 **MIT**，`LICENSE` 随包。本包只做了 .NET 8 交叉编译、把 `Mono.Data.Sqlite`
换成源码、去掉 `System.Web` 的 HTTP 服务端模式；出牌逻辑未改。
