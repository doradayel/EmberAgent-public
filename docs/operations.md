# 运行手册

使用[部署模板](campus.md)搭建模拟环境时请使用合成样本。真实材料接入前仍需核对存储位置、账号与权限表、允许的模型外发范围、异机备份位置和保留期。参见[本机实测和待验证项](pilot.md)。

Windows 学生端使用 [campus-dsh.cmd](../campus-dsh.cmd)。校内连接、同一次登录下的 MCP 授权、个人目录和断线处理见[DSH 学生操作说明](dsh.md)。以下本机演示和手动令牌流程单独保留，适合离线演示或排查兼容性。

**更新**　[跨机演练与异机备份](field-ops.md)给出了受限目录、定时器、告警、恢复与回查步骤。新版离组工具把下载副本、对话、Skill 分开记录。不能把移出 Teamwork 当作账号停用。使用配套客户端核对版本，只在隔离实例演练离组。

## 本机演示

在项目根目录运行 `uv sync --locked`，再运行 `uv run --locked python -m ember demo`。Windows 也可双击 [demo.cmd](../demo.cmd)。前端和接口使用同一地址 [http://127.0.0.1:8765](http://127.0.0.1:8765)，不使用外部字体、脚本或 CDN。服务只监听回环地址。没有配置模型密钥或 Teamwork 也可演示。

每次启动 demo 会新建一个 `.tmp/demo-*` 实例和七个独立账号，在终端显示本次密码。每个窗口用一个账号登录。会话最长 8 小时，刷新页面需重新登录。操作结束时点“退出登录”吊销当前会话。关闭网页不会替代服务端退出。没有连接时若未确认退出，重新联网后须核验账号和会话。自动测试选项 `--test` 使用仓库内已知密码，只能用于本地临时实例。

| 编号 | 用途 |
| --- | --- |
| `alice`、`bob` | 同属 `lab`，初始只有甲能读合成降雨样例 v3 |
| `mentor` | 负责人、审核人、导师。在“数据授权 → 项目成员”调整成员和角色。本人未获读取权时只见版本编号和版本号 |
| `keeper` | 独立维护账号，使用[单独发布工具](data-api.md)，不在 DSH 内登录 |
| `other` | 只加入空白对照课题 `control` |
| `admin`、`ops` | 分别停用科研账号、查审计，均无默认课题访问权 |

### 本机演示的 DSH Web 和手动 MCP

本机验证环境是 Windows、PowerShell 7、pnpm 10、DSH 桌面安装包 0.3.0-rc.4。在项目根目录的另一个终端运行以下命令。

```powershell
pwsh -File tools/dsh-profile.ps1
```

打开该终端给出的 DSH 本机链接，进入侧栏“课题组”。链接仅供本人使用。脚本将本仓库 [dsh-plugin](../dsh-plugin/) 链接到 `.tmp/dsh-pilot/home/profiles/web`，默认工作区位于 `.tmp/dsh-pilot/work/`。配置关闭了会话日志上传、会话遥测和产品分析。独立 profile 仍运行在当前操作系统用户下，不能用来隔离维护凭据。演示结束后分别在两个终端按 Ctrl+C。

需要用只读 MCP 时，先在**普通浏览器的课题组面板**登录并保持该窗口开启。确认允许把所选资料发给指定模型，在“数据目录 → 连接助手”签发本课题令牌。启动 DSH 时可用以下命令，按提示输入令牌。请在原浏览器窗口做分享确认，该窗口会带出同一会话中的工具读取记录。“开始新实验”会清空之前的预填记录。

```powershell
pwsh -File tools/dsh-profile.ps1 -McpProject lab
```

- 脚本将令牌传给本次 DSH 进程，配置文件中只有凭据占位符。令牌可被该进程和拥有相同环境权限的脚本读取，不能粘贴进对话、发给其他人或上传到共享库。在 DSH 内再次登录面板会创建另一份会话。
- `POST /mcp/lab` 只提供 `list_datasets` 和 `read_dataset_file`。后者按文件编号每次取最多 24 KiB，返回 Base64、来源版本和下一偏移量。每次调用重新核对成员状态和该版本读取权。需要大文件时优先通过面板下载。没有写入、分享或维护工具。接口采用 [MCP Streamable HTTP 的 JSON 响应方式](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)，不提供服务器主动推送。
- 在签发窗口退出、主动吊销或重新签发，旧令牌失效。停用成员会注销全部会话。若同一个 Windows 用户需要轮流演示几个账号，先停掉绑定了旧令牌的 DSH 进程再切换。本机已下载的副本、聊天记录和已安装的 Skill 需另行清理。
- 更换地址时显式传 `-Origin https://批准的内网主机名`。域名、证书、DSH 版本和外发策略由运维确认。只允许回环 HTTP 或 HTTPS 根地址。没有设置服务地址时，插件不会自动连接其他服务。

## 创建独立试点实例

以下命令在受信任的运维终端执行，演示一个全新、空白的本地实例。不要将其放在可被成员或助手读写的位置。用 `init` 创建第一个运维账号，此后每次账号登记和负责人变更均需核对运维身份。密码从交互式终端输入，至少 12 个字符。成员编号和登录名独立绑定，禁用后仍保留编号。

```powershell
uv run --locked python -m ember init --root local/pilot --id operator --name 运维
uv run --locked python -m ember register --root local/pilot --operator operator --id manager --name 管理员 --kind admin
uv run --locked python -m ember register --root local/pilot --operator operator --id teacher --name 导师
uv run --locked python -m ember register --root local/pilot --operator operator --id s01 --name 学生甲
uv run --locked python -m ember register --root local/pilot --operator operator --id s02 --name 学生乙
uv run --locked python -m ember register --root local/pilot --operator operator --id curator --name 维护人 --kind maintenance
uv run --locked python -m ember owner --root local/pilot --operator operator --project lab --name 降雨估计实验 --id teacher --mentor --reviewer
uv run --locked python -m ember serve --root local/pilot --frame-origin 'http://127.0.0.1:*'
```

负责人在面板中添加已登记的成员编号。给 `curator` 单独勾选独立维护身份，给学生分配普通成员角色。维护人发布样本后，负责人核对编号再按版本授权。负责人交接时重新执行 `owner`，原负责人的其他课题角色保留，须复核是否仍需要。应用角色只控制应用内操作，持有本机文件系统权限的运维人员仍能接触底层文件。

### 停用和离组

在管理终端按成员编号执行。第一步停用科研服务账号、注销所有登录和 MCP 令牌并撤销数据读取权。第二步记录人工核验的结果，可补录。Teamwork 仅移除成员不满足停用要求。第三步另用运维账号分页查审计，每次最多 500 项，下一页使用上页最后一个事件的编号。

```powershell
uv run --locked python -m tools.account --server http://127.0.0.1:8765 disable s02
uv run --locked python -m tools.account --server http://127.0.0.1:8765 departure s02
uv run --locked python -m tools.account --server http://127.0.0.1:8765 audit --after 0
```

确认两端旧会话和新登录的拒绝结果，单独复核 Overleaf 邀请、离线副本、聊天和 Skill。表单只记录执行人的核验声明，不能从本服务远程注销 Teamwork 或 Overleaf。

## 备份与恢复

只有具备底层文件权限的指定运维人员可运行。命令以新的、尚不存在的目录为目标。以下是同盘演练，路径需替换为实际实例。备份使用 [SQLite 在线备份](https://www.sqlite.org/backup.html) 固定恢复点，清除会话和在途上传，按数据库清单复制不可变文件，并核对大小和 SHA-256。知识、Skill、交接、审计、授权表及送审轮次均在数据库内。含身份凭据哈希与私稿记录，按受限资料管理。

```powershell
uv run --locked python -m ember backup --root local/pilot --to .tmp/backup-01
uv run --locked python -m ember restore --source .tmp/backup-01 --root .tmp/recovered-01 --current local/pilot
```

1. 还原前先冻结当前实例变更，复核 `--current` 指向同一实例最新的可信数据库目录。还原先校验备份数据库、各表记录数、文件哈希和外键。失败保留 `.incomplete` 供排查，服务拒绝启动该目录。不要使用备份目录直接启动服务。
2. 还原时旧会话一律作废。只保留备份与最新记录都允许的身份、角色和授权，追减撤回内容及已下架版本。备份后发生变化的送审轮次按撤回处理，存在缺失后续轮次的稿件关闭新增入口。需人工核对变动，不会重建备份后的新实验、正文或批注。没有可信依据时省略 `--current`，恢复结果中所有账号均停用，仅供隔离检查。
3. 签字核对最新离组、授权、快照、知识和送审记录，复验角色及旧链接后再考虑切换。校验值可发现副本损坏，不能替代异机目录访问控制。
4. 真实试点应每日把 `--to` 指向另一台机器已挂载的受限存储，每次使用新目录，先确认实际挂载来源。监控命令退出码和最近成功的 `manifest.json`，异常通知运维。现场未配置备份目标、定时任务、告警渠道和保留期限。

## 接入真实资料前

服务仅在 `127.0.0.1` 监听。由运维提供同一内网域名的 HTTPS 反向代理，按校园网与 VPN 分别验证证书。关闭代理对查询字符串、请求正文与凭据的日志记录，给登录接口配置限速，原始文件上传需允许流式转发且避免缓存在可共享目录。管理和维护应使用受限终端，原库由独立 Linux 账号负责固化，见[读写隔离部署条件](data-api.md)。未指定 `--frame-origin` 时禁止嵌入面板，联调时优先填准确的 DSH 来源。使用自建 Overleaf 时设置 `EMBER_OVERLEAF_HOST` 为已批准主机名，可含端口。仅保存 HTTPS 普通项目链接，不在服务端访问论文正文。

尚未核准真实资料和模型端点时，只能使用可重建测试材料。禁止下载、要求强制管控外发的研究资料不接入本试点。
