# 合成实例联调与现场签收

本机开发使用 `uv sync --locked` 和 `pnpm install --frozen-lockfile`。Windows 需安装 PowerShell 7、Chrome 和 DSH 0.3.0-rc.4。以下命令从仓库根目录执行，材料只用仓库样例。在已有站点上不要重跑安装、设密、初始化或种子脚本。先看[验收清单](acceptance.md)。

## 复核入口

```powershell
uv run --locked pytest -q
uv run --locked ruff check ember tests examples tools
pnpm exec node --test tests/dsh-assistant.mjs
uv run --locked python -m tools.verify_ui --dsh
uv run --locked python -m tools.verify_dsh
uv run --locked python -m tools.field_outage --local
uv run --locked python tools/probe_teamwork.py
```

Teamwork 两个固定发行包仅准备到 `.tmp/tw-pilot`，命令见[原探针说明](pilot.md#单独复核-teamwork)。检查 `knowledge`、`control` 和 `old_session_still_signed_in` 等字段。探针退出码 0 仅说明探针执行结束，不能替代读者范围与离组判定。`TeamSkills` 使用本地生成的测试归档，测试真实插件模块的发现和清理行为，未接入整套插件商店。

在两条网络分别执行下一组命令。第一条只查固定证书、健康页和匿名拒绝，第二条检查真实 DSH Web 登录页，不提交账号。记录实测地点、网络类型、服务标识摘要、运行时版本和证书是否通过。`IP only` 代表没有验证内网域名。切到正式内网域名时先签发带相应 DNS 名的证书，分发同一份地址与 CA。转发器只接受私网 IPv4，混入公网地址时拒绝连接。切勿用关闭 TLS 验证或更换公网地址排障。

```powershell
uv run --locked python -m tools.path_probe
uv run --locked python -m tools.verify_dsh --campus
```

待本人设密且获准登录后，**由本人**在两个地点分别执行 `uv run --locked python -m tools.path_probe --member`。输入同一个人账号、同一个未授权的真实合成文件编号和密码。核对两次 `endpoint`、`scope`、可见版本数和 REST/MCP 两个 403。工具会注销本次会话，再验证旧会话 401。另用三台成员电脑打开个人入口，实际交接并复查本机副本。Electron 的 Node 模式只检查该进程的 TLS，独立桌面窗口仍需在隔离的系统账号和专属工作区验收。未获批模型一律留空。现场对所有进程检查出站目标和代理日志，不记录正文和鉴权字段。

## 新建可丢弃的跨机测试

仅限已核验的运维电脑与校内服务器。程序通过本机私有 `local/campus/admin.json`、`local/vpn/` 下的 askpass 和固定主机密钥连接。远端只复用已有的 uv 虚拟环境。传输本仓库 `ember` 源代码及静态模块，随机新建临时目录、数据库、证书与独立账号，只监听服务器回环。不会连接原数据库，不接受指定已有 API 作为负载目标。不允许把 `tests/dsh-flow.mjs` 单独指向在线服务。

在服务器运维终端先确认服务器身份、磁盘和内存、三个服务状态。以运行 SSH 的普通用户执行以下命令，最后一条只打印本次私有目录名。不要把管理员凭据放进命令或日志。

```bash
systemctl is-active ember-demo ember-demo-vault ember-demo-tls
df -B1 /opt/ember-demo
free -b
field=/opt/ember-demo/.tmp-field-$(openssl rand -hex 8)
test ! -e "$field" && test ! -L "$field" && sudo install -d -m 700 -o "$(id -u)" "$field" && echo "$field"
```

回到 Windows。校外先单独建立 VPN，确保未与其他业务共用。先按[客户端说明](campus.md#windows-客户端)配置专用网卡。以下命令取该网卡的 IPv4 地址进行绑定。内网直连时请跳过前缀和网卡检查，省略 `--source $source`，也不执行专用 VPN 中断演练。每次使用新测试实例。避免同机执行其他耗时工作，记录重叠负载。短测只能作预检。列表与详情分别判定 P95，客户端 `errors` 要为空，服务端 `reconciled` 须为真，并复核进程存活时间、内存余量、磁盘净增及系统日志。

```powershell
$field = Read-Host "本次服务器专用目录"
$source = uv run --locked python -c "from tools.field_outage import adapter; print(adapter() or '')"
if ($LASTEXITCODE -ne 0 -or !$source) { throw '请核对专用网卡与地址配置' }
uv run --locked python -m tools.field_probe --parent $field --source $source --seconds 5
uv run --locked python -m tools.field_probe --parent $field --source $source --seconds 1800
uv run --locked python -m tools.field_acceptance --parent $field --source $source
uv run --locked python -m tools.field_outage --parent $field
```

- `field_probe` 的 `.tmp/field-*/metrics.json` 区分 Windows 客户端和 `server`。服务进程 RSS 与整机可用内存每 250 毫秒采样。文件传输与事项写入单列。每人独立登录，循环检索、详情、校验文件，每十轮交接一次。审计计数与事项总数必须匹配。它测的是 SSH 隧道里的 TLS 服务，不能据此宣称正式网关、内网 DNS、限流和双路径均已通过。
- `field_acceptance` 在本人专用 Windows 目录 `.tmp/acceptance-*/` 留下 `backup`、`reference`、`restore` 和仅含计数的 `report.json`。该目录含合成身份哈希和测试文稿，禁止外发。`reference` 是本次实例停止服务后生成的专用最新依据。脚本只执行与仓库字节一致的示例程序。运行期间勿修改样例。复算用的独立 Git 根在临时目录内。
- `field_outage --local` 只模拟上游不可用，`--parent` 配合 `--tunnel-only` 只切断本轮 SSH 隧道。单用 `--parent` 专用于独占的 VPN 测试连接，按终端提示断开、重连，不能与负载同时进行。用浏览器拦截模拟已写入但未交给面板的回执，真实断开 VPN，验证身份核验失败，再恢复到同一临时服务。原测试进程最多保留 360 秒。失败时先等待自动退出，核对目录与服务，禁止按旧 PID 清理。
- 在远端原终端核对本次 `$field` 是本人刚创建的目录、已无子项，执行 `sudo rmdir -- "$field"`，仅移除空目录。再次确认三个原有服务 active。若目录非空，停止清理并核查原因。只断开本轮独立启动的 VPN。
- 正式两路径的负载需要另行获批的、可丢弃且使用目标网关配置的测试站。不得向常驻试点发送负载。两条路径分别从真实工作站测足 1,800 秒，记录起止时间、错误码、RSS、最低可用内存、磁盘增长、审计与存储核对、OOM 和服务重启记录。三人结果不得外推到全组。

## 每日异机备份与隔离还原

仅在备份机、运维责任人、保留与删除规则、告警接收人和恢复点目标获批后配置。确认远程文件系统确实在独立设备上，挂载根仅备份执行账号可访问。使用受保护的传输和静态存储，勿把账号、令牌或密码嵌入挂载源。准备足够的本地暂存空间，检查在线盘保留 20% 以上余量。`/etc/ember-demo/backup.env` 由运维保管，填三项。

| 变量 | 取值 |
| --- | --- |
| `STAGE` | 在线实例目录外、备份执行账号独占的本机临时目录 |
| `MOUNT` | 经核验的异机挂载点绝对路径，属主为备份执行账号，权限 0700 |
| `SOURCE` | `findmnt --mountpoint 挂载点 --output SOURCE` 报出的核准共享源，支持 nfs、nfs4、cifs、fuse.sshfs |

先在演练环境以服务执行账号试跑下列步骤。`daily_backup` 先在当地生成 SQLite 一致副本，再复制到异机新目录并逐文件回读。挂载、源或权限不符即失败，未完成的目录不能恢复。`restore` 还要核实清单行数、SHA-256、外键、最新撤权依据。**只有在变更冻结且依据可信时才提供 `--current`**。依据缺失时省略该参数，全部账号保持关闭。严禁用旧备份冒充最新实例或覆盖在线目录。恢复后按成员编号抽验旧令牌、新登录、撤回和下架，复核离组后仍保留的副本、聊天和安装包。

```bash
uv run --locked python -m tools.daily_backup --root "$LAB_ROOT" --stage "$STAGE" --mount "$MOUNT" --expected "$SOURCE"
uv run --locked python -m ember restore --source "$POINT" --root "$NEW_PRIVATE_DIR" --current "$FROZEN_ROOT"
```

[定时器](../deploy/campus/ember-backup.timer)按服务器当地时间每日 02:15 调用[备份任务](../deploy/campus/ember-backup.service)，错过时补跑。失败后[告警单元](../deploy/campus/ember-backup-alert.service)向本机日志写入 `daemon.alert`。须把它和“超过一个备份周期没有新成功清单”都接入值班监控，演练挂载断开并核实负责人收到通知，再启用定时器。模板不会自动删除历史。底层文件的人工读取、恢复与切换均在运维记录中登记执行人、工单、时间、恢复点和核验结果，勿复制文件内容。
