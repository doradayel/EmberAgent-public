# 在个人电脑上用 DSH 做一次降雨实验

**Windows 日常入口为 [campus-dsh.cmd](../campus-dsh.cmd)**。在同一块“课题组”面板里登录、授权助手、复算和选择分享。当前只支持合成样例，请勿填写模型密钥或上传真实资料。

图表与结果表选择分享、从证据起草、Skill 及多轮送审见[三人操作单](field-guide.md)。以下示例需要管理员已搭建[演示站点](campus.md)。

## 第一次用这台电脑

- 已验证 Windows、DeepSeek Harness 桌面安装包 `0.3.0-rc.4`、Chrome、PowerShell 7、uv 和 pnpm 10。安装包应位于当前用户的 `%LOCALAPPDATA%\Programs\DeepSeek Harness`。在仓库根目录先运行 `uv sync --locked`。启动器用 pnpm 离线链接项目内插件。
- 向运维人员取得已核验的 `server.txt` 和公开证书 `pilot.pem`，放入本项目的 `local/campus/`。普通成员无需 SSH、`admin.json` 或运维电脑的 VPN 文件。校外连接自己的校园 VPN。专用 VPN 工具的可选配置见[客户端说明](campus.md#windows-客户端)。
- 首次试用且账号没有可用密码时，在**已配置的运维电脑**运行 [campus-account.cmd](../campus-account.cmd)，给 `alice` 设置 12 至 256 位的个人密码。乙和导师分别使用 `bob`、`mentor`。这是模拟课题组的密码，与校园 VPN 和模型账号无关。设密会让对应账号的旧登录和令牌失效，已有密码请直接登录。

## 从取数到分享

1. 双击 [campus-dsh.cmd](../campus-dsh.cmd)，保留启动窗口。也可运行 `pwsh -NoProfile -File tools/campus.ps1 -Dsh`。浏览器打开独立 DSH Web，如有欢迎页点“继续”，按 Esc 跳过添加 API Key。请勿转发本机 DSH 链接。
2. 点左侧“课题组”，确认有“校内模拟环境”提示，用 `alice` 登录。核对右上角的成员编号，在顶部选择“降雨估计实验”。切换账号请先退出登录。
3. 打开“数据目录”，点“开始新实验”清空先前的来源记录。点“连接助手”，核对个人账号和当前项目，勾选同意后点“确认连接”。看到“已连接”后，甲初始可见 1 个版本，乙初始为 0 个。
4. 在“测站降雨样例”v3 的 `rain.csv` 旁点“在本机复算”。DSH 查询获准版本并读取该文件，本机用 [stations.py](../examples/stations.py) 排除 `-999`。应得到 4 个有效测站、1 个缺测站，均值 2.0 mm，最大值 4.2 mm。每次结果保存在 `local/dsh-work/member-…/project-…/stations-…/` 新目录中，弹窗显示完整路径。
5. 需要复核时点“选择分享文件”。面板预填来源、运行说明、代码版本、参数和 Skill。勾选接收人，复制结果路径到文件选择框，只选 `result.csv`。点“核对内容”，检查收件人、来源和文件。此时取消不会上传。点“确认并上传”才向服务器提交。
6. 若乙没有 v3 权限，服务器会拒绝分享。仅在项目负责人批准后，由负责人在“数据授权”授予乙相应版本的读取权。甲再核对并确认分享。乙在“成果快照”取回结果和说明。撤权会阻止再次下载，已保存的本地副本仍留在各自电脑上。
7. 用完可点“断开并吊销”单独停用助手。离开时点“退出登录”，等待回到登录页，再在启动窗口按 Ctrl+C 停止本次 DSH 和转发器。仅当本次单独启动了 VPN 时，再关闭对应 VPN。

## 断线和切换项目

- 遇到中断提示时先恢复网络，点“重新验证”。如果上传已提交但回执丢失，面板先查快照和暂存进度。看见“已核实，快照已发布”就无需再发。若中断发生在取得上传编号之前或已经关闭页面，先到“成果快照”核实。
- 切换项目会清除旧列表、预览和助手绑定。断网恢复或切换后需再次确认连接。若退出请求没有送达，服务端会话可能仍然有效，请联系运维核验。关闭网页无法保证远端注销。
- 若面板提示手动复制令牌，检查是否误用了 [campus.cmd](../campus.cmd) 或旧的独立终端命令。请从本页的个人入口打开 DSH，并在侧栏内操作。如果该次 DSH 中还有另一页面占用连接，先在原页面断开或退出，必要时停止这次 DSH 再重开。
- 本次 DSH 的配置、临时目录和本地状态在 `.tmp/dsh-session-*/`，启动器不读日用 DSH 配置，不给新进程传入模型密钥。个人复算目录在 `local/`，清理临时配置不会删除实验文件。使用不同 Windows 账号保护个人文件。目录分组和独立 DSH 配置无法隔离同一 Windows 用户下运行的其他程序。

## 连接如何工作

[启动器](../tools/dsh_client.py)使用随机回环端口。课题组面板和 MCP 请求都发往本机入口，[转发器](../tools/campus_bridge.py)用指定证书及主机地址验证校内 HTTPS。页面保留服务端登录页、环境提示和内容安全策略，加载本项目的界面模块。只允许本次 DSH Web 地址嵌入个人面板。服务端程序无需更新。

[面板](../ember/static/assistant.js)用当前登录会话签发当前项目的个人 MCP 令牌。它核对父窗口地址，插件核对发送窗口和来源，向 DSH 的已认证本机接口提交只读令牌。[宿主插件](../dsh-plugin/assistant.js)在内存中注册工具，按服务器授权查目录和读文件。复算仅接受已知合成样例，核对文件编号、来源版本、长度及 SHA-256。上传独立走本人确认的面板流程。MCP 没有分享、改原库或授权工具。

## 复核命令

在 Windows 项目根目录运行，端到端测试需另有 Chrome 和项目 Playwright。默认使用全新的本机合成实例及 `.tmp/` 工作区。最后一条仅在校园网或 VPN 已通时执行，只查已部署实例的登录页和匿名拒绝，不登录任何账号。

```powershell
uv sync --locked
pnpm install --frozen-lockfile
uv run --locked pytest -q
uv run --locked ruff check ember tests examples tools
pnpm exec node --test tests/dsh-assistant.mjs
uv run --locked python -m tools.verify_ui --dsh
uv run --locked python -m tools.verify_dsh
uv run --locked python -m tools.verify_dsh --campus
```

[端到端流程](../tests/dsh-flow.mjs)会修改临时账号授权，禁止将其指向已有实例。普通成员无需 SSH。
