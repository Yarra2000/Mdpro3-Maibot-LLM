# 规则资料与适用范围

`rules/core-v1.json` 提供 22 条简短中文规则转述，用于检索后辅助理解当前问题。它没有比赛题的答案、动作编号或“总是发动”等策略标签，不是完整规则书，也不代替卡片裁定。相似度只能排序已经符合条件的资料，不能把不可执行的动作变成合法动作。

## 来源

- [OCG 官方规则书（2020 年 4 月 1 日修订）](https://www.yugioh-card.com/japan/howto/data/rulebook_masterrule20200401_ver1.0.pdf)：表示变更、战斗、通常召唤、融合、效果类型与连锁等。条目记录的是册页号；该 PDF 每页通常包含两个册页。
- [官方规则修订](https://www.yugioh-card.com/japan/revision/)：2020 年“诱发前离开发动区域”的规则。
- [同时诱发效果组链顺序 Q&A](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?fid=24174&ope=5&request_locale=ja)：区分必发、公开区域选发及非公开区域等后续响应，不能照搬所有诱发都自由自排的简化说法。
- 其他官方卡片 Q&A 直接记录在对应条目的 `source_url` 与 `source_section` 中。

本次核验日期为 2026-10-24。书中规则与卡片最新文本、专门裁定存在差异时，需要按适用版本复核；本包只供标准 OCG 使用，不自动适用于 TCG、Rush Duel、旧规则或自定义房间。运行时不访问网站，不自动下载规则更新。

## 数据和过滤

每条含 `id`、`title`、`text`、`source_url`、`source_section`、`ruleset`、`revision`、`kinds`、`phases`、`tags`。可选 `hints` 限定选卡用途，可选 `source_card_ids` 限定正在发动或处理的效果来源卡。

`duel.rule_knowledge.load_rule_documents(path, ruleset="ocg")` 校验本地文件，返回 `RetrievalDocument(id, text, metadata)`。`eligible_rules(documents, question, ruleset="ocg")` 在关键词或向量排序之前执行过滤：

- `kind` 必须精确匹配；缺失或未知值不当成通配符。
- 非空 `phases` 必须匹配明确的协议阶段号。若同时提供快照和兼容字段，冲突或无效快照不能满足阶段条件。`my_phase` 是己方回合标志，不当作阶段号。
- `hints` 必须精确匹配。例如融合素材条目只接受 `hint=511`，不会因候选文本出现“融合”就自动使用。
- `source_card_ids` 必须匹配协议中具有 `resolving` 或完整 `activating` 来源信息的卡号；手牌、候选或场上有同名卡不能满足来源限制。
- 不同规则集不能互用。默认参数 `ocg` 是调用方配置，不是从卡名猜测规则集。

空 `phases` 表示该规则本身跨阶段成立，不代表规则描述中的所有条件已经满足。例如“守备通常不能攻击”仍要核对卡片的例外效果；“正规出场后才能苏生”不能证明某只怪兽曾正规出场。引擎给出的当前合法候选及真实卡文始终是动作选择依据。

## 修改与验证

新增资料应保持短小，记录能直接支持结论的官方页面和精确章节，明确例外；卡片专属裁定必须加来源卡限制，不凭卡名相似套用。修改规则版本或文本后重新生成文档向量缓存。不要把未经核验的 QQ 录像操作、模型自己的解释或用户上传文字自动升级为官方规则。

测试覆盖阶段和用途冲突、未知状态、严格效果来源、规则集隔离、官方来源验证及损坏文件。检索评测与对战决策评测是两项不同验收：找到对的规则不能单独证明模型打得更好。
