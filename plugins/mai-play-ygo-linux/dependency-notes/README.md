# 运行依赖基线（2026-10-22）

20:35 实战发现公共服 WindBot 的 `select_option` 分支把效果描述编号发给服务器，导致 `MSG_RETRY` 并退出。当前完整补丁已修正为发送从零开始的菜单下标；此前历史补丁可从 `backup/pre-select-option-fix-2026-10-22` 分支恢复。源码清单及局面增量的基线绑定已同步更新。构建、旧 DLL 失败复现和新 DLL 八次离线问答结果见 [选项响应热修复](select-option-fix-2026-10-22.json)。该测试检查实际响应报文，无公共服连接或真实模型调用，不代表棋力改善或消除供应商限流。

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

下列原始文件从部署目录逐字复制，保留构建历史。它们的旧下载或覆盖步骤不属于下节经过验证的重建流程：

- [本地 WindBot 说明](windbot-local.original.md)：来源为 `clients/windbot/README.md`。
- [本地 Linux 构建说明](windbot-local-build.original.md)：来源为 `clients/windbot/BUILD.md`。
- [公共服 WindBot 说明](windbot-public.original.md)：来源为 `clients/windbot-0x1362/README.md`。

后续用户另提供了 [公共服构建记录](windbot-public-build.original.md)，原文件为 `BUILD.md`。其产物哈希与本次线上快照一致，补充了补丁顺序、行尾处理、编译参数以及手工修改清单。原文件按提供内容保存，后续独立重建见下节；未执行生产覆盖步骤。

该记录指出完整工作副本在 `/tmp/windbot-full`，上游准确 commit 未记录；若干全动作 Hook 是手工修改。仓库旧的 `executors/MaiBotBrain.cs` 也缺少文档列出的 `BrainFullControl`、`AskBattleChoice`、`AskCardSelection` 等入口。下节记录了工作副本恢复结果；旧文件继续保留供原执行器流程参考，公共服请使用新的完整补丁。

原始文档中的相对链接对应原部署目录。本地构建说明仍从浮动 master 获取 SQLite 源码、使用浮动 SDK 镜像；下列公共服重建步骤已固定这两项。最初获取 tarball 的准确提交仍未知，新指定的是经文件比对验证的重建基线，不冒充原始获取记录。

本次没有启动测试对局、验证 Brain 通道或执行完整插件测试。pytest 在采集解释器中未安装，历史“293 passed”没有在本次复核。该快照不能证明服务进程正在使用相同磁盘配置。

## 公共服源码恢复与重建

从服务器宿主机 `/tmp/windbot-full` 恢复了 181 个源码及构建文件，另补齐 `SR.resx` 引用的两个 XML 资源，共 183 个输入。完整源码快照已保存到维护者 Windows 的本地恢复目录；仓库只保存插件修改形成的完整补丁和文件清单，不上传运行二进制。

对照上游 `IceYGO/windbot` 的固定提交 `dec0535f8669dca01457a898890a968139711b19`，8 个文件有内容修改，另新增 3 个 Brain 源文件；原先 181 个文件中的其余 170 个文件在统一 CRLF/LF 后一致。两个 XML 资源也已与实际工作副本比对。

- [`public-linux-full-control.patch`](../executors/public-linux-full-control.patch)：一次性完整补丁，包含旧补丁、全动作手工修改、兼容修复和 Linux SDK 工程转换。
- [`public-linux-source-manifest.json`](../executors/public-linux-source-manifest.json)：183 个输入的原始与 LF 规范化 SHA-256、完整补丁哈希、固定上游提交、SDK 镜像 digest、SDK 8.0.426 和五个 NuGet 包的版本及哈希。
- [`public-rebuild-2026-10-22.json`](public-rebuild-2026-10-22.json)：独立临时目录重建与 DLL 静态比较结果。

在新的 Linux 工作目录中重建，先设置插件的绝对路径（不是正在运行的客户端目录）：

```bash
PLUGIN=/absolute/path/to/mai-play-ygo-linux
git clone --filter=blob:none --no-checkout https://github.com/IceYGO/windbot.git upstream
mkdir rebuilt
git -C upstream archive dec0535f8669dca01457a898890a968139711b19 | tar -x -C rebuilt

# 原构建使用 LF；在应用完整补丁前规范化这些文本文件。
python3 - <<'PY'
from pathlib import Path
for path in Path('rebuilt').rglob('*'):
    if path.is_file() and path.suffix.lower() in {'.cs', '.csproj', '.config'}:
        path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))
PY

git -C rebuilt apply --check "$PLUGIN/executors/public-linux-full-control.patch"
git -C rebuilt apply "$PLUGIN/executors/public-linux-full-control.patch"
python3 "$PLUGIN/tools/check_public_windbot_source.py" rebuilt

docker run --rm -v "$PWD/rebuilt:/src" -w /src \
  mcr.microsoft.com/dotnet/sdk@sha256:738f72aff955d5c5690e06b6fc8ecd1b90ead564099a257ac528ff720b8da85f \
  dotnet publish WindBot.csproj -c Release -r linux-x64 --self-contained true -o publish
```

源码检查应报告 `expected_files: 183`，其余三项列表为空。它还会拒绝清单之外的额外编译输入，忽略工程明确排除的 `BotWrapper/` 和构建输出目录。不要叠加旧四个补丁，不要用旧 `executors/MaiBotBrain.cs` 覆盖完整补丁产生的文件。

本次 SDK 发布成功，五个 NuGet 包的版本与哈希均与原工作副本的 `project.assets.json` 一致。新 DLL 与线上 DLL 均为 2,547,200 字节，但原始 SHA-256 不同：

```text
线上   703476260a7f10c7844b6097facc082b7a0845d606dbb717d211c5bdce7e1543
重建   6689080fd4706ea4553da88fe95e98c35ce3a2efb42cf4da0cb6d2f696771acf
```

通过解析 PE/CLR 元数据位置逐字节比较，72 个差异字节全部位于 COFF 时间戳、模块 GUID、CodeView 调试标识、调试目录时间戳及 PDB 校验和。仅屏蔽这些字段后，DLL 其余所有字节一致，比较过程没有加载或执行程序集。此结果证明本次重建的代码区域一致，不宣称原始二进制哈希完全复现，也不替代受控对局测试。

`/tmp/windbot-full/publish/WindBot.dll` 与线上 DLL 哈希一致。重建发生在单独的临时目录，没有替换生产客户端、改动插件配置或重启服务。构建有旧 SQLite API 的弃用警告，无编译错误。

下一步在测试实例验证 Brain 问答、选卡和超时行为，再接入龙女仆 Combo。发布时保留独立的 Decks、Dialogs、卡库、SQLite 库和许可证；不要直接把测试产物覆盖到生产目录。

## 实时局面客户端构建

前面的183个输入和原DLL记录保留为历史基线。当前增量 [`public-board-snapshot.patch`](../executors/public-board-snapshot.patch) 在已恢复的完整公共服补丁之上新增 `BrainState.cs`、`DecisionTrace.cs`，并修改 `MaiBotBrain.cs`、`ClientCard.cs`、`GameAI.cs`、`GameBehavior.cs`、`Duel.cs`、`YGOClient.cs`。对应的 [`public-board-snapshot-manifest.json`](../executors/public-board-snapshot-manifest.json) 绑定原完整补丁和这8个输入修改前后的SHA-256；合并后检查185个构建输入，不覆盖原清单。下文早期记录中的184项是当时的历史结果。

在新的临时目录中克隆固定上游提交后执行：

```bash
git clone --no-checkout https://github.com/IceYGO/windbot.git state-windbot
git -C state-windbot checkout dec0535f8669dca01457a898890a968139711b19
python3 "$PLUGIN/tools/prepare_state_windbot.py" state-windbot
python3 "$PLUGIN/tools/check_public_windbot_source.py" state-windbot --turn-effects
```

`prepare_state_windbot.py` 要求HEAD为固定提交且工作区干净，先规范化行尾，再依次应用完整补丁、实时局面补丁和本回合效果台账补丁，逐层验证三次输入清单，最终为186个构建输入；不可对生产运行目录使用。只重建历史两层时使用 `prepare_state_windbot.py --board-only`，并配合检查器的 `--board-snapshot`。随后用前述固定.NET SDK镜像构建Debug并发布Release/Linux x64。不要混入旧版 `executors/MaiBotBrain.cs`，也不要重复叠加旧的四个执行器补丁。Windows/Mono旧项目不在本增量验证范围内。

新客户端仍需要运行包原有的Decks、Dialogs、实际卡库、原生SQLite库、许可证等，`dotnet publish` 输出本身不代表这些依赖已经全部具备。请在隔离实例中组装运行包，并把 Python 插件与新客户端一起测试；旧 DLL 不会自动产生新局面信息。

局面离线探针不使用生产资源或模型服务：

```bash
python3 "$PLUGIN/tools/board_state_contract.py" \
  --windbot-dir /absolute/path/to/state-windbot/publish \
  --docker --output /tmp/board-state-contract.json
```

Docker探针使用同一固定SDK镜像，禁用网络，客户端目录只读挂载。为独立于原生SQLite运行包，它通过反射把合成卡缓存交给实际DLL的卡片构造器；Python侧仍从合成SQLite库读取卡文。它验证实际DLL的动态Query数据、遮挡、历史窗口/重置/隔离，以及 `.q/.a` 问答、Python提示和选卡等处理函数的响应报文，不替代真实卡片规则结算或胜率评估。

初版结果见 [`board-state-build-2026-10-22.json`](board-state-build-2026-10-22.json) 和 [`board-state-contract-2026-10-22.json`](../knowledge/verification/board-state-contract-2026-10-22.json)：当时固定源码的独立Debug构建与Release发布成功，五类问答均携带有效快照且回答成功，无超时/失败；隐藏身份哨兵未进入问答文件或模型提示。该初版检查没有替换线上客户端、运行配置或重启服务。探针另覆盖先后攻、选卡、姿态及回退等报文，历史45题结果见[发动来源构建记录](activation-context-build-2026-10-24.json)。1.2.46另增加本回合效果台账的真实客户端报文检查，CI从固定上游提交应用三份补丁、构建DLL并执行同一探针，结果以对应提交的检查为准。

### EffectYn 来源修复（1.2.6）

上述记录是历史基线。当前局面增量补丁另包含效果确认来源修复：`GameBehavior.OnSelectEffectYn` 传递来源卡与未经兼容转换的描述编号，`AskSimpleChoice` 将控制者、区域与序号一并写入问题。Python 从卡库提示列解析效果，无法解析时保留编号与来源卡文，不猜效果顺序。清单扩展为5个变更文件，合并后仍是184个构建输入；原完整基线不改动，重建命令保持不变。

最新测试记录见 [效果来源修复](effect-context-fix-2026-10-22.json)。实际 DLL 探针共11次问答，新增同一卡的两个效果和墓地触发，验证真实报文的“发动/不发动”值为1/0；原选项下标0/1/2与隐藏身份遮挡检查继续执行。旧 DLL 能复现缺少来源的问题，新 DLL 全部通过。这里只验证信息传递与响应契约，不据此声称棋力或胜率提升。


### LLM 先后攻选择（1.2.11）

当前实时局面增量同时包含 `GameAI.OnSelectHand` 的模型选择入口和服务端开局顺序确认。`select_turn_order` 在发手牌前不附局面；`first_player` 是可选的服务器确认字段，不能把候选选择或当前行动方当作实际先后手。基线、SDK镜像和184项输入校验方法保持不变，Python与DLL需一起更新。

构建和测试记录见 [先后攻选择验证](turn-order-llm-2026-10-23.json)。实际DLL探针累计31次问答，新增先/后攻的真实响应报文、空模型答复和非法选项回退、关闭全权模式，以及开局确认与换局重置；四次主动失败中另两次来自既有发动/排序回退测试。回归共504项通过。这些检查验证接线与行为边界，不代表真实模型接口恢复或胜率提升。

### 客户端执行审计（1.2.27）

当前增量新增 `Game/AI/DecisionTrace.cs` 并修改实际响应发送入口 `YGOSharp.Network/YGOClient.cs`，可重建源码输入为185项。固定上游基线与 SDK 镜像沿用；校验清单与补丁 SHA 同步更新，私有运行包仅替换已核验的公共服 DLL。构建与35次实际 DLL 问答验证见[执行审计记录](decision-execution-audit-2026-10-23.json)。新增验证检查普通选卡的实际报文、双方座位、同名卡位置、合法自选、非法答案回退、预算回退和审计不可写时行为保持。合成夹具使用受控答复，不代表真实模型棋力或整局胜率。

独立的[实际接口离线检查](typhon-offline-model-probe-2026-10-23.json)仅使用部分观察夹具：各请求一次，旧提示选我方提·丰，更新后选对方龙女管家。保存模型配置ID、输入指纹、规范化选项及明确边界，不保存凭据、接口地址或内部推理。该检查与35次受控答复的客户端契约测试分别计数，不能混称为真实整局对战。

### 表示形式目标传递（2026-10-24 隔离构建）

`OnSelectPosition` 将服务器报文中的卡号通过明确的 `positionCardId` 参数写成 `position_card_id`。Python 为该怪兽提供身份与卡文；怪兽尚未出现在场上快照时也能判断，缺失卡号时明确标为未知。需要同时更新 Python 和重建后的公共服 DLL。

[构建与契约记录](position-context-build-2026-10-24.json)绑定该次补丁、185项构建输入、构建日志与实际 DLL 的 SHA-256。Debug 构建和 Linux x64 自包含 Release 发布通过；实际 DLL 探针共38题、33次答复、34份有效局面，包含5次刻意失败及4次不附局面的开局先后攻请求。新增三份相同局面、不同目标身份的姿态报文，确认协议响应分别为攻击1、守备4、未知目标守备4；只有一种合法姿态时直接响应。

这份记录仅覆盖隔离构建与合成契约测试，未作为生产发布或实战胜率证明。记录保留探针实际使用的 Python 输入哈希；其后修改的阶段提示文案另由回归与隔离对局验证。人工模型测试的完整提示和回执读取见[测试邮箱说明](../manual-duel-testing.md)。

### 发动手续中的选卡来源（2026-10-24 隔离构建）

`Duel.ActivatingChainIndex` 由真实 `CHAINING` 报文及连锁编号建立，`CHAINED` 后清空。选卡时仅在该状态有效时发送 `activating` 来源；`resolving` 继续使用正在处理的连锁编号，其余情况保持 `unknown`。提示明确区分发动手续与效果处理，不能把“除外”提示直接解释成支付代价。

[构建与契约记录](activation-context-build-2026-10-24.json)绑定新版补丁、185项构建输入和新 DLL。Debug 与 Linux x64 Release 构建成功；实际协议注册表和 `OnPacket` 路径验证连续发动选择、发动完成、CL2处理时仍存在CL3、链结束、换局、换回合、换阶段和不匹配连锁编号。共45题、40次答复、41份有效快照，保留原5次刻意失败；105项相关Python回归通过。记录验证合成协议流程，实际内核的消息顺序仍需下一局验证；未替换生产文件。
