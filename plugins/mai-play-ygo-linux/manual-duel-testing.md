# 人工模型测试邮箱

`tools/manual_duel_mailbox.py` 读取隔离对局的本地或挂载 `output` 目录，输出完整提示并提交人工答案。它不创建房间，不连接 SSH，也不调用配置中的模型。每局使用独立目录。

```text
python tools/manual_duel_mailbox.py --output-dir /experiment/output read
python tools/manual_duel_mailbox.py --output-dir /experiment/output status
python tools/manual_duel_mailbox.py --output-dir /experiment/output reply 42 2 --note "选择守备"
```

运行器提供 `session_id` 时，工具默认使用当前请求中的会话ID核对状态和终局文件；也可在子命令前指定 `--session-id <本局ID>`，不匹配时拒绝答复。`--prefix brain` 指定审计文件前缀，默认值为 `brain`。

`read` 的 `request.prompt` 保留原始字符串，包括 Combo、卡组预览、当前局面和合法候选。反复读取仍会返回尚未答复的同一题，不维护“已展示即已处理”的游标。`status` 仅省略较大的 `request` 正文。

## 状态含义

| state | 文件证据与含义 |
| --- | --- |
| `awaiting_model` | 有当前请求，尚未观察到该题的答复；可以提交答案。 |
| `reply_submitted` | 人工答案已发布，或 Python 审计记录已写 `.a`；尚未确认客户端读取。 |
| `client_consumed` | 当前题有新鲜的 WindBot `answer_read` 记录，答案与可观察到的提交一致。 |
| `game_finished` | 已有 `result.json`，或运行状态明确 `finished=true`；终局优先于遗留请求。 |
| `unknown` | 无当前请求、文件损坏、请求变化、证据冲突、已过期、运行器心跳过期或模型/客户端回退等。 |

这些状态不会根据“当前是谁的回合”推断控制权。`unknown` 或没有新题不能解释为“正在等对手”。`client_consumed` 仅证明客户端读答；`response_observed` 来自对应 `wire_response_queued`，仍不证明服务器接受或效果结算。没有审计回执时，不用 `history`、已展示游标或 `reply.json` 消失来推测消费确认。

## 运行器接口

运行器原子发布 `request.json`，最少包含：

```json
{
  "id": "42",
  "kind": "select_position",
  "created": 1792771923.5,
  "session_id": "unique-game-id",
  "expires_at": 1792772208.5,
  "question": {
    "id": "42",
    "kind": "select_position",
    "position_card_id": "16960120",
    "option": "1;表侧攻击表示\n2;表侧守备表示"
  },
  "state": null,
  "prompt": "完整原始提示"
}
```

`session_id`、`expires_at` 为兼容旧目录可省略，新运行器应提供两者。`created` 为 Unix 秒，用于排除同号旧问题的回执；缺少可靠时间的审计不会被当作客户端确认。`status.json.updated` 也使用 Unix 秒，工具默认在心跳超过60秒且尚未提交时报告 `unknown`。运行器应保持心跳，并在退出时原子写最终状态和 `result.json`。存在终局文件时工具拒绝继续答复；当前请求或 `--session-id` 指定会话时，终局文件必须带相同ID，否则报告 `unknown`。

答案使用当前 `BrainBridge._normalize_answer` 校验合法候选，原子写入 `reply.json`：

```json
{
  "id": "42",
  "answer": "2",
  "note": "选择守备",
  "session_id": "unique-game-id",
  "request_fingerprint": "完整request对象的SHA-256",
  "submitted_at": 1792771930.0,
  "submission_id": "每次提交的唯一ID"
}
```

工具同时写 `manual-mailbox-submission.json`，保存“已发布”证据，避免运行器拿走 `reply.json` 后、WindBot读取 `.a` 前状态倒退成待答。它不把这份记录视为客户端确认。提交后不能用本工具重复覆盖该题答案。遗留 `reply.json` 缺少请求指纹、题号错误或属于其他会话时报告 `unknown`，保留原文件，不自动覆盖。

运行器消费答复时应再次核对本局ID、当前题ID、请求指纹、有效期和终局状态，并在局终时取消未答请求。工具写入前会复查，但文件生产者与消费者必须共同校验，才能处理“检查后、发布前恰好结束或换题”的并发窗口。新运行器可直接调用本模块的 `request_fingerprint(request)`；旧运行器可读取已有的 `id/answer/note` 字段，但没有额外核验的保证。

审计读取现有的 `<prefix>.decisions.jsonl` 和 `<prefix>.trace.jsonl`，没有另造执行确认格式。`.manual-duel-mailbox.lock` 仅用于串行化本工具的写入；进程被强制终止后，确认没有写入者再移除遗留锁。房间的全局单局限制仍由启动运行器负责，这个邮箱工具不占用生产插件的名额。
