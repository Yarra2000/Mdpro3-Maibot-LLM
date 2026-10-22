# Linux 运行环境与验证

本仓库提供插件源码。MaiBot 宿主、YGOPro 内核、WindBot 运行包和游戏数据需要另外准备。原始 README 和 `executors/README.md` 保留了部署历史；其中“随包”、Windows `.exe` 构建、旧版 LLM 不可用等描述不能直接当作本源码仓库的 Linux 安装步骤。

## 先选择运行模式

| 模式 | 配置 | WindBot | 其他依赖 |
| --- | --- | --- | --- |
| 公共服 | `[remote] enabled = true` | `clients/windbot-0x1362/`，协议 `0x1362`；LLM 全权模式需要带 Brain 钩子的构建 | 可访问的兼容公共服、卡库、禁限卡表、卡组和 WindBot 配套资源 |
| 本地开房 | `[remote] enabled = false` | `clients/windbot/`，协议 `0x1361` | `clients/ygopro/` 内核、卡片脚本、数据库与房间网络配置 |

`config.toml.example` 默认同时关闭 `[plugin].enabled` 和 `[remote].enabled`，训练台默认关闭。模板不能说明当前服务器使用哪种模式。实际路径以安装目录的 `config.toml` 为准，相对路径基于插件目录解析。

公共服分支使用 `[remote].windbot_executable` 和 `windbot_dir`；`[paths].windbot_src_dir` 下的本地构建优先逻辑只用于本地分支。不要用本地 `0x1361` 构建替换公共服程序。

## 版本与来源如何记录

已采集的实际部署版本与文件哈希见 [2026-10-22 环境基线](dependency-notes/README.md)，其中包含部署包原有 Linux 构建说明。

开发版 `_manifest.json` 声明插件版本 `1.2.0`、MaiBot 范围 `1.0.0–1.99.0`、SDK 范围 `2.5.0–2.99.99`。线上采集基线仍为 `1.1.0`，未被本次开发替换。这些是兼容范围声明，实际安装版本需要另外采集。

客户端版本不能只写“最新 WindBot”。每份运行包需要记录上游仓库、准确提交、补丁列表、构建命令、目标架构、.NET 目标框架以及产物 SHA-256。现已从实际工作副本恢复完整改动，固定重建基线与步骤见 [公共服源码恢复与重建](dependency-notes/README.md#公共服源码恢复与重建)。新构建与线上 DLL 的差异限于构建标识和调试校验信息，其他字节一致；这不等于已经进行真实对局验证。旧 Windows 构建说明仍不适用于该 Linux 构建。

## 开局前预览整副卡组

与下节“每步实时局面”分工不同：开局预览解释构筑，实时快照描述此刻已知的状态；两者同时进入逐步决策。

配置版本1.9.0起，启用 LLM 决策的房间默认先读取本局实际 `.ydk` 的主卡组、额外和副卡组，合并同名卡数量，并按卡库提供每种卡的名称、类型、攻防等级和卡文。公共服先应用原有禁限过滤，再预览过滤后的卡表；本地内置牌组按实际脚本名定位。读取结果写为 `brain/room_*.deck.ydk`，WindBot 使用同一份副本，原始牌序不交给模型。

开房前由 `[llm].decision_model` 审阅一次，概括终场、启动/检索、资源循环、受阻备选与限制，输出额度1000 token。它同时完成原来的模型预热。模型调用彼此独立，因此后续每步提示都会重新带上完整卡表计数和最多2000字符的开局提要；不会假定模型记住上一次调用。

**宿主路由要求（1.2.2）**：`decision_model`、`summary_model` 和 `review_model` 填写 `model_task_config` 中的任务名，例如 `utils` 或 `planner`；不能填 `models` 条目的名字（例如 `qwen3-30b`）。空值明确传 `utils`。实际模型由该任务的 `model_list` 和选择策略决定，插件不能借此强制指定单个模型。不要为了打牌直接改动聊天使用的全局任务池。验收须通过部署宿主的 `llm.generate` capability，用完整决策问题测有效答复、延迟和合法性；单独直连供应商成功不代表插件调用成功。

**独立接口（1.2.5，可选）**：`decision_api_enabled=true` 后，出牌、预览与预热统一改用 `decision_api_base_url`、`decision_api_key`、`decision_api_model`，不再经过上述宿主任务路由。接口须兼容非流式 Chat Completions；可用 `decision_api_extra_body` JSON 设置供应商参数。缺少 HTTPX 时在宿主环境安装 `requirements-direct-api.txt`。独立接口默认关闭，总结、复盘和训练仍走宿主；验收要通过插件实际路由检查三类调用和等待上限。真实密钥仅保存在服务器 `config.toml`，密码框不代表磁盘加密。

```toml
[llm]
deck_preview_enabled = true
deck_preview_timeout_seconds = 20.0
```

默认等待20秒，可设0.1～25秒；超时、空回复、模型拒绝或异常只丢弃提要，全卡表仍提供给后续决策。找不到可靠卡表时记录日志，保留旧预热流程。只用脚本、不启用 LLM 决策的房间不调用预览模型。每副候选卡组增加一次模型调用，公共服拒收后换牌会重新预览新卡组；关闭开关可恢复原有预热。原本未配置这两个字段的旧配置会补默认值。

卡库缺卡时标记卡号与“效果未知”，过长卡文超过1800字符时明确标记截断。预览是整体构筑参考，不能作为实时剩余数量、抽牌顺序或当前手牌；副卡组仅作赛间参考。每一步仍按当前合法候选选择。构筑指纹、预览状态和每步 `deck_preview_injected` 计数用于核验资料是否进入决策，不能据此宣称胜率提高。

排查时搜索 `【开局卡组预览】` 日志；决策历史保存 `deck_preview_fingerprint`、`deck_preview_status` 以及包含卡表/提要的提示。运行期的卡表副本与问答文件不入 Git。

## 每步实时局面

需要在已恢复的公共服0x1362源码上额外应用 `executors/public-board-snapshot.patch` 并重新编译 WindBot，再配合本次 Python 修改使用。旧的183文件基线及完整补丁保持原样；新的增量包含4个构建输入的修改或新增，合并后校验184个输入。安装前按 [实时局面客户端构建](dependency-notes/README.md#实时局面客户端构建) 在独立目录重建，不能把旧 `executors/MaiBotBrain.cs` 覆盖进来。

所有发送给模型的问题入口共用一次实时采集，文件协议增加单行 `state=<JSON>`，答复协议保持 `id/answer` 不变。每次提供双方怪兽区、魔陷区、墓地和除外区的全部当前可见实例，自己的已知手牌，以及双方手牌、主卡组、额外等区域数量；表侧额外另列已知部分。卡名、卡号、位置、表示形式、原持有者、已收到的动态攻守/等级/阶级/连接/刻度、无效状态、攻击/特召标记、素材和指示物按实际记录提供。没有收到对应查询的属性标为“未知”，不能用默认零充当实测值。指示物来自最近收到的服务端查询，区域变化或盖回里侧会废弃旧查询记录，等待新数据。

快照附当前回合、行动方、阶段、LP、连锁深度、正在处理的连锁项与发动时身份快照。最近最多12条事件记录抽牌、移动、表示变更、召唤尝试/特召完成、发动、结算、攻击等；LP变化显示相对上次快照的净变化，不猜测变化原因。事件在发生时取值，不能在未知卡后来公开时回填身份。每场对局分别保存历史，新局会重置；事件窗口不是完整对局历史，也不直接提供可靠的“所有效果使用次数”。

对手盖卡、里侧除外、手牌和牌堆即使在客户端对象中留有旧卡号，也不会输出隐藏属性；对手手牌只给数量。自己的里侧卡只在客户端实际知道卡号时显示。已公开发动的手坑可以作为历史或当前连锁信息出现，但不视为它仍在手中。C#先遮挡，Python再验证和遮挡；坏快照不回退采用同一问题中的未校验旧区域行。

每步提示都含全量当前快照和最近变化，不依赖模型记住上一步。可见卡片的静态卡文按卡号去重，每种最多1800字符，超长会标记；不会只保留前12种墓地卡文。该信息会增加提示长度，实际模型耗时仍需受控实战评估，原有答复超时及合法候选校验继续生效。

旧DLL没有 `state` 时仍走旧提示，同时记录 `【实时局面】` 警告并标注资料不完整。新快照的处理计数为 `state_snapshots`、`state_missing`、`state_invalid`；决策历史保存 `state_snapshot_digest`，用于核对每一步用了哪份局面。计数成功只证明资料进入提示，不证明模型的战术选择正确。

LLM 全权模式要求 WindBot 能处理 `BrainFile`、`BrainFullControl` 等参数并通过 `.q/.a` 通道和 `duel/brain_bridge.py` 交互。文件名、存在补丁文件或哈希一致，都不能单独证明这些钩子已编译并工作。现有部署说明也不代表十个自定义执行器全部进入当前二进制。

## 准备依赖

在单独的 Linux 测试环境中，先安装与插件兼容的 MaiBot 和 SDK，并使用宿主的 Python 环境。宿主 Python 与第三方依赖以该 MaiBot 版本的 `pyproject.toml`、锁文件及官方安装说明为准；根目录 `requirements-dev.txt` 只用于本仓库的 JSON 校验。

将 `plugins/mai-play-ygo-linux/` 放到宿主的插件目录。Docker 环境要使用实际挂载对应的目录，容器路径和宿主机路径不是同一个地址。

由运行包维护者提供两份各自完整的 Linux WindBot 运行目录，包括可执行文件、运行库、`Decks/`、`Dialogs/`、`cards.cdb` 及其他配套文件。保留执行权限和相对布局；只复制名为 `WindBot` 的单个文件不能完成安装。如果运行包包含自带 .NET 运行时，按其 `runtimeconfig.json` 和构建记录核对，不能直接套用 Windows 安装方法。

本地模式还需要与 `server_launcher.py` 匹配的 `libygoserver.so`、`libocgcore.so`、`libsqlite3.so`、`cards.cdb`、`strings.conf`、`Data/lflist.conf`、`Data/script.zip` 及对应扩展数据。公共服模式不启动这份本地内核，但查卡与卡表处理仍会读取配置指向的本地数据。

三份 `cards.cdb` 分别位于 `clients/ygopro/`、`clients/windbot/` 和 `clients/windbot-0x1362/`。更新游戏客户端不会自动更新插件副本；更新时同时记录卡库、脚本和禁限卡表版本。三份哈希不同需要查明原因，哈希相同也不代表与公共服版本相同。

仅在新测试安装中，从 `config.toml.example` 创建 `config.toml`，填写路径和所选模式，最后启用插件。已有服务器保留自己的配置。模型通过 MaiBot 的模型服务配置；真实密钥、面板密钥和房间密码不进入 Git。WebUI 默认绑定回环地址，远程查看可通过 SSH 隧道。

`tools/setup_clients.py` 面向 Windows 的 `ygopro.exe`、`WindBot.exe` 布局；`tools/check_windbot_build.py` 也检查旧的 `bin/Release/WindBot.exe`。它们不是已验证的 Linux 安装或公共服构建流程。

## 生成只读环境清单

工具仅依赖 Python 标准库，要求 Python 3.11 以上。在插件目录执行，尽量使用宿主实际运行的解释器：

```bash
python tools/runtime_inventory.py --host-root /MaiMBot --output /tmp/ygo-runtime-inventory.json
```

宿主不在 `/MaiMBot` 时替换 `--host-root`。清单记录解释器、宿主项目声明、已安装 SDK 等包版本、磁盘配置选择的模式、客户端元数据与文件哈希。缺少文件标记为 `exists: false`；配置缺失时读取模板并明确标记。`files` 列出默认目录，自定义路径只额外采集所选 WindBot 可执行文件。

工具不启动房间、不调用模型、不更改配置；只有指定 `--output` 时才写本地结果文件。它不输出模型 Key、密码、面板密钥或运行数据库。清单反映采集时的磁盘和解释器环境，不证明当前服务进程已加载相同配置。

## 测试分层

不安装 MaiBot 或游戏数据也能运行：

```bash
python tests/test_protocol.py
python tests/test_runtime_inventory.py
```

本仓库 CI 在 Python 3.12 和 3.14 上运行上述测试、插件语法编译和根目录 JSON 校验。额外的 Linux 作业从固定上游和补丁构建 WindBot，并用合成局面、假模型验证实际 DLL 的五类决策问答；不连接游戏服务器或调用付费模型，也不验证模型出牌效果。

Combo 知识校验、16 项知识回归与原有 30 项决策桥测试也纳入上述 CI。完整插件回归另外在 Python 3.13 的 Windows/Linux 作业运行，依赖见根目录 `requirements-plugin-tests.txt`。

完整插件测试需要 SDK、Pillow 和 pytest 等测试依赖。1.2.0 已把 `tests/test_remote.py` 等资源依赖改为独立夹具，普通回归不再要求客户端二进制或真实卡表。本机完整插件回归已验证 357 项通过；这仍不包含实际游戏规则结算或胜率评估，历史“293 项”不再作为当前结果。

完成依赖准备后，在隔离的测试实例中验证公共服入房、合法卡组、完整对局、Brain 问答和超时处理、赛后复盘。`tools/brain_channel_check.py` 等工具会真正启动对局或调用模型，执行前应阅读参数和测试目标。用固定卡库、禁限卡表、牌组与局面保存结果，之后再比较 Combo 接入前后的变化。

## 协作与发布

代码通过 GitHub 分支和 PR 协作，CI 验证通过后由维护者发布到测试实例。Windows 管理 Linux 运行状态使用 SSH；Git 负责代码版本，不承担实时控制或同步数据库。生产更新应先备份并记录版本，再按明确文件范围发布，检查通过后切换，失败时回退。

运行期目录中的 `deck_pool.db`、`lessons.db`、`brain/`、录像、卡图和训练记录独立于插件源码。二进制和游戏数据继续排除在本仓库之外；以后需要分发运行包时，单独核对来源、许可证与构建记录。
