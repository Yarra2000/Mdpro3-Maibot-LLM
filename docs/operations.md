# Windows 开发、Linux 运行

建议职责分工：

```text
Windows 开发目录 ←→ GitHub 仓库 ←→ Linux 发布目录
Windows SSH 客户端 ───────────→ Linux：读文件、查看日志、执行维护
Windows 浏览器/API ← SSH 隧道 → MaiBot 本机管理接口（若部署版本支持）
Linux 上的 MaiBot ↔ 对局适配器/策略 ↔ YGOPro
```

Git 管代码和 JSON 版本。GitHub Desktop 是本地 Git 图形界面。Linux 才是运行服务的主机；GitHub 不会因为收到了 push 就自动接管进程或保证代码已上线。

第一阶段采用 GitHub 协作 + SSH 检查/发布，先沿用服务器已有的 systemd 或 Docker 管理方式。确认路径、依赖、启动命令和健康检查后再编写部署脚本。不要在未知目录直接执行 git pull 或重启服务。

后续可加入 CI，自动检查 JSON 和测试；再根据需要为发布标签配置部署。无需为第一版搭建新的远程管理后端。

## 连接信息

需要服务器 SSH 别名或主机名、用户名、端口、MaiBot 安装目录。使用本机已有密钥；首次连接核对云控制台提供的主机指纹。密码、私钥及服务 Key 不写入本仓库。

若当前版本有 WebUI/API，可通过 SSH 端口转发访问。以下仅为待替换的说明示例，尚未执行；`SERVER_WEBUI_PORT` 必须查实际配置，MaiBot 当前官方文档的默认端口为 8001。

```text
ssh -N -L 127.0.0.1:18001:127.0.0.1:SERVER_WEBUI_PORT SSH_ALIAS
```

连接后用 Windows 访问 `http://127.0.0.1:18001`。该方式转发端口，不跳过 MaiBot 的认证。实际服务需已经监听服务器可访问的本机端口。

## 发布与回退目标

1. 固定要发布的提交 SHA；记录线上版本，先处理服务器未提交改动。
2. 复制或备份要改变的运行配置；数据库、记忆和日志留在独立数据目录。
3. 在独立发布目录准备依赖和代码，校验数据，并执行测试。
4. 对局结束后切换发布版本并重启对应服务。
5. 检查进程、健康端点和一次受控对局；失败切回上一发布版本。

这些是待实现的发布要求，当前仓库没有自动部署或回滚实现。

## 参考

- [GitHub Desktop 导入本地仓库](https://docs.github.com/en/desktop/adding-and-cloning-repositories/adding-a-repository-from-your-local-computer-to-github-desktop)
- [Windows OpenSSH](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh-overview)
- [MaiBot 外部接口](https://docs.mai-mai.org/develop/webui-api/)
