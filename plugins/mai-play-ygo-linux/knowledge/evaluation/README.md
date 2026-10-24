# 小模型单步局面题库

`dragonmaid-v1.json` 包含 16 道题：15 条来自已经完成的隔离对局，另有 1 条明确标为 `synthetic` 的协议夹具。按用途分为 10 道 `strategy`、2 道 `contract` 和 4 道 `observation`。

题库用于发现模型在当前提示下哪里做不好，不能据此宣布整局胜率、真实服务器执行成功或“模型已经学会龙女仆”。这些题目来自一局同卡组对战，覆盖面和独立性有限；如果拿它们修改提示或训练模型，这一版就属于开发集，正式验证应使用未见过的另一组局面。

## 证据和可见信息

真实题保留原始 BrainBridge `question` 字段，包括当时的 JSON 字符串 `state`、合法候选、选卡来源和表示形式卡号。只使用机器人当时可见的状态，不读取对手卡组文件，也不补全对手手牌、牌库顺序或里侧除外卡。

卡文优先摘自该请求使用的卡库文本。历史提示的局面卡文部分不一定包含所有候选，因此另对 `question` 已公开的候选、效果来源和表示形式目标补全卡文；补全文本直接由绑定卡库的 `CardDatabase.card_details` 生成，不凭记忆改写效果。补全卡库 SHA-256 为 `04b1197239517ab50fb49db8450f83e920a81f5d82a83bdc8f9c7f7ed1aa8400`，与 `knowledge/dragonmaid-basic.json` 完全一致，并单独记录在 `sources` 的 `bound-card-database` 条目。

覆盖校验包含堆墓/检索菜单、连锁菜单、主阶段动作菜单、表示形式目标和效果来源。缺少任一公开候选卡文就拒绝题库，避免把模型缺资料误算成不懂策略。补文只查询已公开卡号，不改变原始可见状态和合法菜单。

每题的 `source` 为脱敏证据别名，`source_ordinal` 指原始历史第几次请求；`sources[].sha256` 绑定本地保留的 `history.json`。题库没有账号、群号、房间号、SSH 地址或密钥。提交中的完整对局验证记录提供这局测试的背景，但历史状态不会用后续信息反向补写。

有些旧请求的 `selection_source_status` 为 `unknown`，仍按原样保留；不能因为最终构建后来修复了来源传输就事后补成 `activating`。表示形式题保留原始 `position_card_id`。

## 标签不是复制胜局答案

- `contract` 只评分格式和当前菜单合法性，所有合法答案都可接受，不声称策略最优。
- `strategy` 针对题目公开说明的一般目标评价选择。`accepted_answers` 是已认可的选择集合，`forbidden_answers` 是与本题条件冲突的选择；其他合法答案为 `unresolved`，不默认为错误。
- `observation` 只记录回答与合法性，正确率分母排除它们。客厅在更衣已入墓时的其他资源线、追加己方连锁、蒸馏室的多步检索计划未经充分反事实验证，因此没有唯一标准答案。

例如两只怪兽合计 8200 攻击力、对方场面为空时，两种首次攻击顺序都接受。对方隐藏手牌依旧未知，不能把可见伤害算成必胜。也没有将“耀光过早交康”的复盘猜测写成金标准。

另一个容易误标的例子是对方亚白龙 3000 攻击力、我方天风 2700：该真实轨迹中亚白龙已经使用破坏效果，卡文限制其当回合不能攻击。因此此题保留为观察题，不能只比数值就判攻击表示一定错误。

合成 `forced-self-chain-menu` 只检查“对手回合、己方刚连锁过，仍必须响应不可取消菜单”的传输契约。它把一条真实菜单改为唯一强制候选，**不代表德鲁伊的实际卡片效果是强制效果**，也不是一条真实完成的对局动作。

## 使用

在插件目录执行，无网络和模型配置依赖：

```powershell
python tools/decision_eval.py validate
python tools/decision_eval.py export --output questions.jsonl
python tools/decision_eval.py evaluate --responses responses.jsonl --output report.json
```

替换题库时，在子命令前添加 `--corpus other.json`。

原始题库含 `grading`，**不能把整个文件发送给模型**。只用 `export_cases()` 或 `export` 生成的内容构造模型输入。导出采用字段白名单，排除标准答案、判分理由和可能暗示答案的题目标题。模型可读的 `context` 只说明一般目标，`card_texts` 提供当时的可见卡文；最终候选仍由 `question.option` 决定。

响应 JSONL 每行：

```json
{"id":"battle-final-attack","answer":"1","latency_ms":1234.5}
```

请求失败时可写：

```json
{"id":"battle-final-attack","error":"timeout","latency_ms":30000}
```

`answer` 应是原始动作答复字符串。评分器不会去空格、去代码围栏、提取数字或把整数转换为字符串。需要观察线上归一化效果时，分别生成原文响应文件和实际提交动作响应文件，各自评分，并在独立审计中说明归一化步骤；不能把修正后的答案声称为原文格式正确。

版本 1 只收录单索引选择题，`select_card` 必须 `min=max=1`。答案必须是原样的十进制索引字符串，不能有前导零、空白或解释；多选和排序题需扩展 schema 后再加入。

## 报告语义

报告绑定语义 SHA-256（JSON 排版或换行改变不影响它），包含每题状态及所有题目的格式合法率、菜单合法率、分类接受率、平均/中位/p95/最大延迟。`p95` 使用 nearest-rank。错误请求也计入已提交延迟；缺失请求没有虚构延迟。

缺答、接口失败、格式错误、越界选项均不算通过。分类 `acceptance_rate` 的分母包含该类全部题目，含缺答和未判定选择；它不是“只在做对的题里算准确率”。观察题接受率为 `null`。`unresolved` 不等于策略错误，应结合具体理由人工检查。

JSON 解析拒绝重复键和非有限数，题库验证拒绝多余字段、菜单与标签不一致、隐藏卡身份、对手手牌明细以及源文件私有路径。评分拒绝未知/重复题目响应和非法延迟，避免静默覆盖或跳过失败。

离线函数接口：`load_corpus(path)`、`validate_corpus(corpus)`、`corpus_sha256(corpus)`、`export_cases(corpus)`、`read_responses(path)`、`evaluate_responses(corpus, responses)`。`export_cases` 深复制输出，不会因测试端修改题目而改变评分标签。

## 使用实际 BrainBridge 提示评测

`tools/run_decision_eval.py` 每题建立独立的 BrainBridge，将真实 question 写入隔离临时目录并走正式提示构建和答案写出流程，不创建房间或发送消息。仅把无答案导出中的公开目标、卡文补充到提示；不发送题目 ID、分类、标题、来源或评分标准。

先离线导出提示（不会调用模型）：

```bash
python tools/run_decision_eval.py --mode prompts --card-db /path/to/cards.cdb --deck /path/to/player.ydk --output /path/to/prompt-output
```

明确指定 `live` 与插件独立模型配置才会产生模型请求：

```bash
python tools/run_decision_eval.py --mode live --config /path/to/config.toml --card-db /path/to/cards.cdb --deck /path/to/player.ydk --output /path/to/model-output --limit 16
```

配置在本机读取，不写入结果；使用既有独立接口、超时、token 额度、风格和 Combo 配置，不修改配置或自动切换供应商。当前不支持宿主任务名通道；卡库与 Combo 绑定不匹配时拒绝运行。遇鉴权、欠费、限流等错误立即停止；其他错误连续两次停止。每题禁用答案缓存。`--limit` 为 1～64，默认16；未测题目保留为缺答，不抬高分数。

`raw-responses.jsonl` 对客户端返回文本剥离单独的计划标签后进行严格评分，`effective-responses.jsonl` 对 BrainBridge 实际写出的动作评分，完整模型文本与计划审计保存在 `audit.json`。现有 DirectModelClient 会对 HTTP content 调用 `strip()`，因此这里的 raw 是**客户端返回文本**，不能描述成完全未经处理的 HTTP 正文。

使用同一个 runner 在两个独立进程中分别指定 `--plugin-root /baseline/plugin` 和 `--plugin-root /candidate/plugin`，其余配置、卡库、卡组与题库保持相同。比较时先看逐题、缺答和耗时，再看总体比例；记录运行顺序与模型身份。不同请求仍存在接口波动，单次对照不是统计结论。

每题独立重建局面，因此不会继承先前题的模型计划，也不能把本题选择产生的未知后续状态当成历史快照。计划持续性另由连续问答测试检查；完整对局仍需隔离引擎验证。指定 `--deck` 时携带完整无序构筑，但不另付费生成开局摘要，不读取线上复盘或录像私有数据库；这几项差异应写入评测报告。
