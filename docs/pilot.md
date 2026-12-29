# 本机合成数据验证

以下是早期 Windows 合成数据测试的选型记录，用于了解功能边界。请按[复核命令](#复核命令)重新测试当前版本。团队部署参见[服务模板](campus.md)、[个人入口](dsh.md)与[验收清单](acceptance.md)。

## 阶段 0

| 组件 | 本次锁定 | 取舍及证据 |
| --- | --- | --- |
| DeepSeek Harness | 本机 Windows 桌面安装包 0.3.0-rc.4，Web profile | 复用侧栏和主面板。账号切换时甲可见文件，乙看不到。使用项目内独立 DSH_HOME，无需修改上游。未验证独立 Electron 窗口 |
| [Teamwork 插件](https://github.com/dsh-teamwork/dsh-teamwork/tree/1d0e89592f44b6a548bb7641098c851c6cad6f5c) | 0.40.2，提交 `1d0e895` | 直接加载已发行包的 TeamworkClient，两名测试成员独立授权、同步、退出。客户端成员编号与服务端一致，各看到 1 个团队，退出后令牌文件和配置缓存已清除，旧令牌请求返回 401。没有将整套插件装进日用 DSH |
| [社区服务端](https://github.com/dsh-teamwork/dsh-teamwork-platform/tree/f817cffd4c62edc323152bab419c234ac5820315) | 0.2.0，提交 `f817cff` | Windows 发布程序加 SQLite，限回环。使用首个管理账号建组，甲乙各自登录并更换首次密码。移出乙返回 204，原团队访问 404，但旧会话仍处于登录状态，新登录也返回 200，新登录访问原团队仍为 404。主动退出后会话消失 |

**身份与停用**　移出团队不能证明停用账号。[该版实例管理文档](https://github.com/dsh-teamwork/dsh-teamwork-platform/blob/v0.2.0/docs/tech/system-management.md)也列出账号暂停和单独吊销会话的限制。因此使用独立科研账号、稳定成员编号和单独停用清单。两个系统没有自动同步，未通过双端离组验收。

**知识与交接**　[协作事项的实际读者](https://github.com/dsh-teamwork/dsh-teamwork-platform/blob/v0.2.0/docs/tech/loops.md#server)包括团队管理员。[插件说明](https://github.com/dsh-teamwork/dsh-teamwork/blob/v0.40.2/docs/zh-CN/guide.md)提供团队目录和本机安装选项。项目级强制审核、草稿和历史的实际可见范围尚未跨机验证。当前只启用科研服务内受控的课题目录。未将私稿、快照、未审材料或证据详情写进 Teamwork。

**数据工具**　DSH Web 中的 MCP 管理器可配置 Streamable HTTP 和个人 Authorization 请求头。实际 DSH 进程分别以甲、乙、甲重新登录完成初始化及 `tools/list`。用 Node 直接调用 `tools/call` 核对可见版本数为 1、0、1，与面板接口一致，三次退出后原令牌都返回 401。浏览器测试还验证文件读取后预填来源、清除并重新开始。未请求模型自动选择或执行工具。会话、令牌、课题和版本都由科研服务核对。

**网络与外发**　面板测试限制浏览器页面请求至回环地址，DSH 侧栏实测未观察到被阻止的第三方页面请求。TeamworkClient 探针将可访问来源限定到本次随机回环服务。独立 DSH 配置禁用日志上传和相关遥测，没有配置模型调用。这些检查没有覆盖整台机器的网络流量。校园网、VPN 的 DNS 和证书、真实断线重连、其他插件及模型出站路径仍待实测。服务端无法强制限制个人电脑上的脚本或模型。

**论文、存储与恢复**　仅用虚构 Overleaf 地址、版本和意见走通记录流程。真实项目的邀请、编辑、跨审阅周期的标签回看比较及取消授权待师生核验。使用 Windows 本机目录测试版本固化、文件校验、备份和隔离还原。Linux 独立账号、挂载、服务器剩余空间和异机存储待核验。

## T1 至 T8

| 编号 | 本机已观察到的结果 | 复核入口 |
| --- | --- | --- |
| T1 | 乙、对照账号、无关管理员无权查取未授权对象，不能通过请求传入角色进行提权。移除再加回成员不会恢复旧数据授权 | [会话和权限](../tests/test_identity.py)、[账号登记](../tests/test_administration.py) |
| T2 | 普通成员发布被拒，维护人确认前后差异并重新认证后可发 v4，v3 原文件摘要未变。固化协议模拟拒绝覆盖、清单篡改和并发撤权。Linux 凭据与真实文件权限待测 | [数据测试](../tests/test_data.py)、[发布工具](../tests/test_publish.py)、[固化协议](../tests/test_vault.py) |
| T3 | 面板取消不发起上传。来源为空、版本不存在、接收人缺少任一来源或上传后撤权都会阻止发布。v3 的测站复算剔除 1 条缺测值，有效 4 站，均值 2.0 mm。作者退出并改写本地表格后，乙能从重新打开的服务读取原结果和说明 | [实验复算](../tests/test_experiment.py)、[浏览器流程](../tests/panel.mjs)、[MCP](../tests/test_mcp.py) |
| T4 | 快照撤回、撤销来源和停用账号分别阻止再次取用。切换账号或项目、断网和收到拒绝时清除原列表与预览。两端实际停用仍未解决 | [浏览器流程](../tests/panel.mjs)、[离组操作](operations.md) |
| T5 | 草稿隔离、禁止自审、更正重审、撤权后保留结论但证据不可用，交接可继续 | [方法与交接](../tests/test_methods.py) |
| T6 | 乙安装、升级、回退并复算降雨清洗示例。有效 4 行，均值 8.125 mm，误差在 1e-9 内。下架后不能新装。在打包的 DSH 文件系统提供器中复核了课题切换 | [复算与版本记录](methods-api.md) |
| T7 | 同一稿件两轮返还、第三轮终稿结案。另稿补正、撤回、换导师重提。并发返还和撤回仅一方成功。模拟丢失回执后先查请求编号，无重复轮次 | [轮次测试](../tests/test_reviews.py)、[浏览器流程](../tests/panel.mjs) |
| T8 | 预留空间、容量限制、审计脱敏、备份损坏拦截均已测。隔离还原时旧会话失效，备份后停用、撤权与撤回不会重新开放。缺少最新依据时所有账号保持关闭。未在校园网、VPN 或异机完成验收 | [恢复测试](../tests/test_recovery.py)、[本机负载探针](../tools/load_probe.py) |

## 本机负载与隔离还原

使用独立临时实例和三名合成成员，分别记录列表、详情、下载与交接的请求数量、错误和 P95。对照审计事件和数据库完整性，不要使用在线数据做压力测试。负载结果与设备有关，请在目标环境独立测量。

按[运行手册](operations.md#备份与恢复)将备份还原到新目录，检查文件摘要、撤回记录及旧令牌。缺少可信的最新撤权依据时，所有账号应保持关闭。

## 复核命令

在仓库根目录运行。测试产物仅放在 `.tmp/`。浏览器验证使用本机 Chrome，完整 DSH 验证需要 Windows 已安装上述版本和 PowerShell 7。脚本为每次浏览器回归建立新服务、新账号和随机回环端口，结束后停止服务。

```powershell
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check ember tests examples tools
pnpm install --frozen-lockfile
uv run --locked python -m tools.verify_ui --dsh
uv run --locked python -m tools.load_probe --seconds 1800
```

仅测普通浏览器可运行 `pnpm test`。DSH Web 主面板截图在 `.tmp/dsh-pilot/alice.png`，浏览器截图在 `.tmp/panel/`，MCP 握手记录在 `.tmp/dsh-mcp-*/events.json`，负载结果在 `.tmp/load-*/metrics.json`。

### 单独复核 Teamwork

此项不属于应用运行依赖。以下命令仅在 Windows x64 的项目临时目录准备两个固定版本，禁止安装脚本和自动补装宿主依赖。探针加载插件的客户端模块，不需要在用户配置内安装插件。它启动临时社区服务器，用合成身份完成授权与移出测试，并关闭服务器。第三方包仍会保留在本地临时目录。

```powershell
New-Item -ItemType Directory -Force .tmp/tw-pilot | Out-Null
pnpm --dir .tmp/tw-pilot add --save-exact --ignore-scripts --config.auto-install-peers=false @dsh-teamwork/server-win32-x64@0.2.0 @dsh-teamwork/dsh-teamwork@0.40.2
uv run --locked python tools/probe_teamwork.py
```
