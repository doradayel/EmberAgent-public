# 部署一个独立的团队演示站

本页适用于新建的 Linux 合成数据实例。只想在个人电脑体验时，按[本机演示](../README.md#先用合成数据试一次)启动即可。下面的名称、目录和端口是模板参数，不提供可连接的服务器。

## 服务与数据

1. 先确定负责账号、发布原件、处理备份和签发证书的人员。准备隔离主机、受限运维通道、来源白名单和独立备份位置。按[运行手册](operations.md)检查数据边界。
2. 阅读 [systemd 和 Nginx 模板](../deploy/campus/)。示例中 `ember-demo` 只在回环地址监听，`ember-demo-vault` 通过 Unix 套接字固化数据，`ember-demo-tls` 提供 HTTPS。应用、数据和配置分别位于 `/opt/ember-demo`、`/srv/ember-demo` 和 `/etc/ember-demo`。如需改名，请同时更新服务文件、安装脚本和运维工具。
3. 审核[初始化脚本](../deploy/campus/install.sh)。在独立的发布目录准备 `app/`（应用源码、静态文件、运维模块和适合目标机的可迁移虚拟环境）、`tools/uv`、`tools/nginx/usr/sbin/nginx`、`campus/`（部署模板）、`pilot-ip`（本机私网地址）和 `networks.conf`（按行核准的 Nginx 来源规则）。不要复制开发机的虚拟环境、配置目录或凭据。
4. 仅在全新主机上运行首次安装流程。脚本需要管理员权限和已核实的主机名，会创建本机服务身份、目录及随机演示口令。将临时账号文件限制为仅管理员可读，只在受保护环境中通过标准输入供[模拟验证](../tools/verify_campus.py)使用。不要上传、打印或转发该文件。
5. 验证通过后，在发布目录准备 [finish.sh](../deploy/campus/finish.sh)、[seed.py](../deploy/campus/seed.py)、[pilot_password.py](../tools/pilot_password.py) 和 [rainfall-clean/](../examples/rainfall-clean/)，完成示例数据初始化。核对数据库、服务状态、独立目录权限及临时口令清理结果。遇到中断先检查已经创建的对象，勿在已有站点重复初始化。

## 站点检查

用 `systemctl is-active ember-demo ember-demo-vault ember-demo-tls` 检查服务。通过受信任渠道分发公开证书及 HTTPS 地址，分别核对证书名称、有效期、`/health`、匿名访问拒绝和成员权限。需要网关转发的部署可参考[可选监听配置](../deploy/campus/forwarded.conf)，替换两个 IP 占位符，单独签发匹配外部地址的证书，并在网关和主机核对来源限制。不要关闭 TLS 校验。

首次使用只处理合成数据。按[验收清单](acceptance.md)验证授权、撤权和隔离恢复。模型选项见[网页助手](web.md)。在升级或回退前冻结写入，核对数据库与文件备份，先在隔离实例验证版本兼容性。

## Windows 客户端

- 由管理员将核验过的站点地址写入 `local/campus/server.txt`，公开证书放到 `local/campus/pilot.pem`。用 `pwsh -File tools/campus.ps1 -Check` 检查连接，再使用 [campus.cmd](../campus.cmd) 或 [campus-dsh.cmd](../campus-dsh.cmd)。成员先自行连通团队网络，无需 SSH 权限。
- 初始模拟账号由管理员在独立实例上用 `tools.pilot_password` 设密。它只处理带模拟标记且角色与预期一致的实例。额外试用组的 `trial-group.json` 只供核验，与标记文件同目录，含 `instance`、`project`、`owner` 和 `members`。新密码应逐人私下设置。操作会终止该账号的旧会话及助手授权。
- 可选的 Windows 运维入口 [campus-account.cmd](../campus-account.cmd) 需要管理员在本机单独配置 `local/campus/admin.json`（`hostName`、`hostIp`、`user`、`port`）、`local/vpn/known_hosts` 和可信的 `local/vpn/ask.exe`。仅使用本团队已审核的凭据工具。仓库不附带这些文件，普通用户不需要安装。
- 只有需要绑定专用 VPN 的测试或运维人员才设置以下两个环境变量。网卡名须完全匹配，前缀填写 IPv4 地址前三段，不带末尾的点。下面使用文档示例地址。已连通的普通 HTTPS 访问不依赖这两个变量。

~~~powershell
$env:EMBER_VPN_ADAPTER = 'Lab VPN'
$env:EMBER_VPN_PREFIX = '192.0.2'
~~~

专用网卡未连接时，运维入口只在已配置以上两项且存在本机 `local/vpn/vpn.ps1` 时尝试启动该脚本。该操作会请求提升权限，务必先核验本机脚本和目录权限。跨机联调见[测试说明](field-ops.md)，可选的设备配对见[FRP 说明](frp.md)。

## 运维重打包

运维电脑沿用仓库的 uv、PowerShell 7 和 pnpm。下列命令从项目根目录运行。首次准备嵌入包时从 Python 官网下载，构建程序检查固定 SHA-256。构建只收集列明的客户端文件、离线插件、嵌入运行时及许可、站点地址和单张公开证书。ZIP 不纳入 Git。

```powershell
New-Item -ItemType Directory -Force .tmp | Out-Null
$runtime = 'python-3.14.4-embed-amd64.zip'
Invoke-WebRequest "https://www.python.org/ftp/python/3.14.4/$runtime" -OutFile ".tmp/$runtime"
uv run --locked python -m tools.build_student
$zip = (Get-ChildItem local/releases/EmberAgent-Student-*.zip | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
Get-FileHash -Algorithm SHA256 -LiteralPath $zip
uv run --locked python -m tools.verify_student $zip
uv run --locked python -m tools.verify_student $zip --campus
```

离线演示包只需要上面的 Python 嵌入包和[离线构建步骤](maintenance.md#重建演示包)。`build_student` 生成的联网包带有内部地址和证书，只交给获准成员。仅在自有测试站已配置且获准联调后运行带 `--campus` 的检查。不要将学生包、运维包、原始配置或用过的解压目录发布到公开仓库或 Releases。
