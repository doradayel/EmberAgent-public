# EmberAgent 团队维护指南

新成员可以先用同一个样例复现权限差异，再选一个模块接手。独立复现的标准是能说明为什么学生甲能统计、学生乙最初看不见该版本，以及撤权后哪些副本还在。

## 先选入口

| 想做什么 | 从哪里开始 | 账号和数据 |
| --- | --- | --- |
| 三分钟了解流程 | 解压 Windows x64 离线包，打开 `Start.cmd`，看[操作步骤](offline.txt) | 启动窗口给出三个临时身份，每次重开都是独立实例 |
| 加入校内试用 | 解压授权分发的校内包，打开 `1-Panel.cmd`，看[说明](student.txt) | 用单独分配的科研账号，确认自己的课题。成员身份不自动授予数据权限 |
| 改代码或跑测试 | 克隆本仓库，从仓库根目录执行下方命令 | 全程用合成样例。克隆不带任何部署配置 |

GitHub 成员权限与科研账号分别管理。建议按任务开分支、提交小范围改动、由另一名维护者复核后合并。仓库不存试用名单、登录单、站点配置实值、科研原件和用过的客户端目录。

## 从干净的克隆开始

Windows 开发机准备 Git、uv、Node.js、pnpm 和 Chrome。Python 版本见 [.python-version](../.python-version)，前端包管理器版本见 [package.json](../package.json)。浏览器界面由 Python 直接提供，只有前端测试、DSH 和相关打包步骤用到 pnpm。

```powershell
git clone https://github.com/doradayel/EmberAgent-public.git
Set-Location EmberAgent-public
uv sync --locked
pnpm install --frozen-lockfile
uv run --locked python -m tools.plugin_demo
```

在启动窗口找 `alice` 的随机密码，登录后依次点“网页助手”“CSV 统计”“开始统计”。缺测标记保留 `-999`，`rain_mm` 应得到 4 个有效值、1 个缺测、均值 2.0 和最大值 4.2。退出后换 `bob`，同一份 CSV 应不可见。其余步骤见[三角色演示](offline.txt)。按 Ctrl+C 停止，再做回归。

```powershell
uv run --locked ruff check ember tools tests examples
uv run --locked pytest -q
pnpm exec node --test tests/dsh-assistant.mjs
pnpm test
```

浏览器回归使用本机回环服务和模拟模型。完整 DSH 联调另需 Windows DeepSeek Harness 和 PowerShell 7，按[个人入口](dsh.md)准备，运行 `uv run --locked python -m tools.verify_ui --dsh`。涉及权限变化的用例仅指向临时实例。

## 可以并行接手的工作

| 方向 | 先看这些代码 | 第一个可验证的任务 |
| --- | --- | --- |
| 网页与易用性 | [面板](../ember/static/app.js)、[网页助手](../ember/static/web.js)、[统计](../ember/web_csv.py) | 改进空目录的提示，验证无权限时不会显示文件名，手机宽度下仍可操作 |
| 身份与数据 | [身份](../ember/identity.py)、[授权与快照](../ember/data.py)、[存储](../ember/storage.py)、[固化](../ember/vault.py) | 用两个账号复现授权和撤权，确保旧下载链接也被拒绝 |
| 本机助手与插件 | [DSH](../dsh-plugin/assistant.js)、[只读 MCP](../ember/mcp.py)、[插件宿主](../tools/plugin_host.py) | 复算同一份样例，在分享前取消，检查没有产生快照。新插件按[接入说明](plugins.md)注册 |
| 研究协作 | [知识、Skill 与交接](../ember/methods.py)、[送审](../ember/reviews.py) | 验证结论可查而受限证据不可见，验证非本轮审阅者打不开私稿记录 |
| 打包与运维 | [离线包](../tools/build_offline.py)、[校内包](../tools/build_student.py)、[部署文件](../deploy/campus/)、[验收清单](acceptance.md) | 从干净克隆重建发布包，在没有开发工具的环境解压试跑，登记摘要和测试范围 |

建议第一次讨论就确定每个方向的维护人与复核人。反馈注明入口、操作系统、模拟角色、复现步骤、预期和实际现象。提交时附相关测试结果、影响的数据和回退办法。截图请裁掉登录信息与个人路径。

## 沿技术图追一次请求

1. **会话与入口**　普通浏览器可直连受信任的 HTTPS 站点。校内便携包在本机转发并校验证书。Nginx 处理来源限制和限流，再转到回环地址上的 API。DSH 经用户确认取得只读、限项目的令牌，不能用它调用写接口。
2. **发布与统计**　维护人核对候选文件并确认发布。校内 API 通过 Unix 套接字请独立 Vault 固化版本，原件目录对 API 只读。SQLite 记录角色、授权、证据关系和审计，原件与成果文件另存。网页统计在服务器执行，个人 DSH 在自己的电脑上复算。
3. **复核与退出**　选择要分享的文件、来源与接收人，预览确认后才创建快照。服务端复核来源授权，后续撤权可阻止继续下载，已落地文件仍需另行管理。论文主稿留在 Overleaf，送审登记链接、标签和意见，外站邀请需另行撤销。
4. **可选扩展**　网页对话与写作使用[单独模型配置](web.md)，默认不启用模型。论文核对依赖另发的 [PaperDataCheck](paper-check.md)，原稿与完整报告留在本机。示例使用内置账号，无需 Teamwork。

## 重建演示包

在 Windows x64 上准备[嵌入式运行时](campus.md#运维重打包)一节中的 Python ZIP，放入项目 `.tmp/`。只做离线演示时不需要校内证书、DSH 或运维配置。

```powershell
uv run --locked python -m tools.build_offline
Get-FileHash -Algorithm SHA256 -Path local/releases/EmberAgent-Offline-*.zip
```

构建器校验嵌入包，用 uv 按锁文件校验发行包，只收集列明的应用文件、依赖、运行时、图与说明。输出在 `local/releases/`。核对摘要，将新包解压到独立目录，逐项复现上面的三角色操作。校内客户端使用[另一套构建和验证步骤](campus.md#运维重打包)，内含私网地址和公开证书，只分发给已获准成员。

## 维护团队站点

查看[部署模板](campus.md)和[现场操作单](field-ops.md)。推送源码不会部署。升级前核对当前版本、备份和回退计划，先在隔离实例验证。已有站点不要重跑首次初始化脚本。更换版本时核对账号、授权、资料和审计记录是否保留。

分别检查内网和 VPN 两条路径。模型、论文、异机备份告警和多台成员电脑的联测均需单独核验，参见[验收清单](acceptance.md)。
