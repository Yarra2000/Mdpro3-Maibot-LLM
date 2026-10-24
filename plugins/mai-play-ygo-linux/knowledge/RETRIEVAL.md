# 规则与复盘教训的本地检索（候选，默认关闭）

当前支持规则条目和已经通过场景核验的复盘教训。`BrainBridge` 将少量检索参考加入当前提示，LLM 仍从原有合法菜单决定动作。没有修改模型权重，没有将录像观察自动提升为可靠教训。

## 启用前准备

使用插件 Python 环境安装可选的 `requirements-retrieval.txt`（FastEmbed 0.9.0）。模型选用 `BAAI/bge-small-zh-v1.5`，官方 FastEmbed 注册表提供 Qdrant 的 ONNX 文件；模型文件不入 Git。

在维护时显式下载并验证模型，缓存目录应位于插件数据目录之外或其数据目录内，不能放入会触发代码热重载的源码目录：

```python
from fastembed import TextEmbedding
TextEmbedding(model_name="BAAI/bge-small-zh-v1.5",
              cache_dir="/MaiMBot/data/plugins/mai-play-ygo-linux/embedding-models",
              threads=2, providers=["CPUExecutionProvider"])
```

运行时强制 `local_files_only=True`，不会在开房或出牌时下载模型。配置页「AI 与知识 → 规则与复盘检索」可设置开关、本地模型缓存目录、版本标记、规则口径、条数、字符预算和等待上限。默认关闭；本机或隔离环境通过检索、决策和回归检查后才应打开。仅支持本规则包核验的 OCG 口径；不支持的规则集不提供规则或教训检索。

## 检索与回退

1. 从经过遮挡的当前快照、决策类型、选卡用途、发动来源卡文和当前菜单生成查询；不读取评分答案、对手隐藏卡或旧题选项编号。
2. 规则先匹配类型、阶段、用途及规则版本。教训沿用 `LessonStore.eligible_for_question`：已核验、置信度、卡组、构筑指纹、来源效果、用途、阶段、可见资源均需满足。
3. 中文词法检索和真实向量余弦检索通过 RRF 融合；尚未加入重排模型。最多引用 3 条，默认 1200 字，条文不能截去限定条件。
4. 嵌入、SQLite 向量缓存和计算在有界工作线程运行。默认最多等 400ms，计入现有决策预算。迟到结果丢弃，不用于后续问题；同一服务最多一个在途任务。
5. 模型缺失或损坏时规则可退回词法检索，教训使用原有场景流程；超时或忙碌时跳过本步新参考。不会根据检索分数直接改写动作。

模型文件集摘要、FastEmbed 版本、查询前缀策略及文本摘要共同隔离向量缓存。修改规则文本或替换模型后，下次建立服务时使用新缓存键。资料向量可以预热，查询有内存缓存。缓存位于插件数据目录 `retrieval-vectors.db`。

每步 `.decisions.jsonl` 和历史记录保存 `knowledge_retrieval`：模式、回退原因、引用 ID、来源 URL、文本与查询摘要、分数和耗时。引用不代表规则条件已经成立或打法最优。

## 验证范围

- `tools/evaluate_retrieval.py`：27 道独立编写的合成检索查询，比较词法与混合检索；用正式规则过滤和临时 SQLite 中的教训进行场景核验。查询、标签、资料分离。题集仅为开发评测，不能当作整局胜率。
- `tools/run_decision_eval.py --retrieval hybrid --model-cache PATH --mode prompts`：使用真实 `BrainBridge` 离线捕获带检索的提示。
- `tools/run_prompt_ab.py`：对冻结提示做三组对照，区分线上版本、候选关闭检索、候选开启检索。默认仅校验；真实调用须显式 `--mode live`，最多 96 次且不重试。
- 现有 16 道决策题不带生产教训数据库，因此该对照只验证规则检索的决策影响；不能据此宣称真实复盘教训已经提升牌技。

上线门槛与实际结果保存在 `knowledge/verification/`，未达到门槛不部署。检索指标改善和决策改善分别记录。

2026-10-24 结果：合成检索首条命中从21/27提高到23/27，前三条命中均为26/27；1230项回归通过、11项跳过。经授权的96次真实模型调用中，线上版两轮策略题14/20、候选关闭检索13/20、候选开启检索13/20。全部回答合法、无接口错误，未达到提升门槛，因此保持默认关闭且没有部署。详见[离线证据](verification/rule-retrieval-offline-2026-10-24.json)和[真实模型对照](verification/rule-retrieval-live-ab-2026-10-24.json)。

模型与检索实现资料：[BGE 模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5)、[FastEmbed 支持列表](https://qdrant.github.io/fastembed/examples/Supported_Models/)。规则来源见 [RULES.md](RULES.md)。
