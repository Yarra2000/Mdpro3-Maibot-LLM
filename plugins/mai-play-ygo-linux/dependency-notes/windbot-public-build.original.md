# 公共服 0x1362 WindBot 构建记录

> 这份记录对应 `clients/windbot-0x1362/` 里当前实际在跑的二进制。
> ⚠ 这份不是上游原版：它包含 `BrainFile` / `BrainFullControl` 的全动作补丁。
> 用上游原版覆盖会让 LLM 出牌静默失效。

## 1. 源码来源

- 上游：`IceYGO/windbot`
- 分支/协议：**master / 0x1362**
- 获取时间：2026-10-21
- 获取方式：上游 tarball（未记录固定 commit；这是本次构建的一个缺口，下面“复现”按当时的 master 说明）
- 源码工作副本：`/tmp/windbot-full`（临时目录，不随插件仓库保存）

## 2. 工具链

- .NET SDK：`mcr.microsoft.com/dotnet/sdk:8.0`
- 目标框架：`net8.0`
- 发布方式：`linux-x64`、`--self-contained true`
- 运行时：`Microsoft.NETCore.App 8.0.32`
- 关闭全球化依赖：`System.Globalization.Invariant=true`

## 3. 行尾处理

上游 `.cs/.csproj/.config` 是 CRLF，而 `executors/*.patch` 是 LF。
直接 `patch` 会全部报 “different line endings”，所以先把源码转成 LF：

```bash
find . \( -name '*.cs' -o -name '*.csproj' -o -name '*.config' \) \
  -exec sed -i 's/\r$//' {} +
```

## 4. 应用的补丁

从源码树根目录执行：

```bash
patch -p1 < <plugin>/executors/DefaultExecutor.patch
patch -p1 < <plugin>/executors/DefaultExecutor-targeting.patch
patch -p1 < <plugin>/executors/DoEveryThingExecutor.patch
patch -p1 < <plugin>/executors/host-integration.patch
```

说明：

- `host-integration.patch` 里 `WindBot.csproj` 那一个 hunk 会失败；因为本工程用的是 SDK 风格
  `WindBot.csproj`，这个 hunk 是有意跳过的，其他文件补丁正常。
- 复制 Brain 相关源文件：

```bash
cp <plugin>/executors/MaiBotBrain.cs      Game/AI/
cp <plugin>/executors/EnemyTargeting.cs   Game/AI/
cp <plugin>/executors/NegateDecision.cs   Game/AI/
```

- **没有**把 `executors/` 里的 10 副自定义卡组执行器全部编进这个构建；这个构建只包含
  上游卡组脚本 + Brain/全动作补丁。

## 5. 手工修改（未包含在 `executors/*.patch` 里）

这些是当前二进制的关键改动；以后重新构建必须重新做，或从当前源码副本 diff 出来：

### `Game/AI/MaiBotBrain.cs`
- 新增 `BrainFullControl` 开关（开启后 `BrainIdleChoice` 也隐式打开）。
- 新增全动作问答：
  - `AskSimpleChoice`：Option / 位置 / YesNo / EffectYn / 区域 / 属性/种族/数字/卡名
  - `AskBattleChoice`：战斗阶段选发动/攻击/主2/结束
  - `AskCardSelection`：丢卡/取对象/素材/解放
  - `AskOrdering`：排序
  - `AskSumSelection`：按和值选素材
  - `AskCounterAllocation`：指示物分配
- 决策层启动日志增加“全权出牌 / 全动作”状态。

### `Game/GameBehavior.cs`
- `OnSelectBattleCmd`：先问模型，合法才执行；否则回退脚本。
- `InternalOnSelectCard`：普通选卡先问模型（攻击目标走 `GameAI` 专用路径）。
- `OnSelectUnselectCard`：选/取消接入模型。
- `InternalOnSelectPlace`：区域选择接入模型。
- `OnSelectOption` / `OnSelectPosition` / `OnSelectYesNo` / `OnSelectEffectYn`：接入模型。
- `OnCardSorting`：排序接入模型。
- `OnAnnounceAttrib` / `OnAnnounceRace` / `OnAnnounceNumber` / `OnAnnounceCard`：宣言接入模型
  （卡名宣言只给前 200 张合法候选，选中后仍必须是服务端 `avail` 内的卡）。
- `OnSelectSum`：按和值选素材；选完用 `GameAI.IsValidSumSelectionForAI` 校验，不合法回退。
- `OnSelectCounter`：指示物分配；数量/可用量不合法回退。
- `OnUpdateData`：`card == null` 时跳过更新，修掉空引用 Tick 崩溃。

### `Game/GameAI.cs`
- 攻击目标返回“不打”时不再 `return null`（会触发 `SelectBattleCmd` NRE），
  改为结束战斗阶段/进主2。
- `OnSelectCard` 的攻击目标路径增加 `TryOverrideAttackTarget` Hook。
- 新增 `IsValidSumSelectionForAI` 公开校验入口。

### `WindBot.csproj`
- SDK 风格工程（`Microsoft.NET.Sdk`），`net8.0`。
- `EnableDefaultCompileItems=false`，显式 `Compile Include="**/*.cs"`。
- `<InvariantGlobalization>true</InvariantGlobalization>`。
- 依赖：
  - `System.Configuration.ConfigurationManager` 8.0.0
  - `System.Security.Permissions` 8.0.0

## 6. 编译/发布

```bash
docker run --rm -v /tmp/windbot-full:/src -w /src \
  mcr.microsoft.com/dotnet/sdk:8.0 \
  dotnet publish WindBot.csproj -c Release -r linux-x64 \
  --self-contained true -o publish
```

产物是 `publish/`，包含：

```text
WindBot
WindBot.dll
WindBot.runtimeconfig.json
WindBot.deps.json
.NET 8 自包含运行时文件
```

## 7. 部署到插件

```bash
cp -a /tmp/windbot-full/publish/. clients/windbot-0x1362/
chmod +x clients/windbot-0x1362/WindBot
```

`publish/` 不含这些运行数据，必须保留：

```text
clients/windbot-0x1362/Decks/
clients/windbot-0x1362/Dialogs/
clients/windbot-0x1362/cards.cdb
clients/windbot-0x1362/libsqlite3.so
clients/windbot-0x1362/LICENSE
```

`libsqlite3.so` 必须和 `WindBot` 可执行文件同目录；容器里没有系统 sqlite3 时，
缺少它会在启动时 `DllNotFoundException: sqlite3`。

## 8. 当前产物

```text
WindBot                 71 KB   sha256 5d165a18883fbe021e8fa947a8db4ec1e38e5193e16d3307bb1c33ff2c8b493a
WindBot.dll            2.5 MB   sha256 703476260a7f10c7844b6097facc082b7a0845d606dbb717d211c5bdce7e1543
WindBot.runtimeconfig 463 B     net8.0 / Microsoft.NETCore.App 8.0.32
目录总计                约 88 MB
```

## 9. 已知缺口 / 注意

- **完整源码树没有随插件入库**：`executors/` 里有 patch 和 Brain C#，但
  `GameBehavior.cs` / `GameAI.cs` 的上述手工修改没有单独存成 patch。
  如果要长期维护，建议把 `/tmp/windbot-full` 存档，或从它导出 `public-full-control.patch`。
- 卡库独立：`clients/windbot-0x1362/cards.cdb` 不会因 MDPro3 更新而自动更新。
- 本地 0x1361 的 `clients/windbot` 是另一份构建，不包含这些全动作 Hook。
- 更新 `cards.cdb` 不需要重新编译；直接替换后重启/重载即可。
