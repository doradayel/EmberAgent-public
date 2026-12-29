# 可选的 FRP 设备配对

仅限已授权的设备、受控中继和明确批准的服务。普通成员使用[团队客户端](campus.md)即可。仓库不含中继、令牌、证书私钥或已配对的访问包。

## 在运维电脑准备

- 生成器在 `local/frp/` 中保留已核验的 [FRP 0.71.0](https://github.com/fatedier/frp/releases/tag/v0.71.0) 两份官方发行包、原服务端公开 CA、令牌、客户端签发材料和每台设备的访问端。整个目录由 Git 忽略。私钥 `issuer.key` 仅保存在受限签发目录，禁止复制到目标机或中继。
- 初次初始化用 `uv run --locked python -m tools.frp_kit init <原访问端目录> --cache <官方压缩包目录>`。该操作读取原目录的中继地址、`ca.crt`、`client_token`，不会使用其客户端私钥。需要将新生成的公开 `issuer.crt` 追加到 frps 的客户端信任链。已初始化的机器无需重复操作。

配置完成后，双击 [frp-new.cmd](../frp-new.cmd)，依次输入设备短名称、目标系统和用途。每台机器单独生成一份。名称以小写英文字母开头，可带数字和短横线，最多 32 个字符。需要 uv、项目 Python 环境和 OpenSSL 3。

| 用途 | 目标电脑上运行的服务 | 本机操作 | 默认新连接有效期 |
| --- | --- | --- | --- |
| `campus` | 仅转发两个 EmberAgent HTTPS 地址，无需 SSH | 双击访问端的 `open.cmd` | 3 天 |
| `ssh` | 目标电脑已有的 SSH 服务，默认回环端口 22 | 先运行访问端的 `start.cmd`，再运行 `ssh.cmd` | 30 天 |

## 给下一台机器生成

```powershell
.\frp-new.cmd lab-pc --system windows --mode ssh
.\frp-new.cmd lab-linux --system linux --mode ssh --days 7 --ssh-port 22
.\frp-new.cmd campus-two --system windows --mode campus --days 2
```

每次生成都会输出目标包、访问端目录和本地端口。默认从 6101 开始选空闲端口，跳过已生成的设备和保留端口。可用 `--port` 指定首个本地端口。已有名称不会被覆盖。

- 只将 `local/frp/device-<名称>/` 下对应的 ZIP 或 tar.gz 交给该机器的管理人。Windows x64 双击 `start.cmd`。Linux x64 在私有目录运行 `tar -xzf <文件名>`，进入解压目录后执行 `./start.sh`。保留启动窗口。
- `visitor/` 留在运维电脑。SSH 模式的 `ssh.cmd` 会询问用户名，使用系统 OpenSSH。首次连接前通过可信渠道核对该机器的主机密钥指纹。脚本按设备名区分主机密钥。也可运行 `ssh -o HostKeyAlias=frp-lab-pc -p <本地端口> <用户名>@127.0.0.1`。使用现有 SSH 凭据，不会在目标机创建账号或启用服务。
- 配置采用 [FRP STCP](https://gofrp.org/zh-cn/docs/features/stcp-sudp/) 和 [双向 TLS](https://gofrp.org/zh-cn/docs/features/common/network/network-tls/)。每对客户端使用独立证书、私钥和每路随机密钥。访问端仅绑定 127.0.0.1。中继令牌属于共享认证材料，包仅限本人控制的可信设备，不能公开分发。若遗失请尽快停用相应信任、评估轮换中继令牌及其他设备的影响。重新出包不会使旧包失效。

## 检查连接

`campus` 模式需要运维人员自备两条已验证的团队 HTTPS 路径和对应的公开证书。目标端启动后，在访问端运行生成的 `open.cmd`，由本机转发器校验证书、服务标记和匿名访问限制。SSH 模式请核实主机密钥及允许的账号。结束测试后关闭两端进程，按团队规定回收配对材料。证书过期后，已建立的连接仍需主动关闭。
