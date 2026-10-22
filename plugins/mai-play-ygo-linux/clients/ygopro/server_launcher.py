#!/usr/bin/env python3
"""Linux 对局内核启动器：用 ctypes 调 MDPro3 自带的 ``libygoserver.so``。

为什么不是直接执行一个 ELF：MDPro3 的 Linux 构建把 ygopro 服务端编成了共享库
``libygoserver.so``（导出 ``start_server`` / ``stop_server`` / ``main``），由 Unity 客户端
在进程内加载。这里只做三件事：

1. 先把 ``libocgcore.so``、``libsqlite3.so`` 以 ``RTLD_GLOBAL`` 预加载，避免
   ``libygoserver.so`` 的依赖在容器里找不到；
2. 把插件传来的 12 个房间参数用空格拼成 ``start_server`` 认识的那一串；
3. 调 ``start_server``，它内部会跑 ygopro 的 ``main``，把实际监听端口打印到 stdout，
   然后进入事件循环。插件侧的 ``read_reported_port`` 读的就是这一行。

工作目录必须是对局数据目录（由插件设置），里面要有::

    cards.cdb
    strings.conf
    Data/lflist.conf
    Data/script.zip
    expansions/

端口传 0 时由内核挑一个空闲端口，并把真实端口打印出来。
"""

from __future__ import annotations

import ctypes
import os
import sys


HERE = os.path.dirname(os.path.abspath(__file__))


def _preload(name: str):
    """按绝对路径预加载一个同目录的共享库，并保持引用到进程结束。"""

    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        raise FileNotFoundError(f"缺少对局内核依赖：{path}")
    # RTLD_GLOBAL 是关键：后面加载 libygoserver.so 时，它引用的 create_duel / sqlite3_*
    # 才能解析到这两个库。
    return ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)


def main() -> int:
    if len(sys.argv) < 2:
        print(
            "用法：server_launcher.py <端口> <禁卡表> <卡片范围> <模式> <大师规则> "
            "<不检查卡组> <不洗切> <初始LP> <初始手牌> <抽卡数> <回合时限> <录像>",
            file=sys.stderr,
        )
        return 2

    # 顺序有讲究：ocgcore 依赖 sqlite3，先装 sqlite3 再装 ocgcore。
    _keep = [_preload("libsqlite3.so"), _preload("libocgcore.so")]
    lib = ctypes.CDLL(os.path.join(HERE, "libygoserver.so"), mode=ctypes.RTLD_GLOBAL)
    start = lib.start_server
    start.argtypes = [ctypes.c_char_p]
    start.restype = ctypes.c_int

    # 内核的 start_server 按空格切参数；插件传进来的 12 个参数都不含空格。
    args = " ".join(sys.argv[1:])
    sys.stdout.flush()
    return int(start(args.encode("utf-8")))


if __name__ == "__main__":
    raise SystemExit(main())
