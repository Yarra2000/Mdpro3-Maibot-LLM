# OCG 原版复刻与小蓝打牌联动

1.2.17 默认使用 [ocgbot-v2 0.2.10.6](https://github.com/fireinsect/nonebot-plugin-ocgbot-v2) 的原版 QQ 图片、文案和交互。参考提交 `634eeee319226fe409d35f77d6c5caa7c132ed1f`。无需运行 NoneBot；命令和模型工具共用 MaiBot 插件内的服务。

## 安装与资源

覆盖更新插件源码，保留现有 `clients/`、生产 `config.toml` 和宿主插件数据。沿用 Python 3.11+、`maibot-plugin-sdk==2.7.1`、Pillow 和对局插件依赖；饼图额外需要 `requirements-ocg-original.txt`。

使用宿主的 Python 运行以下脚本，将原版字体、全部卡运系列图片和绘图库缓存在数据目录。`--data-dir` 必须换成实际宿主目录。绘图库安装到独立目录，宿主现有依赖优先使用；容器重建后数据仍保留。

```sh
python plugins/mai-play-ygo-linux/tools/setup_ocg_original.py \
  --data-dir /MaiMBot/data/plugins/mai-play-ygo-linux
```

原版背景、consola 字体、禁限显示表和补充卡库在 `ocg_legacy/static/`；其余资源来自上游指定的字体和系列图仓库，按 `ocg_legacy/assets.json` 的 SHA256 校验。未预缓存时会按需下载字体和当日系列图，首次出图可能较慢。可用 `--skip-dependencies` 跳过绘图库安装。

```toml
[ocg]
enabled = true
legacy_qq = true
static_path = ""
use_web_pic = false
random_cd = 10
guess_cd = 20
guess_timeout = 30
```

缺少 `[ocg]` 的旧配置自动采用这些默认值，配置版本仍为 `1.9.0`。`static_path` 可指向原版 `static` 目录覆盖资源；留空采用上游默认资源。字体和系列图缓存位于数据目录 `ocgbot/legacy/`，绘图库位于 `ocgbot/python/`。

`use_web_pic=false` 与原版默认一致：使用原版 `pics/` 或数据目录 `card_pics/` 的整张卡图，缺图时按原版发送背景卡文图，猜卡提示缺图。需要按需从原 CDN 补齐整卡图时设为 `true`。不会将 MDPro3 方形立绘当作原版整卡图。

`legacy_qq=false` 可恢复 1.2.14 的简化文本模式。下文描述默认原版模式。

## 群内指令

接受带 `/` 和不带 `/` 的写法；查卡支持紧接卡名，例如 `查卡青眼白龙`。

| 指令 | 原版行为 |
| --- | --- |
| `help`、`ygo help`、`菜单`、`ocg帮助` | 原版帮助图片 |
| `查卡 <卡名/俗称/卡号> [页码]`、`ck ...` | 模糊检索，每页 5 张；原版卡文与排版 |
| 查卡后直接发 `1`～`5`、`上一页`、`下一页` | 选择卡片或翻页；其他语句结束当前查卡 |
| `查卡方式 1|2|3` | 原版图文、合并转发、整卡图模式；私聊固定方式 1 |
| `随机一卡`、`抽一张卡` | 随机抽卡，原版方式 3 与 CD 提示 |
| `今日卡运`、`今日牌运`、`今日游戏王` | 原版 800×800 卡运图、宜忌、系列图和 @；按 QQ 与北京时间日期计算 |
| `猜一张卡`、`游戏王猜卡` | 原版模糊/裁剪/字符画，3 次机会，默认 30 秒揭晓 |
| 猜卡中直接发卡名/卡号、`跳过` | 原版判定、提示和揭晓；按会话与发起玩家隔离 |
| `猜卡重置` | 原版重置回复 |
| `集换社查询 <关键词> [页码]`、`查卡价 ...` | 原版价格表背景与文案；也支持价格查询/查价格/查询价格 |
| `查询饼图`、`查饼图`、`饼图查询` | 原版背景、字体、配色与布局 |
| `抽卡功能 on|off`、`猜卡功能 on|off` | 当前会话管理开关 |
| `抽卡cd <秒>`、`猜卡cd <秒>` | 当前会话默认 CD；沿用原版按玩家记录最近触发时间 |
| `更新禁卡表` | 更新查卡显示的禁限标记，保留原版进度/成功回复；不会替换对局规则 |

管理员指令通过 NapCat 的只读 `adapter.napcat.group.get_group_member_info` 查询身份，允许群主、群管理员和宿主 `plugin.permission` 中的 `qq:用户号` 操作员。消息文本或模型参数不能声明自己是管理员；身份无法验证时不执行。

保留额外联动入口：`/卡组查卡 <卡组列表编号> [卡名/卡号]`、`/禁卡表 [卡名/卡号]`、`/卡池状态`、管理员 `/更新卡池`。卡组编号仍与小蓝 `/卡组列表`、`/固定卡组` 一致；已有开房、Combo、复盘和对局客户端继续使用原有数据。

`/禁卡表状态` 查看原版查卡禁限标记的自动更新结果；在猜卡或选卡过程中也可查看状态。

## 模型工具

`ygo_card_search(keyword,page=1,show_to_chat=false,read_image=false)` 默认静默返回资料；明确要求查卡、看图时用 `show_to_chat=true` 展示并识图，需要外观时可用 `read_image=true` 静默识图。`ygo_ocg` 的 `search/inspect` 同样支持 `show_to_chat`，已有资料优先复用。

| operation | 行为 |
| --- | --- |
| `search` | 静默查资料；明确要求展示时设 `show_to_chat=true`，准确匹配会展开单卡 |
| `random`、`daily`、`guess` | 原版随机一卡、卡运图、开始猜卡 |
| `answer` | `keyword` 是卡名/卡号或 `跳过` |
| `price`、`meta` | 原版价格表和饼图 |
| `banlist` | 查询实际对局使用的本机禁限规则 |
| `deck` | `deck_number` 指定当前卡组池公共编号，可选关键词筛卡 |

已发送展示的结果含 `notice_sent=true`；模型应避免再次改写原版文案或重复发送。猜卡开始不把答案返回模型。玩家与会话采用宿主注入的 `user_id`、`stream_id/session_id`，模型工具不提供管理开关或规则修改。原有 `ygo_card_image` 独立发卡图工具继续保留。

## 卡池自动更新

默认每 12 小时检查[百鸽批量接口](https://ygocdb.com/api)的 `cards.zip.md5`，变化时下载 `cards.zip`，校验包内 `cards.json`，生成只读 SQLite 快照。启动时也会检查；已有近期记录则按剩余间隔继续，失败最多一小时后重试。后台检查只写状态和日志。

```toml
[card_pool]
auto_update = true
interval_hours = 12
endpoint = "https://ygocdb.com/api/v0/"
timeout = 20
```

`/卡池状态` 或工具 `ygo_card_pool_status` 查看数量、版本、检查时间与失败原因。管理员 `/更新卡池`（别名 `/同步卡池`）立即检查，并发请求共用任务。

快照保存在数据目录 `ocgbot/card_pool/`，通过字段、数量和数据库完整性校验后原子发布。数量减少超过 10% 时拒绝切换；失败继续使用旧池，重启恢复最近成功版本。保留当前与上一版，旧版至少一天后清理。已经开始的猜卡保留原结果。

这里更新的是资料卡池，新卡进入查卡和随机玩法；实际对局仍需要匹配的客户端数据库、效果脚本与规则。更新不写客户端数据库或 DLL，不更改卡组池编号、房间和 Combo 绑定。

## 禁限标记自动更新

原版模式默认每 12 小时静默检查一次查卡接口的 `limits.json`，按其 `ja` 表更新“禁／限／准限”标记。首次启动约 5 秒后同步；已有检查记录时继续剩余间隔。失败保留旧表，按 5、10、20、40、60 分钟退避重试，后续最长每小时一次；重启不会清除失败记录。

```toml
[ocg]
banlist_auto_update = true
banlist_interval_hours = 12
```

来源沿用 `wiki.endpoint`。`/禁卡表状态` 查看自动更新开关、上游日期、最近检查与成功更新时间、下次检查及失败原因；管理员 `/更新禁卡表` 可立即同步，保留原版回复。手动与自动检查共用同一任务，手动完成后重新计算下次自动检查时间。禁限标记及状态完整校验后保存到数据目录 `ocgbot/ocgbot.sqlite3`，更新失败或卸载不会发布半张表。

这里同步的是查卡显示标记。`/禁卡表` 查询的对局 `Data/lflist.conf` 仍独立维护，公共服以服务端规则为准。关闭 OCG 或原版模式时不启动标记自动更新。

## 验证与来源

`ocg_legacy/provenance.json` 记录未经修改的原版函数和静态文件 SHA256，MIT 许可见 `ocg_legacy/LICENSE`。禁用的上游 AI 猜卡代码不作为可用功能移植。

```sh
python -m pytest plugins/mai-play-ygo-linux/tests -q --asyncio-mode=auto
```

测试覆盖原版卡文、消息段与合并转发结构、连续选择、直接猜卡、超时/重载清理、管理员校验和现有打牌回归。有完整资源时设置 `OCG_ORIGINAL_ASSETS` 指向缓存目录可运行图片测试，缺少资源时图片用例跳过。开发验收还用独立加载的上游源码，在相同资源、日期、数据和绘图库下逐像素比较帮助、查卡、卡运、价格、饼图和三种猜卡图。QQ 客户端压缩、客户端版本和外部接口可用性需要在实际环境观察；测试不向真实群发送消息。
