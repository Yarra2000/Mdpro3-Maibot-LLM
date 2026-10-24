"""麦麦插件管理的展示配置；保留原有配置键、默认值和运行时校验。"""
from __future__ import annotations

from copy import deepcopy
from typing import Any


_SECTIONS = {
    "daily_practice": ("空闲电脑练习", "供日常 Agent 调用，与电脑对手练习；不发群消息，真人开房时自动让出对局名额。"),
    "plugin": ("开始使用", "QQ群发送 /打牌帮助 查看指令，/卡组列表 查看卡组编号。所有群合计只能开一局，创建、等人和收尾也占用名额。"),
    "remote": ("公共服务器连接", "启用后，群友连接下方服务器并输入群里公布的房间密码。本地模式的连接地址和端口不参与连接。"),
    "duel": ("对局、AI 开关与群聊", "先设置等待时间和 AI 开关，再调整播报与聊天记忆。模型任务和超时在「AI 与知识」页设置。"),
    "llm": ("模型接口与等待时间", "出牌可启用独立接口，单独填写 Base URL、API Key 和模型名；关闭时使用麦麦任务。预览与预热跟随出牌接口，总结、复盘和训练仍使用下方宿主任务。"),
    "combo_knowledge": ("Combo 路线参考", "将本地 JSON 路线作为决策参考。只在卡库和卡文指纹匹配时加载，不直接发送游戏动作。"),
    "knowledge_retrieval": ("规则与复盘教训检索", "用嵌入和关键词查找相关规则与已核验教训。默认关闭；默认复用麦麦已配置的嵌入模型，也可选独立 API 或本地模型。配置改动从下一局生效。"),
    "replay_learning": ("QQ群录像学习", "群文件导入录像，管理员选择一局中的参考方。观察案例只在本会话提供条件匹配参考，不等同于经过验证的Combo或模型训练。"),
    "webui": ("插件自带的卡组管理面板", "独立于麦麦插件管理，用于查看卡组、对局和训练记录。更改监听地址或端口后，请使用新地址访问。"),
    "wiki": ("查卡与卡图", "配置在线查卡服务。本地卡图优先，缺图时再使用在线资源。"),
    "ocg": ("OCG 卡查与小游戏", "群内发送 /ocg帮助 查看功能。共用对局卡库与卡组池；个人卡运按北京时间计算。"),
    "card_pool": ("卡池自动更新", "自动同步新卡资料，用于查卡、抽卡、卡运与猜卡。更新快照保存在宿主数据目录；新卡对局需客户端配套脚本。"),
    "paths": ("高级：客户端、卡库与卡图", "相对路径以服务器中的插件安装目录为基准。Docker 中填写容器可见的 Linux 路径，已有部署通常无需修改。"),
    "training": ("高级：训练实验", "准备好 WindBot 源码与编译环境后再启用。关闭时仍可查看历史记录，日常开房不受影响。"),
}

# 宿主实际显示 hint；只写 description 会让填写说明在可视化页面消失。
# 元组依次为：中文名称、填写说明、可选的控件展示属性。
_FIELDS = {
    "daily_practice": {
        "enabled": ("允许空闲电脑练习", "允许日常 Agent 发起电脑练习，仍受每日局数和单局时长限制。"),
        "max_games_per_day": ("每日最多局数", "北京时间每日最多发起几局；失败和中断也计入。", {"min": 1, "max": 12}),
        "max_duration_seconds": ("单局最长时间（秒）", "达到时限后结束练习并清理进程。", {"min": 60, "max": 1800}),
    },
    "card_pool": {
        "auto_update": ("自动更新卡池", "启动后在后台检查新卡，默认每 12 小时一次；失败保留旧卡池。"),
        "interval_hours": ("检查间隔（小时）", "上游校验值变化时才下载完整卡池；范围 1～168 小时。", {"min": 1, "max": 168}),
        "endpoint": ("卡池数据源", "百鸽兼容 API 根地址，须提供 cards.zip 和 cards.zip.md5；仅允许公开 HTTPS。"),
        "timeout": ("请求超时（秒）", "单次校验值或压缩包请求的等待上限。", {"min": 5, "max": 120}),
    },
    "ocg": {
        "legacy_qq": ("使用原版 QQ 样式", "保留上游默认文案、背景图、卡运图片、合并转发及直接回复交互。"),
        "static_path": ("自定义原版资源目录", "留空使用上游默认资源；也可填写含 fonts、images、decks、pics、cdb 子目录的 static 路径。"),
        "use_web_pic": ("缺图时下载整卡图", "与原版 USE_WEB_PIC 相同，默认关闭；开启后缺少本地整卡图时从原 CDN 补齐。"),
        "enabled": ("启用 OCG 功能", "启用卡查、抽卡、卡运、猜卡、卡价与萌卡统计；命令和工具共用此开关。"),
        "random_cd": ("抽卡冷却（秒）", "同一玩家在当前会话的默认冷却，可用管理员命令单独设置。", {"min": 0, "max": 86400}),
        "guess_cd": ("猜卡冷却（秒）", "同一玩家在当前会话开始下一轮猜卡的默认冷却。", {"min": 0, "max": 86400}),
        "guess_timeout": ("猜卡时限（秒）", "到时自动揭晓答案；卸载和更改配置时清理未完成轮次。", {"min": 10, "max": 1800}),
        "price_endpoint": ("卡价查询接口", "集换社兼容的 HTTPS 地址，不带查询参数；服务不可用时会提示失败。"),
        "meta_endpoint": ("萌卡统计接口", "萌卡兼容的 HTTPS 地址，不带查询参数；显示接口的样本和更新时间。"),
    },
    "plugin": {
        "enabled": ("启用打牌插件", "启用群内打牌、查卡指令和插件管理面板。"),
    },
    "remote": {
        "enabled": ("使用公共服务器", "开启连接公共服；关闭使用服务器上的本地对局内核开房。"),
        "host": ("公共服地址", "填写域名或 IP，不带 http://、端口或路径。", {"placeholder": "例如 mygo.superpre.pro"}),
        "port": ("公共服端口", "与玩家客户端选择的服务器端口一致。", {"min": 1, "max": 65535}),
        "password": ("固定房间密码（可留空）", "留空时每局生成随机密码，随房间信息发到群里。", {"ui_type": "password", "placeholder": "留空：每局随机"}),
        "filter_banlist": ("开局前整理卡组", "按本机禁限表剔禁卡、截断限量并补足主卡组；公共服仍以自己的检查结果为准。"),
        "windbot_executable": ("公共服 WindBot 程序", "使用协议 0x1362 的补丁版；需要 LLM 时须保留 MaiBotBrain 补丁。", {"placeholder": "clients/windbot-0x1362/WindBot"}),
        "windbot_dir": ("公共服 WindBot 工作目录", "上方程序对应的运行目录，包含卡库、Decks 和 Dialogs。", {"placeholder": "clients/windbot-0x1362"}),
    },
    "duel": {
        "bot_name": ("游戏内昵称", "机器人在对局中的名字；群内 /对局名 设置的名字优先。"),
        "join_timeout_seconds": ("等待玩家加入（秒）", "从开房开始计算，超过此时间仍未开局就自动关闭房间。", {"min": 1}),
        "max_duration_seconds": ("单局最长时间（秒）", "从房间启动开始计算，达到上限后结束房间并释放对局名额。", {"min": 1}),
        "brain_idle_choice": ("让 LLM 全权出牌", "让模型从合法动作中选择召唤、发动、战斗等步骤；每步可能调用模型，超时由脚本接手。"),
        "brain_negate_gate": ("让 LLM 选择连锁响应", "从可连锁的效果中决定发动哪一个，或本次不发动。"),
        "brain_enabled": ("让 LLM 选择无效目标", "脚本准备发动无效效果时，让模型参与选择目标；关闭后使用脚本判据。"),
        "announce_result": ("在群里发送对局结果", "结束后向发起对局的群发送结果和过程摘要。"),
        "summarize_with_ai": ("用 AI 润色结果播报", "启用结果播报时生效；模型失败或超时会发送原始摘要。"),
        "inject_to_planner": ("让聊天记住本局摘要", "赛后把对局摘要写入当前聊天上下文，供后续聊天引用；不会保存逐步操作的完整记忆。"),
        "review_after_duel": ("赛后复盘并保存教训", "正常结束且有 LLM 决策记录时调用复盘任务，尝试把教训写入知识库；失败不影响结果播报。"),
        "open_message": ("开房公告模板", "保留 {hint} 可包含完整连接指引。也可用 {host}、{port}、{password}、{bot_name}、{mode}、{platform}、{server}；字面花括号写成 {{ 和 }}。", {"ui_type": "textarea", "rows": 4, "placeholder": "【游戏王】房间开好了\n{hint}"}),
        "summary_prompt": ("结果润色提示词（可留空）", "留空使用内置提示。可用 {self_name}、{report}、{verdict}、{winner}、{turns}；模型只负责润色，胜负以记录为准。", {"ui_type": "textarea", "rows": 5, "placeholder": "留空：使用内置的简短播报提示词"}),
        "taunt_enabled": ("启用局内调侃", "对局进行中按下方概率发送台词，等待玩家加入时不发送。"),
        "taunt_chance_per_second": ("局内调侃频率", "每秒触发概率：0 为不发送，0.03 约每 33 秒一句；启用调侃后生效。", {"min": 0, "max": 1, "step": 0.01}),
        "taunt_lines": ("自定义调侃台词", "每条填写一句；列表留空使用内置台词。", {"placeholder": "输入一句游戏内台词"}),
        "public_host": ("本地模式：玩家连接地址", "只在关闭公共服模式时使用。Docker 部署填写玩家可访问的宿主机地址。", {"placeholder": "例如服务器公网域名"}),
        "public_port": ("本地模式：对外端口", "0 表示与监听端口相同；有端口映射时填写外部端口。公共服模式忽略此项。", {"min": 0, "max": 65535}),
        "listen_port": ("本地模式：监听端口", "0 表示随机端口；Docker 映射端口时设置固定值。公共服模式忽略此项。", {"min": 0, "max": 65535}),
    },
    "llm": {
        "decision_api_enabled": ("出牌使用独立模型接口", "开启后，每步出牌、开局卡组预览与预热直连接口；不经过麦麦的 utils 模型池。需兼容 Chat Completions。失败由脚本接手。"),
        "decision_api_base_url": ("独立接口：Base URL", "填写供应商的 API 基础地址，通常以 /v1 结尾；自动追加 /chat/completions，也接受完整接口地址。", {"placeholder": "https://api.example.com/v1"}),
        "decision_api_key": ("独立接口：API Key", "填写供应商密钥，保存在服务器配置中。无鉴权的本地接口可留空；不要提交到 Git。", {"ui_type": "password", "placeholder": "输入 API Key"}),
        "decision_api_model": ("独立接口：模型名", "填写供应商提供的准确模型 ID；这里填模型名，下方「出牌模型任务」才填 utils 等宿主任务名。", {"placeholder": "供应商的模型 ID"}),
        "decision_api_extra_body": ("独立接口：额外请求参数（JSON）", "可留 {}；按供应商文档填写，例如关闭思考的参数。不能覆盖消息、模型、流式开关、温度与输出额度。", {"ui_type": "textarea", "rows": 4, "placeholder": "{}"}),
        "decision_model": ("出牌模型任务", "关闭独立接口时生效。填宿主任务名，如 utils；留空也使用 utils。不要填 qwen3-30b 等模型条目名称。建议选择响应快、少思考的模型。", {"placeholder": "留空：utils"}),
        "decision_timeout_ms": ("每步决策等待上限（毫秒）", "4000 = 4 秒，8000 = 8 秒。Python 预留 400 毫秒交回答案；超时使用脚本。调大不能消除接口 429 限流。", {"min": 500, "step": 500}),
        "decision_style": ("决策风格", "conservative／保守：倾向保留资源；normal／平常：按收益取舍；aggressive／激进：更积极响应。只调整提示词。"),
        "deck_preview_enabled": ("开局前阅读完整卡组", "开房前阅读本局主卡组、额外与副卡组及卡文，生成打法提要；每局增加一次模型调用。"),
        "deck_preview_timeout_seconds": ("卡组预览等待上限（秒）", "默认 20 秒，最多 25 秒。失败仍保留完整卡表，继续开房。", {"step": 0.5}),
        "summary_model": ("结果润色模型任务", "用于群内结果播报；填宿主任务名，留空使用 utils。", {"placeholder": "留空：utils"}),
        "summary_timeout_ms": ("结果润色等待上限（毫秒）", "60000 = 60 秒；超时使用原始摘要。宿主或接口可能提前超时。", {"min": 1, "step": 1000}),
        "review_model": ("赛后复盘模型任务", "用于分析本局操作与生成教训；填宿主任务名，留空使用 utils。", {"placeholder": "留空：utils"}),
        "review_timeout_ms": ("赛后复盘等待上限（毫秒）", "25000 = 25 秒。超时放弃本次分析；仍受宿主调用时限约束。", {"min": 1, "step": 1000}),
        "training_model": ("训练专用：写作模型任务", "启用训练实验后使用；填宿主任务名，留空使用 utils。", {"placeholder": "留空：utils"}),
        "training_timeout_ms": ("训练专用：等待上限（毫秒）", "单次训练调用的等待上限；25000 = 25 秒，仍受宿主调用时限约束。", {"min": 1, "step": 1000}),
        "training_script_max_tokens": ("训练专用：每批脚本输出额度", "每次调用生成一批脚本的 token 上限，不是整份脚本长度；输出越长耗时越多。", {"min": 1}),
        "search_model": ("训练专用：检索模型任务", "可选的宿主任务名，该任务须具备检索能力；留空不进行联网检索。", {"placeholder": "留空：不联网检索"}),
        "search_rounds": ("训练专用：最多检索轮数", "填写检索任务后生效；0 为单次资料请求，正数为最多使用工具检索的轮数。", {"min": 0}),
    },
    "combo_knowledge": {
        "enabled": ("启用本地 Combo 路线", "读取 knowledge/ 中的 JSON；指纹不匹配时跳过。更换卡库后应先重新验证路线。"),
        "track_routes": ("跟踪 Combo 路线进度", "根据实时局面跟踪资源检查点，匹配当前合法候选并记录受阻分支。进度提示另占最多1800字符，不替代完整局面；LLM保留最终选择。关闭后仅提供原有文字参考。"),
        "max_recipes": ("每步最多参考路线数", "运行时采用 1～3 条，过多会增加模型输入长度。", {"min": 1, "max": 3}),
        "max_context_chars": ("路线参考字数预算", "每步注入资料的字符上限，运行时限制为 512～4000。", {"min": 512, "max": 4000, "step": 100}),
    },
    "knowledge_retrieval": {
        "enabled": ("启用规则与教训混合检索", "先配置嵌入来源；后台预热不阻塞开房。API 模式会发送公开规则、符合条件的教训和当前可见局面查询，预热与查询可能计费，向量会缓存。失败或超时保留原有教训检索，不替模型选择动作。"),
        "provider": ("嵌入来源", "maibot：复用麦麦 embedding 任务的嵌入模型配置，无需再填密钥；api：使用下方独立的兼容 /embeddings 接口；local：使用已安装的本地 BGE 模型。"),
        "api_base_url": ("嵌入 API：Base URL", "API 模式填写供应商基础地址，通常以 /v1 结尾；自动追加 /embeddings，也接受完整接口地址。与出牌接口分别配置。", {"placeholder": "https://api.example.com/v1"}),
        "api_key": ("嵌入 API：API Key", "填写嵌入供应商密钥，独立于出牌模型，保存在服务器配置中；无鉴权接口可留空。不要发到群聊或提交 Git。", {"ui_type": "password", "placeholder": "输入嵌入 API Key"}),
        "api_model": ("嵌入 API：模型名", "必须填写支持 /embeddings 的嵌入模型 ID；普通聊天模型不能用于向量检索。", {"placeholder": "供应商的嵌入模型 ID"}),
        "api_timeout_seconds": ("在线嵌入：请求超时（秒）", "maibot 和 api 模式共用；一次查询或文档批次等待 0.1～10 秒，默认 2 秒。宿主后台预热单独最多 30 秒。出牌时还受下方检索等待上限和每步总决策预算约束。", {"min": 0.1, "max": 10, "step": 0.1}),
        "api_dimensions": ("嵌入 API：输出维度", "默认 0：使用供应商默认，不发送 dimensions 参数。仅当模型明确支持自定义维度时填写正整数，最多 8192。", {"min": 0, "max": 8192}),
        "model_cache_dir": ("本地模式：模型缓存目录", "仅 local 模式使用。留空取插件数据目录中的 embedding-models。Docker 填容器可读路径；只读取已安装模型，不会自动联网下载。", {"placeholder": "留空：使用数据目录 embedding-models"}),
        "model_revision": ("嵌入模型版本标识", "用于 api 和 local 模式，默认 registry；替换本地模型或供应商同名模型更新后，更改此标识以隔离旧向量。maibot 模式只在当前服务内缓存。"),
        "ruleset": ("适用规则集", "当前仅支持 ocg。TCG、Rush Duel 或自定义房间请关闭此功能，避免套用不同规则。"),
        "top_k": ("每步最多参考条数", "规则和已核验复盘教训合计最多 1～4 条，默认 3 条。", {"min": 1, "max": 4}),
        "max_context_chars": ("检索参考字数预算", "每步最多加入 200～2000 字符，默认 1200；完整保留每条资料的条件和例外。", {"min": 200, "max": 2000, "step": 100}),
        "timeout_ms": ("每步检索等待上限（毫秒）", "默认 400，范围 20～3000；API 较慢时可调高，但会占用每步总决策时间。迟到结果丢弃，不复用上一局面结果；超时继续原有教训检索。", {"min": 20, "max": 3000, "step": 20}),
    },
    "replay_learning": {
        "enabled": ("接收QQ录像", "支持 .yrp3d / .yrp / .yrp2，单文件最多20MB。已安装独立内核时可重放已验证的YGOMobile应答式录像；不支持的版本仍需兼容适配。"),
        "use_examples": ("对局时参考已启用案例", "仅检索本会话由管理员启用、卡文指纹与当前候选条件匹配的案例，每步最多2条。随时关闭后续参考。"),
        "max_files": ("最多收录文件数", "达到上限后拒绝新文件；管理员可在原会话发送 /删除录像 编号 释放容量。", {"min": 1, "max": 1000}),
        "max_storage_mb": ("录像原件总容量（MB）", "默认512MB；同一会话重复上传不重复收录。案例数据库另占少量空间。", {"min": 20, "max": 4096}),
        "yrp_enabled": ("重放YGOMobile录像", "支持已验证的0x1362 YRP2。独立进程最多16秒，只使用原始应答；不同步或脚本报错不生成案例。"),
        "yrp_engine_dir": ("录像重放内核目录", "默认clients/replay-core，需包含独立内核、卡库、脚本与SHA256清单。不会替换本地开房或公共服WindBot。"),
    },
    "webui": {
        "enabled": ("启动卡组管理面板", "随插件启动独立面板，关闭后群内打牌指令仍可使用。"),
        "host": ("面板监听地址", "127.0.0.1 仅本机访问；Docker 中指容器本机。远程管理可用 SSH 转发。", {"placeholder": "127.0.0.1"}),
        "port": ("面板监听端口", "与游戏房间端口不同；端口被占用会导致面板启动失败。", {"min": 1, "max": 65535}),
        "api_key": ("面板登录密钥（可留空）", "留空按环境变量 YGO_WEBUI_KEY → 自动生成的顺序取值；生成的密钥保存在插件数据目录 webui_key.txt。", {"ui_type": "password", "placeholder": "留空：沿用环境变量或自动生成的密钥"}),
    },
    "wiki": {
        "endpoint": ("查卡接口地址", "使用兼容 ygocdb 的接口，地址末尾保留斜杠。", {"placeholder": "https://ygocdb.com/api/v0/"}),
        "timeout": ("查卡与下载图片超时（秒）", "请求在线卡牌资料和卡图的等待上限。", {"min": 1}),
    },
    "paths": {
        "cards_cdb": ("卡牌数据库", "卡名、卡文与卡组预览使用的 cards.cdb；留空取本地内核目录中的同名文件。", {"placeholder": "clients/ygopro/cards.cdb"}),
        "card_art_dir": ("优先卡图目录", "查房绘图和发卡图时优先读取这里的图片。", {"placeholder": "clients/art/Art"}),
        "card_art_fallback_dir": ("备用卡图目录", "优先目录找不到图片时继续查找这里。", {"placeholder": "clients/art/Closeup"}),
        "ygopro_executable": ("本地内核启动程序", "仅在本地开房时使用；Linux 包通常用 Python 启动器加载对局内核。", {"placeholder": "clients/ygopro/server_launcher.py"}),
        "ygopro_dir": ("本地内核工作目录", "包含卡库、禁限表与脚本；公共服模式仍可能读取这里的禁限表。", {"placeholder": "clients/ygopro"}),
        "windbot_executable": ("本地模式 WindBot 程序", "协议 0x1361；公共服使用「公共服务器连接」中的 0x1362 客户端。", {"placeholder": "clients/windbot/WindBot"}),
        "windbot_dir": ("本地模式 WindBot 工作目录", "与本地模式程序配套，包含卡库、卡组与台词资源。", {"placeholder": "clients/windbot"}),
        "windbot_src_dir": ("训练用 WindBot 源码目录", "编译自定义脚本时使用，应包含 WindBot.csproj；普通打牌可留空。", {"placeholder": "留空：不编译自定义脚本"}),
    },
    "training": {
        "enabled": ("启用训练实验", "需要源码和编译环境；生成执行器和互打消耗额外资源。"),
        "workspace": ("训练数据目录", "留空使用插件数据目录下的 train/，保存训练历史、日志和结果。", {"placeholder": "留空：使用默认训练目录"}),
        "max_duels_per_run": ("单次训练局数上限", "每次任务最多运行多少局，运行时上限 200；此值不代表统计结果已经可靠。", {"min": 1, "max": 200}),
    },
}


def improve_config_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """整理 SDK 展示 Schema，所有原始字段和读写路径保持不变。"""
    result = deepcopy(schema)
    sections = result["sections"]
    for index, (name, (title, description)) in enumerate(_SECTIONS.items()):
        section = sections[name]
        section.update(title=title, description=description, order=index,
                       collapsed=name in {"paths", "training"})
        for order, (field_name, presentation) in enumerate(_FIELDS[name].items()):
            label, hint, *extra = presentation
            field = section["fields"][field_name]
            field.update(label=label, hint=hint, description=hint, hidden=False, order=order)
            if extra:
                field.update(extra[0])
    sections["plugin"]["fields"]["config_version"].update(hidden=True, disabled=True)
    # 保留中英文旧值，不收紧配置模型对历史配置的兼容性。
    sections["llm"]["fields"]["decision_style"].update(
        ui_type="select", choices=["conservative", "normal", "aggressive", "保守", "平常", "激进"])
    sections["knowledge_retrieval"]["fields"]["ruleset"].update(ui_type="select", choices=["ocg"])
    sections["knowledge_retrieval"]["fields"]["provider"].update(ui_type="select", choices=["maibot", "api", "local"])
    result["layout"] = {"type": "tabs", "tabs": [
        {"id": "play", "title": "开房与群聊", "sections": ["plugin", "remote", "duel", "daily_practice"], "order": 0},
        {"id": "ai", "title": "AI 与知识", "sections": ["llm", "combo_knowledge", "knowledge_retrieval", "replay_learning"], "order": 1},
        {"id": "manage", "title": "面板与查卡", "sections": ["webui", "wiki", "ocg", "card_pool"], "order": 2},
        {"id": "advanced", "title": "高级设置", "sections": ["paths", "training"], "order": 3},
    ]}
    return result
