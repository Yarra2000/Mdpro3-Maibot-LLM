# 龙女仆 Combo 知识

这里的 JSON 已接入 `BrainBridge`。1.1版在原有文字参考之外提供可跟踪的条件、资源检查点和受阻分支，详细字段与限制见 [路线计划](ROUTES.md)。它不直接生成游戏动作，LLM仍保留最终选择，也不声明胜率已经改善。根目录 `combos/` 的旧 `0.1.0` 草案仍未接入，不能混用两种格式。

## 已提供路线

1.2.35 新增 `dragonmaid-ladys.json` 的六段条件计划，覆盖小红＋手绿＋暗龙起手、锁鸟/无锁鸟分支、对方准备阶段续航及三战限制，详见[贴身路线与测试边界](dragonmaid-ladys.md)。原有五条基础路线继续保留。

修订5为五条路线增加结构化计划，匹配当前候选而不固定序号。既有更衣时补墓地整理属于可选资源动作，失败后仍保留可用融合；必要资源失败才转向整理盖放等保底。融合素材组包含本卡库绑定的管家，仍需引擎提供合法素材组合。旧1.0文字文档继续支持，旧客户端没有有效快照时暂停进度跟踪。

`dragonmaid-basic.json` 包含五条基础路线：

| 路线 | 入口中的已知资源 | 目标或用途 |
| --- | --- | --- |
| chamber-sheou | 寝室与一只已知大龙 | 检索更衣，合法素材融合耀光 |
| parlor-sheou | 客厅与一只已知大龙 | 堆更衣，合法回收后融合耀光 |
| chamber-tidying | 寝室 | 无法完成更高收益路线时检索整理，建立干扰 |
| laundry-battle | 洗衣与手卡中已知的7星龙 | 正确认识随机堆墓，在战阶开始窗口比较变身 |
| sheou-standby | 自己场上的耀光 | 在准备阶段比较合法复活对象，续航资源 |

修订3在修订2的卡库绑定基础上细化客厅选卡：先检查是否已有可用更衣；缺更衣且回收与融合可行时才优先送墓，已有更衣则比较整理或大龙等墓地收益，盛情需要明确后续用途。仍为五条建议路线，不强制替模型选择。

修订2绑定用户更新后的卡库 `04b1197239517ab50fb49db8450f83e920a81f5d82a83bdc8f9c7f7ed1aa8400`。逐张核对12张卡：11张卡名/卡文指纹一致，洗衣卡文更新后重新核对随机堆三张与7星变身限制，再更新其指纹。路线仍为五条，未绕过加载时的卡库或卡文校验。策略依据的官方卡文链接保存在每条路线的 `sources` 中；旧修订绑定的卡库仅作为历史记录。

路线中的步骤是条件性参考，不能仅凭入口匹配就假定整条路线可执行。例如墓地目前只传了数量时，不会据此认为某张卡在墓地；是否有通召、效果是否已用、融合对象与素材是否合法，仍需按实际候选重新判断。洗衣的随机堆墓不能指定结果。

修订4保持上述五条路线和卡库绑定，补充 `chain_action`（完整发动窗口）与 `sort_chain`（同时诱发排序）的匹配。仍按阶段、行动方和已知资源筛选；只提供参考，不强制发动或改变服务端合法顺序。

## 数据格式 1.0.0

Schema 位于 `schema/combo-knowledge.schema.json`，运行期另有不依赖第三方库的严格校验。禁止未知字段、重复 JSON 字段、重复卡号/路线 ID、无效引用和控制字符；文件最多 128 KiB，目录最多 32 份顶层 JSON。

- 文档记录 `id`、`revision`、`enabled`、固定的 `mode: advisory` 和 `card_database_sha256`。
- `cards` 使用稳定键，保存卡号、实际卡名及卡文/类型/等级指纹，不复制整份卡库。
- `recipes` 保存入口条件、优先级、问题类型、行动方、阶段、参考步骤、限制与官方来源。
- 入口只读取 `hand`、`mine`、`my_spell` 三个自方已知区域；缺失或未知卡号不能满足条件。
- 阶段使用已有 WindBot 协议值，例如准备阶段 `2`、主要阶段1 `4`、战斗开始 `8`、主要阶段2 `256`。

更换卡库后，先核对卡文和策略，再重算卡文指纹和文件 SHA-256；不要只改哈希来绕过不匹配。全部知识在每局开始时加载为不可变快照，局中修改到下一局才生效。

## 校验与预览

在插件目录执行：

```bash
python tools/validate_knowledge.py
python tools/validate_knowledge.py --card-db clients/ygopro/cards.cdb
python tools/validate_knowledge.py --card-db clients/ygopro/cards.cdb \
  --question tests/fixtures/dragonmaid-chamber-lorpar.q
```

第一条只校验结构与引用。后两条还校验实际卡库和所有卡文指纹，预览只打印参考资料，不调用模型。问题样例是合成协议夹具，不是实战录像。

如需制作或更新绑定，可在核对资料后使用 `duel.combo_knowledge.file_fingerprint(Path(...))` 记录卡库哈希，用 `card_fingerprint(detail)` 记录 `CardDatabase.card_details(...)` 返回的每张卡详情。指纹算法不需要模型或联网。

## 测试实例启用

功能默认关闭，老配置不变。先在单独测试实例的安装配置中设置：

```toml
[combo_knowledge]
enabled = true
max_recipes = 2
max_context_chars = 1800
```

麦麦插件管理中的位置：**打牌插件 → AI 与知识 → Combo 路线参考 → 启用本地 Combo 路线**。每局开始时加载，修改开关后从下一局生效；卡库不匹配时打开开关也不会使用旧路线。

仍需启用对应的 Brain 决策通道，并使用带全动作钩子的 WindBot。每次最多注入 1～3 条匹配路线，参考资料字符预算限制在 512～4000 之间；模型答复仍经过原来的候选范围校验。坏文件或卡库不匹配会写日志并跳过知识，不阻止原决策流程。

排查时查看 `【Combo 知识】` 日志、`knowledge_injected` 计数，以及每条决策历史中的 `combo_recipe_ids` 和 `combo_revision`。它们证明资料进入了哪一次决策，不证明模型一定遵循或路线实际结算成功。

## 实际 DLL 离线契约测试

新增探针使用指定的实际 `WindBot.dll` 构造自方已知状态，调用它的 `AskIdleChoice`、`AskCardSelection`、`AskSimpleChoice`，再由 Python 假模型完成 `.q/.a` 往返。它不连接游戏服务器，不调用付费模型，也不向聊天发送消息。

Linux 上需要 Python 3.11 以上，以及实际客户端运行目录和已缓存的固定 .NET SDK 镜像：

```bash
python tools/brain_contract_check.py --docker \
  --windbot-dir /absolute/path/to/clients/windbot-0x1362 \
  --card-db /absolute/path/to/clients/ygopro/cards.cdb \
  --output /tmp/brain-contract-report.json
```

Docker 探针禁用网络，客户端与卡库只读挂载，构建与问答都在独立临时目录。未指定 `--docker` 时使用系统 `dotnet` SDK。测试卡号和候选由探针合成，验证范围是跨语言文件契约，不是游戏规则结算或对局强度。

2026-10-22 验证结果保存在 `verification/brain-contract-2026-10-22.json`：实际加载的 DLL 哈希与线上基线一致，三类问题全部收到答复、三次全部有知识注入、零超时、零失败。本机 Windows/Python 3.14 完整插件测试为 325 项通过。

下一阶段用固定牌组、规则和对手进行受控实战，记录成功展开、被无效后调整、非法选择和耗时，再比较开启前后的变化。现阶段不直接替换生产实例。
