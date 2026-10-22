# clients/ygopro —— Linux 对局内核

这里不是 `ygopro.exe`，而是 **MDPro3 在 Linux 上使用的服务端共享库**。插件用
`server_launcher.py`（ctypes）加载它，导出函数 `start_server(const char*)` 接收和
ygopro 服务端模式相同的 12 个参数，并把实际监听端口打印到 stdout。

## 文件

| 文件 | 说明 |
| --- | --- |
| `libygoserver.so` | MDPro3 Linux 包里的 `MDPro3_Data/Plugins/libygoserver.so`，含 ygopro 服务端事件循环 |
| `libocgcore.so` | 同目录的对局规则内核（`create_duel` / `end_duel` 等导出） |
| `libsqlite3.so` | 同目录的 SQLite，读 `cards.cdb` 用 |
| `server_launcher.py` | 先预加载上面两个依赖，再调 `start_server`；端口原样透传 |
| `cards.cdb` | 中文卡库，复制自 `MDPro3_Data/../Data/locales/zh-CN/cards.cdb` |
| `strings.conf` | 内核文案，复制自同一 locale 目录 |
| `Data/lflist.conf` | 禁限卡表，复制自 `MDPro3/Data/lflist.conf` |
| `Data/script.zip` | 约 1.4 万个 `script/c<卡号>.lua`，复制自 `MDPro3/Data/script.zip` |
| `Data/locales/zh-CN/` | `cards.cdb` 与 `strings.conf` 的副本，兼容按 locale 查找的路径 |
| `expansions/` | 先行卡包目录（当前为空；把 `.ypk` 放进来即可） |
| `replay/` | 对局录像落盘目录（**运行期**在 `<插件数据目录>/ygopro/replay/`，不在插件源码目录；写这里会触发宿主文件监听并重载插件） |

## 启动参数

顺序与 `gframe/gframe.cpp` 的 `servermain` 一致：

```
<端口> <禁卡表编号> <卡片允许范围> <决斗模式> <大师规则> <不检查卡组> <不洗切卡组>
<初始LP> <初始手牌> <每回合抽卡> <回合时限> <录像选项>
```

端口传 `0` 时内核自己挑空闲端口并打印真实端口，插件正是靠这一行拿到端口的。

```bash
python3 server_launcher.py 0 0 0 0 F T F 8000 5 1 180 0
```

## 换数据

从任意 MDPro3 / ygopro 环境同步：

```bash
# 以 MDPro3 Linux 目录为例
cp <MDPro3>/Data/locales/zh-CN/cards.cdb ./cards.cdb
cp <MDPro3>/Data/locales/zh-CN/strings.conf ./strings.conf
cp <MDPro3>/Data/lflist.conf ./Data/lflist.conf
cp <MDPro3>/Data/script.zip ./Data/script.zip
cp <MDPro3>/Data/locales/zh-CN/cards.cdb ./Data/locales/zh-CN/cards.cdb
cp <MDPro3>/Data/locales/zh-CN/strings.conf ./Data/locales/zh-CN/strings.conf
# WindBot 必须用同一份卡库
cp ./cards.cdb ../windbot/cards.cdb
```

**协议版本**：`libygoserver.so` 里 `PRO_VERSION` 的值为 `0x1361`（可用
`nm -D libygoserver.so | grep PRO_VERSION` 查到地址，再读 `.data` 段）。因此
`clients/windbot/` 必须是上游 `v0x1361` 的构建；不要换成 `v0x1362`，否则
`STOC_CONFIRM_CARDS` 的字段布局不同，WindBot 会读越界并卡死。

## 许可与来源

- `libygoserver.so`、`libocgcore.so` 取自 **MDPro3**（GPL-3.0）：
  https://github.com/SethPDA/MDPro3
- 对局规则内核来自 **ygopro**（GPL-2.0）：
  https://github.com/mycard/ygopro
- 本包没有修改这两个库；按 GPL 要求，源码获取方式就是上面的仓库地址。
- `cards.cdb` / `strings.conf` / `lflist.conf` / `script.zip` 来自 MDPro3、
  ygopro-database、ygopro-scripts。上游未声明许可，这里作为社区资料原样随包，
  不主张权利；权利方要求即删。
