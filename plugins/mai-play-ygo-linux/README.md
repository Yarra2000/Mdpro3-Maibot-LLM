1.2.26：约战补充“过来打牌”“请小蓝来打牌”等表达，模型等待窗口为10分钟。“房间号呢”“开好了吗”等同一人的进度追问保留原截止时间，不延长或复活授权；取消、换话题、到期、使用一次后失效。开房与发送结果返回结构化状态；聊天模型仍决定是否接受约战，规划与回复读取实时房间事实，发送前纠正虚报的成功和连接信息。地址与口令取自当前真实房间，失败不会生成房间号。

1.2.25：自然语言约战仍由聊天模型决定是否接受及调用 `ygo_duel_start`。近期有效请求出现时，规划与回复阶段补充实际对战能力和授权状态；不改人设、不把约战转成命令。规划阶段只在本轮真实提供了开房工具时补充说明，不绕过宿主的工具可用性检查；授权不会因读取上下文而消费，取消、过期、已使用或其他群聊不沿用。

1.2.24：模型查卡准确匹配后自动展开卡图并调用视觉模型读取插画，`ygo_card_inspect` 可按卡号继续。命令查卡保持原版 QQ 样式，同步卡片资料并在单卡或选卡后后台识图；识图失败不编造外观。

1.2.22：抽卡记录明确标注游戏王 OCG 与资料已知状态；小蓝可据此回答抽到什么和卡片用途，卡图画面细节仍以实际识图结果为准。

1.2.21：命令抽卡和工具抽卡均将卡名、卡号、类型、攻守和效果同步给小蓝，支持后续讨论；QQ群展示沿用原样，猜卡出题不泄露答案。

1.2.19 修复 QQ 图文消息卡图退化为 `[image]`，使用 SDK 正确的图片字段；增加最终 QQ 消息编码验证。

1.2.23 支持直接向小蓝约战开房：“来找小蓝打牌”“小蓝来打一局”“小蓝，和我打一局”，或真实 @小蓝说“来打牌”；这些表达无需再补一句开房。模型调用仍须有近期收到的真实群友请求（1.2.26 起为10分钟），使用一次即失效；未指向小蓝的“想打牌”“来对哈”、旁人约战、引用、否定、未来和过期消息不授权。直接发送 `/开房`、`/开局` 也仍可使用。拒绝的模型调用不启动客户端、不打断电脑练习，也不向群里发送拦截提示。

1.2.17 默认按 ocgbot-v2 0.2.10.6 原版复刻 QQ 展示与交互：原版背景、字体、卡运系列图、合并转发、裸数字选卡和直接猜卡，保留工具调用、卡池自动更新与小蓝卡组联动。资源安装与验证说明见 [OCG 使用说明](OCGBOT.md)。

1.2.20 增加YGOMobile 3.13.8样本对应的YRP2/0x1362应答式录像重放。独立内核按原始种子、卡组与应答重建事件，核验成功后接入QQ群选卡案例学习；未记录结局时仅确认已录操作段。独立运行包、支持范围与回执说明见 [QQ群录像学习](REPLAY_LEARNING.md)。

1.2.15 新增 [QQ群录像学习](REPLAY_LEARNING.md)：发送录像后解析、按群归档，由管理员选择参考方；可追溯的单选案例在当前条件匹配时提供决策参考，不会冒充已学习完整Combo。

1.2.14 增加资料卡池自动更新，默认每 12 小时检查百鸽校验值，有变化才下载、校验并切换完整快照。使用 `/卡池状态` 查看结果，管理员可 `/更新卡池` 立即同步；新卡自动进入查卡、抽卡、卡运和猜卡。更新保存在宿主数据目录，失败继续使用旧快照；实际对局的新卡支持仍需客户端配套脚本。配置见 [自动更新说明](OCGBOT.md#卡池自动更新)。

1.2.13 将 nonebot-plugin-ocgbot-v2 的主要功能移植进本插件，支持命令与 `ygo_ocg` 模型工具：本地查卡与俗称、随机一卡、每日卡运、猜卡、卡价、萌卡饼图、禁限表以及查询小蓝现有卡组池。使用 `/ocg帮助`；安装、兼容差异和网络验证边界见 [OCG 使用说明](OCGBOT.md)。无需另跑 NoneBot，无需更换 WindBot DLL。

1.2.12 为五条龙女仆基础路线增加条件、资源检查点、候选匹配和受阻分支，保留LLM最终选择；每局分别跟踪，实际局面确认后才推进。配置与编写方法见 [路线引擎](knowledge/ROUTES.md)，本版无需更换1.2.11的WindBot DLL。

1.2.11 公共服 LLM 全权模式把获得选择权后的先后攻交给模型，依据完整构筑和卡文判断；发手牌前不提供虚构局面，开局后明确显示服务器确认的实际先后手。需要同步更新公共服 WindBot DLL，失败时记录脚本回退。配置和验证见 [先后攻选择](RUNTIME_SETUP.md#先后攻选择)。

1.2.9 补齐同时诱发的自排连锁：完整顺序由模型决定，明确加入顺序和倒序结算；逐个询问时也规划后续诱发并允许自连锁。需要同步更新公共服 WindBot DLL；关闭全权模式、超时或无效排列时仍回退默认顺序。

1.2.8 修复全权模式发动窗口：单张效果与空连锁也先问模型，明确不发动会阻止脚本执行；强制效果不能跳过。效果菜单显示卡库文字，主阶段动作完整展示并支持改变表示形式。需要同步更新公共服 WindBot DLL。每步等待、每回合预算耗尽、接口失败或无效答复时仍按原设计回退脚本；其他模式保持原行为。

1.2.7 补充选卡用途、当前结算来源和候选区域；需要同步更新公共服 WindBot DLL。客厅堆墓不再套用丢弃手牌的提示，候选超过20张也会询问模型，选卡明细可追查实际选中的卡。

# 麦麦玩游戏王（Linux / MDPro3 / 公共服）

1.2.6 修正小龙等卡牌的发动确认信息：需要同步更新公共服 WindBot DLL，才能把来源卡和效果描述编号传入提示。模型仍可选择不发动。Combo 开关位于「AI 与知识 → Combo 路线参考 → 启用本地 Combo 路线」；修订2已核对并绑定当前卡库，旧卡库不能直接使用该绑定。

麦麦插件管理页（1.2.4）分为「开房与群聊」「AI 与知识」「面板与查卡」「高级设置」。模型框填写宿主任务名（如 `utils`），不是模型条目名；输入框下直接显示单位、示例和生效条件。模板支持多行编辑，密码默认遮挡。这里修改的是麦麦自带插件管理中的配置页；独立卡组管理面板仍由 `[webui]` 控制。升级保留原有配置，刷新页面即可看到新布局。

本源码仓库的 Linux 安装步骤见 [运行环境](RUNTIME_SETUP.md)。1.2.0 新增可选的 [龙女仆 Combo JSON 知识](knowledge/README.md)，默认关闭，已接入决策提示；下文保留原部署包的历史说明，运行依赖需要另行准备。

LLM 决策现默认在开房前预览实际整副卡组（主/额外/副及卡文），生成打法提要，后续每步携带完整卡表计数与提要。配置、调用开销和失败处理见 [开局卡组预览](RUNTIME_SETUP.md#开局前预览整副卡组)。它与可选 Combo JSON 相互独立。

配合新增的公共服 WindBot 实时局面补丁，每次请求决策还会提供双方当前场上、墓地、除外区的可见卡片及卡文、双方区域数量、连锁与最近事件。对手未知身份继续遮挡；安装与验证见 [每步实时局面](RUNTIME_SETUP.md#每步实时局面)。仅更新 Python 插件不能让旧 DLL 补出缺失信息。

让麦麦在 **Linux** 上和群友打游戏王。支持两种模式：

| 模式 | 对局服务器 | 协议 | 出牌大脑 | 需要端口映射吗 |
|---|---|---|---|---|
| **公共服（当前启用）** | `mygo.superpre.pro:888` 这类现成 YGOPro 服 | **0x1362** | `clients/windbot-0x1362/WindBot` | **不需要** |
| 本地开房（备用） | 插件自己起 MDPro3 的 `libygoserver.so` | 0x1361 | `clients/windbot/WindBot` | 需要把 17920 映射到宿主机 |

当前配置是**公共服模式**：插件不再本地开内核，也不占 17920；麦麦直接连
`mygo.superpre.pro:888`，用随机房间密码占房主，群友在 MDPro3 里选同一台服务器、
输同一个密码进来，人齐后麦麦自动开始。

> 这是 [mai-play-ygo](https://github.com/erhan111119/mai-play-ygo) 的 Linux 移植版，
> 不依赖 Wine / mono / Windows。
> 公共服模式复用原插件的闸门 / 协议 / 记录器 / 查房 / 卡组池 / 面板，只把「对局内核 +
> 出牌大脑」换成 Linux 可用的组合。

## 公共服模式怎么用

群里发送 `/打牌帮助`、`/游戏王帮助` 或 `/ygo help`，即可收到开房、查房、卡组投稿/随机/固定和管理员指令说明。任何群友都可查看，插件直接回复当前会话，不需要调用模型；管理员操作仍沿用原有权限。

1.2.3 起所有群合计同时只允许一局：创建房间、等玩家、打牌和收尾都占用名额。第二个请求会在发起请求的群收到忙碌提示，不会启动第二个客户端。正常结束或取消并完成清理后才能重开；旧 `max_concurrent_rooms` 配置不再放宽此限制。

1. 群里说“来找小蓝打牌”“小蓝来打一局”“小蓝，帮我开个房”，或真实 @小蓝说“来打牌”；也可发 `/开房`（支持 `/开局`）。仅说“想打牌”不会开房；
2. 插件会发：

   ```text
   服务器 mygo.superpre.pro:888
   房间密码 xxxx
   ```

3. 群友在 **MDPro3** 的「联机」里选「超先行服」（或手动填 `mygo.superpre.pro:888`），
   加入房间时填上面的密码；
4. 麦麦先连进去占房主；群友进来并点准备后，麦麦会自动点开始；
   如果群友比麦麦先到、房主是群友，请在房间里点「开始」；
5. 打完插件把胜负与过程复述发回群里。

**不需要**把 17920 映射到宿主机，也**不需要** `maibot-ygo-gate` 这类旁路容器——
这是和本地开房模式最大的区别。

## 公共服模式的两个“暗坑”（已经处理）

### 1. 协议必须是 0x1362

公共服（`mygo.superpre.pro`）的版本是 **0x1362**；本地 MDPro3 的
`libygoserver.so` 是 **0x1361**。混用会分别表现为：

- 0x1361 客户端连公共服：服务器回 `STOC_ERROR_MSG`（版本不兼容）并断开；
- 0x1362 客户端连本地 `libygoserver.so`：`STOC_CONFIRM_CARDS` 读越界、整局卡死。

所以包里放了两份 WindBot，由模式自动选择，配置里不要手动混。

### 2. 公共服会按它自己的禁限卡表检查卡组

本地内核可以用 `no_check_deck` 跳过检查，公共服不会：带禁卡的卡组会被回
`STOC_ERROR_MSG`（`msg=2`，附带卡号）然后踢出房间，WindBot 只会静默退出。

插件在开局前会按本机 `lflist.conf` 洗一遍选中的卡组：

- 禁卡（限制 0）剔除；
- 准限/限制按 1/2 张截断；
- 主卡组不足 40 张时，用这副牌里仍可用的卡补满，再用常见合法卡兜底；
- 主卡组 ≤60、额外/副卡组 ≤15；
- 过滤后的 `.ydk` 写在插件数据目录 `remote_decks/`，**不改原卡表**。

它不是服务器那张表的替代品（服务器可能多禁几张新卡）。所以开房时还会做**服务端检查**：

1. 先起房间，但**先不公告**；
2. 等 2 秒看公共服有没有回 `DECKERROR`（日志会带卡号）；
3. 被拒就停掉这副，换下一副再试（最多 3 副，并记住被拒的卡组，后续开房跳过）；
4. 只有真正被服务器接受后才把地址/密码发到群里；三副都被拒则不公告，直接报错。

这样不会再把“bot 已经被踢的空房间”发给群友。

### QQ 直接发 .ydk 文件

把一个 `.ydk` 文件直接发到群里（不需要配指令），插件会：

- Hook 挂在 `chat.receive.before_process`（这个版本的 Host 把 `ON_MESSAGE` 调用注释掉了，EventHandler 不会触发）；
- 下载并识别 `.ydk`，导入全局卡组池，文件名作为卡组名；
- 回一条「已收下…」或具体失败原因；
- 不是 `.ydk` / `.txt` 的文件会放行，不拦截正常聊天。

限制：文件不超过 2MB；QQ/NapCat 文件消息必须带可用的 `url`（或文件段里带 base64）；
拿不到链接时会回一条读取失败，改用面板上传或 `/加卡组` 粘贴。

### 面板导入卡组

卡组页顶部有「导入自定义卡组」：

- 选择 `.ydk` 文件，或把 `.ydk` 内容 / `ydke://` / 萌卡链接 / 卡组码粘进文本框；
- 可填卡组名，留空自动起名；
- 导入后进入**全局卡组池**，不会自动固定；到列表里用 `/固定卡组 <编号>` 或 `/加入随机 <编号>` 才会被开房使用；
- 公共服仍会按自己的禁限表检查；开房时被 `DECKERROR` 拒收会自动换下一副。

## 安装

1. 把整个 `mai-play-ygo-linux` 目录放进 `<MaiBot>/plugins/`；
2. 确认 `config.toml`：

   ```toml
   [plugin]
   enabled = true

   [remote]
   enabled = true
   host = "mygo.superpre.pro"
   port = 888
   password = ""                 # 留空＝每局随机
   filter_banlist = true
   windbot_executable = "clients/windbot-0x1362/WindBot"
   windbot_dir = "clients/windbot-0x1362"
   ```

3. 在 WebUI 插件页启用/重载；
4. 群里 `/开房` 试一局。

插件目录自带全部运行时，不需要另外装 ygopro / WindBot：

```
clients/
├── ygopro/                  # 本地开房模式用的内核（公共服模式不用）
│   ├── server_launcher.py   # ctypes 加载 libygoserver.so
│   ├── libygoserver.so      # MDPro3 Linux 服务端（GPL-3.0）
│   ├── libocgcore.so        # 规则内核（GPL-2.0）
│   ├── libsqlite3.so
│   ├── cards.cdb / strings.conf
│   ├── Data/lflist.conf     # 洗卡组用
│   ├── Data/script.zip
│   └── expansions/
├── windbot/                 # 本地开房模式：0x1361 WindBot + 51 副卡表
└── windbot-0x1362/          # 公共服模式：0x1362 WindBot + 73 副卡表
```

运行期写盘都在插件数据目录，不写插件源码目录（否则会触发 MaiBot 文件监听、重载插件、
掐断对局）：

- 远程房间的洗后卡表：`<数据目录>/remote_decks/`
- 本地开房的录像：`<数据目录>/ygopro/replay/`
- 卡图缓存：`<数据目录>/card_pics/`

## 配置

模板见 `config.toml.example`。公共服模式最常改的：

| 键 | 用途 |
| --- | --- |
| `[remote] enabled` | `true`＝公共服模式；`false`＝本地开房 |
| `[remote] host` / `port` | 公共服地址，默认 `mygo.superpre.pro:888` |
| `[remote] password` | 固定房间密码；留空＝每局随机 |
| `[remote] filter_banlist` | 开局前按本机 `lflist.conf` 洗卡组（建议开） |
| `[remote] windbot_executable` / `windbot_dir` | 0x1362 WindBot |
| `[duel] windbot_deck` | 出牌思路：`generic`（通用）/ `auto` / 具体名字（如 `Blue-Eyes`） |
| `[duel] open_message` | 开房公告模板；默认 `【游戏王】房间开好了\n{hint}`，**不含 bot 名字** |
| `[duel] public_host` / `listen_port` | **只在本地开房模式用**；公共服模式忽略 |
| `[llm] summary_model` | 对局总结用哪只模型（填宿主 `model_config.toml` 的 `name`） |
| `[webui] port` | 面板端口，默认 17912 |
| `[training] enabled` | 默认 `false`（Linux 包不带训练用的源码树） |

模型名填的是宿主 `config/model_config.toml` 里那个模型的 **`name`**，不是 `model_identifier`。
留空＝跟宿主默认插件任务（`utils`）走。

### 开房播报模板

默认公告是：

```text
【游戏王】房间开好了
服务器 mygo.superpre.pro:888
房间密码 xxxx
...
```

它**不会出现“麦麦”**。想改就改 `[duel] open_message`：

```toml
[duel]
open_message = "【游戏王】房间开好了\n{hint}"
```

可用占位符：

| 占位符 | 内容 |
| --- | --- |
| `{hint}` | 完整的连接信息（服务器、端口、密码、MDPro3 步骤），通常只需要它 |
| `{host}` / `{port}` / `{password}` / `{server}` | 地址、端口、房间密码、`host:port` |
| `{bot_name}` | 机器人当前显示名；**默认模板不写它**，想保留名字才写 |
| `{mode}` | `公共服务器` / `本地开房` |
| `{platform}` | `mdpro3` / `ygomobile` / `未指定` |

字面量花括号要写成双花括号。模板写错（占位符拼错/花括号不配对）会记日志并自动回退默认文案。

## 面板

面板跟着公共服模式改了几处，避免把本地开房的参数当成公共服的：

- **总览**新增「对局模式」卡：公共服/本地、服务器地址、协议（0x1362/0x1361）、
  密码策略（固定/每局随机）、是否洗卡组、WindBot 路径、是否需要端口映射；
- **对局页**顶部按模式显示横幅：公共服会直接写 `mygo.superpre.pro:888` 和“不需要端口映射”，
  房间卡片上带「公共服 + 地址 + 房间密码」；空状态也会说明当前是公共服还是本地闸门；
- **卡组页**在公共服模式下顶部提示“开局前会按 lflist 洗牌”，
  并把原来的「AI 决策」下拉换成「公共服 · 脚本出牌」：0x1362 上游 WindBot 没有
  `MaiBotBrain` 钩子，留着下拉只会让人以为改了会生效；
- 面板仍默认只监听容器内 `127.0.0.1:17912`，每个接口都要密钥。

## LLM 全权出牌与赛后复盘（实验）

公共服的 0x1362 WindBot 已经编入 `executors/` 的 `MaiBotBrain` 钩子，可以让模型参与出牌：

```toml
[duel]
brain_enabled = true          # 无效目标问模型
brain_negate_gate = true      # 连锁发不发/发哪张问模型
brain_idle_choice = true      # 主要阶段每一步动作都由模型选（全权，慢）
brain_max_idle_per_turn = 20
review_after_duel = true      # 打完复盘，写知识库

[llm]
decision_model = ""           # 出牌/决策模型；留空跟宿主 utils
decision_timeout_ms = 4000
review_model = ""             # 复盘模型；建议比出牌模型聪明，留空跟 utils
review_timeout_ms = 25000
```

要点：

- `decision_model` 与聊天模型分开；留空就是宿主 `[model_task_config.utils]`。必须用**不思考**的快模型，否则每步都可能超时回退脚本。
- 1.2.5 起可在麦麦插件管理 → **AI 与知识** 开启「出牌使用独立模型接口」，单独设置 Base URL、API Key、模型 ID 和可选 JSON 参数。开局卡组预览、预热和每步决策都会使用该接口；总结、复盘与训练仍使用各自宿主任务。关闭独立接口时恢复 `decision_model`。
- 当前覆盖：**主要阶段动作、战斗宣言、攻击目标、选卡（丢卡/取对象/素材）、选/取消、表示形式、区域选择、Option、Yes/No、EffectYn、连锁/无效目标、排序、属性/种族宣言**。
  到这里，**对局内的提示已全部接入**（除赛前猜拳/先后手这类非出牌选择）；卡名宣言给模型的是前 200 张合法候选，选中后仍必须是服务端 `avail` 里的卡。
- 全权出牌每步约 1~2 秒；一回合十几步会明显慢，公共服虽然给 240 秒，但真人对手要等。超时/非法答复会自动回退脚本。
- 打完只在 `review_after_duel=true` 且有决策记录时复盘；复盘结果写 `lessons.db`，**不刷群**，会通过 `ygo_lesson_search` 工具给聊天用，并在下一局决策 prompt 里检索最相关的几条。
- `clients/windbot-0x1362/` 是**打过 `executors/` patch 的构建**，不要拿上游原版覆盖；否则 `BrainFile`/`BrainIdleChoice` 会静默失效（WindBot 只会按脚本打）。

独立接口兼容非流式 Chat Completions，Base URL 通常填写 `https://供应商地址/v1`，插件追加 `/chat/completions`；也接受完整接口地址。它不支持仅提供其他消息协议的接口。新安装若宿主缺少 HTTPX，在宿主 Python 环境安装 `requirements-direct-api.txt`。

```toml
[llm]
decision_api_enabled = true
decision_api_base_url = "https://api.example.com/v1"
decision_api_key = ""          # 只在服务器本地填写
decision_api_model = "your-model-id"
decision_api_extra_body = '{}' # 按供应商文档添加关闭思考等参数
decision_timeout_ms = 8000     # 8 秒；Python 预留 400 毫秒交回答案
```

API Key 在页面默认遮挡，仍以明文保存在服务器 `config.toml`，不要提交到 Git。接口错误只记录状态码和错误类别，不记录密钥、响应正文；429 不自动重试或切回宿主任务，以免继续挤占调用额度。超时取消在途请求并交给脚本；原有连续失败熔断保持生效。未启用时不改变现有模型路由，未填写独立接口凭据也不会自动启用。

## 本地开房模式（备用）

把 `[remote] enabled` 改成 `false`，就回到原来的方式：

- 插件用 `clients/ygopro/server_launcher.py` 加载 MDPro3 的 `libygoserver.so` 起本地房间；
- 出牌大脑用 `clients/windbot/WindBot`（0x1361）；
- 群友连**本机**，需要把闸门端口映射到宿主机：

  ```yaml
  services:
    core:
      ports:
        - "17920:17920"   # 游戏王闸门（本地开房模式才需要）
  ```

  然后 `[duel] public_host` 填宿主机局域网/公网地址，`listen_port = 17920`。
- 不想重建容器时，可以用 `tools/install_gate_proxy.sh` 起一个 `alpine/socat` 旁路容器，
  把宿主 17920 转到 `maim-bot-core:17920`。

本地模式的完整说明仍适用：[clients/ygopro/README.md](clients/ygopro/README.md)、
[clients/windbot/BUILD.md](clients/windbot/BUILD.md)。

## 指令

| 指令 | 作用 |
| --- | --- |
| `/开房` `/开局` | 开一局并把服务器地址与房间密码发到群里 |
| `/查房` `/战况` `/局面` | 出棋盘图；其余房间再各报一段文字 |
| `/加卡组 <卡组码> [名字]` | 投稿卡组（也可以直接发 `.ydk` 文件，或到面板卡组页上传/粘贴） |
| `/卡组列表` `/卡组详情` `/删卡组` | 看池子 / 看详情 / 删投稿（`/删卡组` 是管理员操作） |
| `/加入随机` `/移出随机` `/随机池` `/固定卡组` | 随机池与固定卡组 |
| `/清空卡组` `/对局名字` | 只清本群投稿 / 改对局内名字（都需操作权限） |

模型可调用的工具：`ygo_duel_start`、`ygo_duel_status`、`ygo_duel_stop`、`ygo_deck_list`、
`ygo_card_search`、`ygo_card_image`。

## 架构

```
plugin.py / wiki.py           # 插件主体（开房、卡组池、指令与工具）与百科检索
webui.py                      # 插件自带面板
duel/
  session.py                  # 一局的生命周期；remote_host 非空时走公共服分支
  remote.py                   # 公共服卡表过滤
  room.py                     # 本地内核（server_launcher.py）与 WindBot 进程
  gate.py                     # 本地：对外闸门；公共服：只观测 bot 流量的本地代理
  protocol.py / recorder.py / fieldstate.py / field_image.py / cards.py / deckcode.py
clients/
  ygopro/                     # 本地内核（libygoserver.so + 启动器 + 卡库/脚本）
  windbot/                    # 0x1361（本地）
  windbot-0x1362/             # 0x1362（公共服）
```

公共服模式下闸门只监听 `127.0.0.1` 的随机端口，接 WindBot 的连接并原样转发到公共服；
群友不经过它。这样记录器仍能看到 bot 收到的全部对局报文，胜负/过程/总结照常生成。

## 验证

```bash
# 1) 公共服卡表过滤（不联网）
python3 -m pytest tests/test_remote.py -q

# 2) 插件测试（293 项；test_netguard 有 1 项与容器 DNS 有关，可 --ignore）
python3 -m pytest tests -q --asyncio-mode=auto

# 3) 本地内核单独起（本地模式；端口 0 由内核挑）
python3 clients/ygopro/server_launcher.py 0 0 0 0 F T F 8000 5 1 180 0
```

本机实际跑过的完整链路：

- 公共服：插件 `tool_start_duel` 开房 → 公告 `mygo.superpre.pro:888` + 随机密码 →
  第二个 0x1362 WindBot 用同密码/合法卡组加入 → 麦麦自动开始 → 打完播报（胜负、回合、
  关键动作都正确）；
- 本地：`libygoserver.so` + 两个 0x1361 WindBot 整局；插件闸门/记录器整局。

## 常见问题

**连公共服后 bot 不进房间 / 立刻退出**
看插件日志里的 `DECKERROR`（会带卡号）。现在插件会自动换下一副（最多 3 副）并等服务器
接受后才公告；如果三副都被拒，会直接报错、不发房间。公共服禁限表和本机不一样时，也可以
换一副牌或更新 `clients/ygopro/Data/lflist.conf`；`filter_banlist` 必须为 true。

**群友进不来**
确认 MDPro3 里选的是 `mygo.superpre.pro:888`，密码大小写一致；公共服模式和本地模式
的“服务器地址”不是同一个，别填成 `192.168.x.x:17920`。

**房间是群友先开的，麦麦不点开始**
麦麦只有在它是房主时才会自动开始；群友先到成了房主时，请在房间里点「开始」。

**WindBot 报 `Couldn't find a valid ICU package`**
随包 `WindBot.runtimeconfig.json` 已设 `System.Globalization.Invariant=true`；换自己的
构建时保留这一项。

**面板打不开**
面板默认只监听容器内 `127.0.0.1:17912`。要从宿主访问，先把 `[webui] host` 改成
`0.0.0.0` 并确认密钥足够长，再把端口映射出来。

**公共服临时维护/换域名**
改 `[remote] host` / `port` 即可，不用动代码；本地模式不受影响。

## 许可与随包内容

- 插件本体 **MIT**（见 `LICENSE`）。
- `clients/ygopro/libygoserver.so`、`libocgcore.so` 来自 **MDPro3**（GPL-3.0）：
  https://github.com/SethPDA/MDPro3 ；对局规则来自 ygopro（GPL-2.0）：
  https://github.com/mycard/ygopro 。本包未修改这两个库。
- `clients/windbot/` 是上游 **IceYGO/windbot** `v0x1361` 的 .NET 8 交叉编译；
  `clients/windbot-0x1362/` 是同一上游 **v0x1362 / master** 的构建。两者都是 MIT，
  `LICENSE` 随包。只裁掉了 `System.Web` 服务端模式，出牌逻辑未改。
- `cards.cdb`、`strings.conf`、`lflist.conf`、`Data/script.zip` 来自 MDPro3 /
  ygopro-database / ygopro-scripts，上游未声明许可，作为社区资料原样随包，不主张权利；
  权利方要求即删。
- 卡图没有随包（体积大、许可不明）。`/查房` 会优先用数据目录缓存，缺图时走 CDN 自动补；
  想用 MDPro3 本地卡图，把 `[paths] card_art_dir` 指到 `Picture/Art`。

## 和 Windows 原版的关系

这个目录是独立插件（id `mai-play-ygo-linux`），不会覆盖或干扰原来的 `mai-play-ygo`。
两边数据目录、面板端口（17912 vs 17911）、插件 id 都分开。

`executors/` 里的十副专属 C# 执行器、`MaiBotBrain` 阻抗决策层、训练台依赖 Windows 原版
那套 WindBot 源码与补丁；Linux 包没有编进去，`[training] enabled=false`。公共服模式用的是
上游 0x1362 的 70 副可用内置卡组思路（73 副卡表里映射表认得 70 副）；本地模式用上游 0x1361 的 51 副。

### 逐步复盘与场景教训（1.2.10）

开启插件配置「赛后复盘」后，完成对局会调用独立的 `llm.review_model`（留空沿用宿主 `utils`）。群内发送 `/对局复盘` 或 `/打牌复盘`，查看本群最近一局报告。

报告按原始 `D编号` 列出回合、实际选择、问题原因、当时候选内的替代项与收益。它会区分合理、改进建议和待确认；没有明确失误可以返回零条，接口失败不会伪装成“没问题”。模型答复写入邮箱不代表引擎确认执行；后续快照也不能证明单步因果。未观察到的回退动作不归咎于模型。

只有提供当时局面证据、不同合法候选和较高置信度的建议，才有资格成为可复用教训。下一步按当前卡组及构筑、问题类型、效果来源、操作提示、阶段和可见卡检索，最多3条。提示词要求再次核对条件，不复制旧候选序号，不强制覆盖当前决策。候选核验不会替代游戏引擎重演，也不保证模型策略判断正确。

`lessons.db` 自动增加字段和报告表，旧条目保留但不自动注入。完整当时证据、提交覆盖范围和模型报告均在运行数据中，不上传 GitHub。复盘输入有字符预算，报告明确显示省略步骤，不将未提交的步骤当成已分析。
