# 本机科研工具插件

普通面板和 DSH 的“课题组”共用一个工具目录和一套本机任务接口。新工具可以在“科研工具”提供独立入口，也能把动作加入数据目录和论文送审。登录、项目成员关系、数据授权、成果快照和撤权始终由平台负责。

[第一个插件](paper-check.md)使用独立程序完成计算，不需要模型或助手连接。科研 Skill 仍然作为操作说明和方法材料管理。DSH 的面板插件继续负责嵌入课题组界面。用户下载的 ZIP、Skill 或项目数据均不能指定浏览器模块或任意执行命令。

## 接入另一个工具

1. **实现本机适配器**　参照 [paper_check.py](../tools/paper_check.py) 建立模块，在 [plugin_catalog.py](../tools/plugin_catalog.py) 的 `PLUGINS` 注册 [Plugin](../tools/plugin_host.py)。接口版本为 1。提供唯一的工具 ID、扩展名、平台条件、已批准版本列表、参数校验和运行函数。宿主只依赖标准库，额外依赖随独立引擎分发。
2. **核验版本**　审核引擎后，在 [Engine](../tools/plugin_engines.py) 固定版本、原 ZIP 的 SHA-256、唯一顶层目录和干净解压目录的 `tree_digest`。按优先顺序列出可用版本。目录检查覆盖文件名、相对位置、内容及空目录，顶层 `.tmp` 仅作引擎临时区。安装前验证原包，解压到新目录后验证内容，运行前再验。版本可并存，保留在清单里的已安装版本可切回。
3. **只处理确认过的输入**　`validate(options, files)` 拒绝未知选项。宿主把选择的文件复制到专用目录，随后调用 `run(job)`。用 `job.engine` 确定可执行文件，以参数数组调用 `run_process`，传入独立输出目录、取消事件和时限。核验新报告版本、退出状态和 `job.hashes`，返回 `Result(state, message, summary, outputs)`。状态可为 `done`、`partial` 或 `failed`。摘要是可序列化的有限数据，文件映射的值须为 `job.output` 直接子文件的路径。异常详情、原文和凭据不能写入面板错误提示。
4. **注册界面**　在 [plugin-catalog.js](../ember/static/plugin-catalog.js) 使用相同 ID、版本、输入类型和平台说明。声明动作及扩展位置。使用 `configure` 返回表单、可选挂载函数及 `prepare`，生成待确认的参数、额外输入文件和预览。可选的 `summary` 解释运行结果，`readReport` 在浏览器中校验并读取已有报告，`share` 提供用户主动发起的分享。通过 [ui.js](../ember/static/ui.js) 的 `h` 转义外部文本。
5. **将适配器加入分发清单**　补充 [campus_bridge.py](../tools/campus_bridge.py) 的 `ASSETS` 和 [build_student.py](../tools/build_student.py) 的 `MODULES`。发布新版客户端后，成员在各自电脑上选择是否安装引擎、在哪些项目启用。新增同类工具无需改送审、数据目录、DSH 插件或服务器数据库。

| 入口 | 使用条件 |
| --- | --- |
| 科研工具 | 所有已注册工具均展示安装及启停状态。提供 `readReport` 时可导入已有报告 |
| `reviews.beforeSubmit` | 按启用状态显示运行或阅读入口。工具不可用时保留原有送审操作 |
| `datasets.selection` | 获准读取的支持格式文件旁出现动作。确认前可调整选择 |

## 任务和数据边界

- [本机面板](../ember/static/plugins.js) 仅向同源回环地址的 `/_local/{project}` 发起 POST。宿主核查来源、启动器随机值和登录会话。该路径和携带本机标记的请求不能转发到团队站点。
- 先用 `list` 查看安装状态和当前会话任务，`enable` 管理启停与版本。原始 ZIP 交给 `/install/{plugin}`。成员确认文件后，`prepare` 返回一次性选取编号，本机输入逐个写入 `/upload/{selection}/{index}`。调用 `start` 后可用 `status`、`cancel`、`openResult`，放弃未启动的选取用 `discard`。
- [授权取数](../tools/plugin_inputs.py) 复用已登录的团队接口，普通面板与 DSH 均由本机宿主通过数据目录解析文件 ID，按流读取文件，再校验长度和摘要。取数和运行前后、查看和下载时核实来源。无需扩展 MCP 权限。报告以附件下载，分享另走定向成果快照。
- 每个启动器同时运行一个任务，保留最近 32 个任务的内存记录。界面按成员、项目和会话过滤。切换项目会清空当前视图。停用会停止对应项目的工具任务，退出会停止该会话的任务。已完成的报告保留在本机，撤权无法擦除已经保存的副本。
- Windows 进程树随任务停止，子进程只接收必要的系统和临时目录变量。宿主未提供操作系统级文件或网络沙箱。仅运行审核过的引擎，使用个人目录保管输出。

## 验证

用 `uv run --locked pytest -q --basetemp=.tmp/pytest-plugins` 运行回归。通用层测试覆盖注册、路径与版本、输入流、取消、退出、撤权和报告完整性。新增适配器应补充正常、部分完成、无可读输入、版本或文件摘要不一致等用例。再用[论文数据核对的双入口验证](paper-check.md#复验)和 `tools.verify_student` 验证分发包。测试用模拟账号和合成数据，勿将原包或生成的报告加入 Git。
