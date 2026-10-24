# 规则与复盘教训的嵌入检索（候选，默认关闭）

当前支持规则条目和已经通过场景核验的复盘教训。`BrainBridge` 将少量检索参考加入当前提示，LLM 仍从原有合法菜单决定动作。没有修改模型权重，没有将录像观察自动提升为可靠教训。

## 使用麦麦已有的嵌入模型

默认的 `provider = "maibot"` 通过宿主 SDK 的 `ctx.llm.embed(..., task_name="embedding")` 复用麦麦模型配置中的 `model_task_config.embedding` 任务。模型名、供应商、Base URL 和 API Key 均由宿主读取，不需要在打牌插件里再次填写或下载模型。它固定使用 `embedding` 任务，不把聊天模型当作嵌入模型；宿主未配置可用嵌入任务时会回退原有流程。

安装候选版本后，在插件管理「AI 与知识 → 规则与复盘教训检索」选择 `maibot`。完成隔离验证后再打开「启用规则与教训混合检索」。开关默认关闭，配置改动从下一局生效，正常开房即可使用，无需新增 QQ 指令。

宿主接口和独立 API 都可能产生嵌入调用费用：启用后的后台预热会提交公开规则文本；决策时会提交当前可见局面查询和通过适用条件过滤的教训文本。不会提交对手隐藏卡、聊天历史或原始对局日志。资料向量缓存复用，新查询、新资料或服务重建后仍可能调用接口。已经提交的请求可能在本步超时后继续完成并计费，迟到的检索结果不会用于当前或后续问题。

宿主模式的嵌入批次串行调用（最多 1 个并发）。后台规则预热单独使用最多 30 秒的总预算，不阻塞开房；正常查询或文档批次使用 `api_timeout_seconds`。宿主 RPC 超时或取消后不能确认远端已经停止，因此当前服务暂停后续嵌入请求并使用原有回退；关闭再开启检索或重启插件可重建服务。为避免宿主切换模型后混用旧向量，宿主资料与查询向量只保存在当前检索服务的内存中，不写入跨服务持久缓存；服务重建或插件重启后重新预热。返回模型名称或维度变化也会停用当前服务。独立 API 和本地模式可以使用下述持久缓存。

## 可选：独立嵌入 API

需要打牌插件使用不同的嵌入服务时，选择 `provider = "api"`，填写以下配置。此模式不需要 `requirements-retrieval.txt` 或本地模型文件。

```toml
[knowledge_retrieval]
enabled = false                       # 通过隔离验证后再开启
provider = "api"
api_base_url = "https://api.example.com/v1"
api_key = ""                          # 只在服务器配置页填写真实密钥
api_model = "your-embedding-model"     # 必须支持 /embeddings
api_timeout_seconds = 2.0
api_dimensions = 0                    # 使用供应商默认，不发送 dimensions 参数
model_revision = "registry"
timeout_ms = 400
```

Base URL 自动追加 `/embeddings`，也接受完整接口地址。这里只接受兼容该接口的文本嵌入模型；普通聊天模型 ID 不能直接使用。上述接口信息独立于出牌模型的 `llm.decision_api_*`，不会更改聊天或出牌模型配置。API Key 使用密码输入框，配置文件仍需排除在 Git 之外。

`api_dimensions` 仅在独立接口的模型支持自定义维度时填写正整数（最多 8192）；默认 0 不发送该参数。`api_timeout_seconds` 供宿主和独立 API 共用，控制一次查询或一轮文档批次的等待时间（0.1～10 秒，宿主后台预热除外）；`timeout_ms` 控制出牌步骤等待检索的时间（20～3000 毫秒）。默认 400 毫秒；若接口较慢可适当调高，但这会减少同一步留给出牌模型的时间，且仍受整个决策预算约束。

## 可选：本地模型

仅 `provider = "local"` 需要使用插件 Python 环境安装可选的 `requirements-retrieval.txt`（FastEmbed 0.9.0）。模型选用 `BAAI/bge-small-zh-v1.5`，官方 FastEmbed 注册表提供 Qdrant 的 ONNX 文件；模型文件不入 Git。

在维护时显式下载并验证模型，缓存目录应位于插件数据目录之外或其数据目录内，不能放入会触发代码热重载的源码目录：

```python
from fastembed import TextEmbedding
TextEmbedding(model_name="BAAI/bge-small-zh-v1.5",
              cache_dir="/MaiMBot/data/plugins/mai-play-ygo-linux/embedding-models",
              threads=2, providers=["CPUExecutionProvider"])
```

本地模式运行时强制 `local_files_only=True`，不会在开房或出牌时下载模型，`model_cache_dir` 只用于本地模式。所有来源都仅支持本规则包核验的 OCG 口径；不支持的规则集不提供规则或教训检索。

## 检索与回退

1. 从经过遮挡的当前快照、决策类型、选卡用途、发动来源卡文和当前菜单生成查询；不读取评分答案、对手隐藏卡或旧题选项编号。
2. 规则先匹配类型、阶段、用途及规则版本。教训沿用 `LessonStore.eligible_for_question`：已核验、置信度、卡组、构筑指纹、来源效果、用途、阶段、可见资源均需满足。
3. 中文词法检索和真实向量余弦检索通过 RRF 融合；尚未加入重排模型。最多引用 3 条，默认 1200 字，条文不能截去限定条件。
4. 嵌入与排序由有界工作线程调度，独立 API 和本地模式的 SQLite 向量缓存也在该线程访问；宿主嵌入通过 SDK 调用。默认最多等 400ms，计入现有决策预算。迟到结果丢弃，不用于后续问题；同一服务最多一个在途任务。
5. 接口未配置、不可用、返回异常或本地模型缺失时，规则可退回词法检索，教训使用原有场景流程；超时或忙碌时跳过本步新参考。不会根据检索分数直接改写动作。

不同来源的向量缓存分别隔离。本地模式绑定模型文件集摘要、FastEmbed 版本和查询前缀策略；独立 API 模式绑定接口、模型、维度与版本标识。修改规则文本或模型配置后，下次建立服务时使用新的缓存键。独立接口的供应商在相同模型名下替换版本时，应修改 `model_revision`，避免复用旧向量。独立 API 和本地模式的资料持久缓存位于插件数据目录 `retrieval-vectors.db`，查询有内存缓存。宿主模式只使用当前检索服务内的缓存，不跨服务复用向量。

每步 `.decisions.jsonl` 和历史记录保存 `knowledge_retrieval`：模式、回退原因、引用 ID、来源 URL、文本与查询摘要、分数和耗时。引用不代表规则条件已经成立或打法最优。

## 验证范围

2026-10-24 的宿主/API 接入验证：完整回归1365项通过、11项跳过。使用已安装SDK配合模拟宿主，以及本机模拟HTTP接口；未调用付费嵌入或出牌模型、未部署。只读检查确认宿主已配置嵌入任务，不代表真实接口连通性或牌技提升。详见[接入验证记录](verification/embedding-api-integration-2026-10-24.json)。

- `tools/evaluate_retrieval.py`：27 道独立编写的合成检索查询，比较词法与混合检索；用正式规则过滤和临时 SQLite 中的教训进行场景核验。查询、标签、资料分离。题集仅为开发评测，不能当作整局胜率。
- `tools/run_decision_eval.py --retrieval hybrid --model-cache PATH --mode prompts`：使用真实 `BrainBridge` 离线捕获带检索的提示。
- `tools/run_prompt_ab.py`：对冻结提示做三组对照，区分线上版本、候选关闭检索、候选开启检索。默认仅校验；真实调用须显式 `--mode live`，最多 96 次且不重试。
- 现有 16 道决策题不带生产教训数据库，因此该对照只验证规则检索的决策影响；不能据此宣称真实复盘教训已经提升牌技。

上线门槛与实际结果保存在 `knowledge/verification/`，未达到门槛不部署。检索指标改善和决策改善分别记录。

2026-10-24 本地 BGE 版本结果：合成检索首条命中从21/27提高到23/27，前三条命中均为26/27；当时1230项回归通过、11项跳过。经授权的96次真实出牌模型调用中，线上版两轮策略题14/20、候选关闭检索13/20、候选开启检索13/20。全部回答合法、无接口错误，未达到提升门槛，因此保持默认关闭且没有部署。上述结果只属于本地 BGE 配置，不能用于宣称宿主或独立 API 嵌入已经提升牌技；更换来源或模型后需另做检索及决策对照。详见[离线证据](verification/rule-retrieval-offline-2026-10-24.json)和[真实模型对照](verification/rule-retrieval-live-ab-2026-10-24.json)。

模型与检索实现资料：[BGE 模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5)、[FastEmbed 支持列表](https://qdrant.github.io/fastembed/examples/Supported_Models/)。规则来源见 [RULES.md](RULES.md)。
