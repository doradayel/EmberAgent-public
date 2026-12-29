# EmberAgent

EmberAgent 帮科研团队管理数据版本、分享实验结果和跟踪论文送审记录。成员可以直接在浏览器里统计小型 CSV，也可以用自己的电脑运行 DeepSeek Harness（DSH）和实验脚本。每次共享前，成员选择要交给谁、交哪些文件，服务端复核接收人是否有权读取来源版本。

## 先用合成数据试一次

安装 [uv](https://docs.astral.sh/uv/) 和 Git。请在一个独立目录运行下面的命令。Windows 用户也可在克隆后双击 [demo.cmd](demo.cmd)。

~~~powershell
git clone https://github.com/doradayel/EmberAgent-public.git
Set-Location EmberAgent-public
uv run --locked python -m ember demo
~~~

打开 [本机课题组面板](http://127.0.0.1:8765/)。每次演示使用新的 `.tmp/demo-*` 目录，独立随机密码仅显示在启动窗口。按 Ctrl+C 停止。要保留本次进度，记下实例目录和密码，下次用 `uv run --locked python -m ember serve --root .tmp/demo-实际目录名` 启动。

1. 以 `alice` 登录，下载测站降雨样例 `v3` 的 `rain.csv` 到项目 `.tmp` 目录。运行 `uv run examples/stations.py .tmp/rain.csv .tmp/result.csv`，得到 4 个有效测站、1 个缺测站，均值 2.0 mm。点“分享成果”选择 `bob`，仅选 `result.csv`，填写运行说明和参数 `missing=-999`，核对来源后确认。第一次会因乙无权读取来源而失败。
2. 在另一浏览器窗口用 `mentor` 打开“数据授权”，为乙授予 `v3` 读取权。回到甲的窗口重新分享。用 `bob` 打开“成果快照”取回文件，随后可测试撤权、撤回和旧链接。
3. 在“实验知识”提交可公开的结论，用证据编号引用快照。导师审核后，乙可检索结论。“论文送审”只登记普通 Overleaf 项目地址、标签和意见。演示时可填写 `https://www.overleaf.com/project/000000000000000000000000`，无需打开链接。

演示使用虚构身份和论文链接。请勿填写个人密钥、上传研究原件或把演示服务直接暴露到公网。要复现包含网页统计和插件入口的演示，可运行 `uv run --locked python -m tools.plugin_demo`，详见[三角色操作指南](docs/offline.txt)。

## 网页、本机复算与插件

- **浏览器**　在[网页助手](docs/web.md)查看获准的 CSV、处理缺测值并导出统计结果。对话和写作需要管理员单独配置模型，默认关闭。
- **个人电脑**　在[DSH 面板](docs/dsh.md)确认只读授权，本机复算后选择文件分享。论文正文继续保存在 Overleaf，团队服务登记版本标签、接收人和返还意见。
- **可选插件**　在[插件目录](docs/plugins.md)了解接入方式。[论文数据核对](docs/paper-check.md)需要另行取得匹配的 PaperDataCheck 引擎。可在本机打开[报告示例](examples/paper-check/index.html)查看合成样例。

已经安装 DSH 0.3.0-rc.4 的 Windows 电脑可用 PowerShell 7 在另一个终端执行 `pwsh -File tools/dsh-profile.ps1`，打开命令输出的本机 DSH Web 地址，在侧栏进入“课题组”。脚本使用 pnpm 和项目内独立配置，不修改日用配置。

## 团队部署

![EmberAgent 技术方案。个人电脑经 HTTPS 访问团队服务，DSH 只读取数，原始版本由独立 Vault 固化，模型端点另行配置。](docs/architecture.png)

图中展示一种内网部署示例。绿色箭头表示经同一条 HTTPS 连接发起的只读取数请求，橙色虚线表示可选的网页模型。下方以合成样例 v3 演示从授权到撤权的过程。撤权无法收回已下载的副本。

| 任务 | 入口 |
| --- | --- |
| 管理账号、备份和恢复 | [运行手册](docs/operations.md) · [数据版本与存储](docs/data-api.md) |
| 配置团队 HTTPS 与客户端 | [部署模板](docs/campus.md) · [成员指南](docs/student.txt) |
| 复核知识、Skill 和送审 | [三人操作单](docs/field-guide.md) · [接口说明](docs/methods-api.md) |
| 开发、测试与打包 | [维护指南](docs/maintenance.md) · [验收清单](docs/acceptance.md) · [试点规格](docs/SPEC.md) |

仓库不含可登录的团队站点、账号清单、VPN 工具或客户端凭据。请将站点配置、客户端包和测试产物留在受保护的本机目录，不要将 `local/`、`.tmp/` 或已用过的工作区打包分发。

## 设计资料

[分布式共享调研](docs/DSH分布式共享调研.md) · [试点架构](docs/EmberAgent-试点架构-v0.2.png) · [团队共享方案](docs/团队共享方案.md) · [早期设想](docs/初步方案.md)

下图是早期原型中模拟导师查看送审记录的界面。[查看模拟学生界面](docs/DSH送审-学生.png)。

![DSH Web 插件在模拟导师身份下显示待审记录](docs/DSH送审-导师.png)
