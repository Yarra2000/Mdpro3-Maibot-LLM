# 公共服 0x1362 WindBot（已编入 MaiBotBrain）

> ⚠ 这份不是上游原版：`WindBot` / `WindBot.dll` 已打 `executors/host-integration.patch`、
> `DefaultExecutor-targeting.patch` 并编入 `MaiBotBrain.cs` / `NegateDecision.cs` /
> `EnemyTargeting.cs`，支持 `BrainFile=`、`BrainIdleChoice=`、`BrainTargetChoice=`、
> `BrainNegateGate=`、`BrainFullControl=`、`BrainMaxIdlePerTurn=`。全权模式还会接管战斗宣言、
> 选卡、选/取消、表示形式、区域、Option、Yes/No、EffectYn、排序、属性/种族/数字/卡名宣言、
> 按和值选素材、指示物分配。
> 用上游原版覆盖会让 LLM 出牌静默失效
> （它只会按脚本打，日志里没有“决策层”那一行）。
>
> 另修了两处会导致 Tick 卡死/崩溃的兼容问题：攻击目标返回“不打”时不再返回 null
> `BattlePhaseAction`；`OnUpdateData` 遇到空 card 跳过更新。

# clients/windbot-0x1362 —— 公共服务器（远程房间）用的出牌大脑

这是上游 [IceYGO/windbot](https://github.com/IceYGO/windbot) **v0x1362 / master**
的 Linux 自包含构建，用于连公共 YGOPro 服务器（例如 `mygo.superpre.pro:888`）。

## 为什么需要两份 WindBot

| 模式 | 对局内核 | 协议 | 用哪份 WindBot |
| --- | --- | --- | --- |
| 本地开房 | MDPro3 的 `libygoserver.so` | **0x1361** | `clients/windbot/WindBot` |
| 公共服务器 | `mygo.superpre.pro` 等远程服 | **0x1362** | `clients/windbot-0x1362/WindBot` |

协议版本不能混用：0x1362 的客户端连 0x1361 的 `libygoserver.so` 会在
`STOC_CONFIRM_CARDS` 读越界；0x1361 的客户端连公共服会直接被回
`STOC_ERROR_MSG`（版本不兼容）。

## 公共服务器的两个额外约束

1. **卡组会被服务器按它的禁限卡表检查**。本地模式 `no_check_deck` 能绕过，公共服不能。
   插件会在开局前用 `duel/remote.py` 按本机 `lflist.conf` 洗一遍卡组（剔禁卡、按限量截断、
   补满 40 张主卡组）；洗过的 `.ydk` 写在插件数据目录的 `remote_decks/`，不改原卡表。
2. **房间由「第一个连进去的人」当房主**。插件让 WindBot 先连、拿房主；群友用同一个
   房间密码加入并准备后，WindBot 会自动发 `HS_START` 开始决斗。

## 目录

| 文件/目录 | 说明 |
| --- | --- |
| `WindBot` | .NET 8 自包含可执行文件 |
| `WindBot.runtimeconfig.json` | 已设 `System.Globalization.Invariant=true` |
| `Decks/` | 73 副上游卡表（供 `Deck=` 选择出牌思路） |
| `Dialogs/` | 台词包 |
| `cards.cdb` | 与 `../ygopro/cards.cdb` 同一份 |
| `libsqlite3.so` | .NET 的 `DllImport("sqlite3")` 要在可执行文件旁边找 |
| `LICENSE` | 上游 MIT |

## 重新编译

与 `clients/windbot/BUILD.md` 相同，只是源码取 **master / v0x1362**（默认协议就是 0x1362），
编译后放到这个目录。注意 `Program.cs` 里 `System.Web` 服务端模式要裁掉、加
`System.Configuration.ConfigurationManager` / `System.Security.Permissions` 两个包，
并保留 `System.Globalization.Invariant=true`。
