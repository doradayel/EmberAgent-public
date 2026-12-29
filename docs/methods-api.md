# 方法复用、交接和送审

试点采用科研服务自己的课题目录。未将任何草稿、附件、私稿信息同步到 Teamwork。以下步骤使用本机的合成账号和可重建样例。

## 先跑一遍

在仓库根目录启动 `uv run python -m ember demo`，保留终端中本次生成的个人密码，用不同浏览器上下文分别登录 `alice`、`mentor`、`bob`。

1. 甲在“实验知识”提交问题、结论或失败原因、适用条件和可公开的复现步骤。受限证据仅填不透明的 `EV-…` 编号，服务器会检查提交人的读取权。甲更正时要再走一次审核，旧版独立保留。
2. 导师用审核人身份核对读者、标题、正文和历史版本，确认能给全课题看再发布。审核人需要看证据时另行申请读取权。乙在发布后打开结论，点击编号时会重新检查原对象权限。
3. 甲在“科研 Skill”选择 [降雨清洗示例](../examples/rainfall-clean/) 里的 `SKILL.md`、`clean.py`、`sample.csv` 三个文件，正文写明用途、输入输出、依赖、联网和文件访问。示例用独立的公开合成表，不能将需授权的原库文件塞进安装包。
4. 导师检查脚本、依赖、文件及网络访问、样例和 `SKILL.md` 的 YAML 头。确认有有效的 `name` 和 `description` 后再发布。服务器检查包结构、文件类型和大小。人工审核承担内容脱敏和代码行为检查。
5. 乙在“检查并下载”核对内容，记下条目编号和版本。需要项目内安装时运行下列命令，按提示确认并输入密码。脚本重新登录、下载当时仍获批的版本、退出，再写入该课题目录。不会自动运行其中的代码。

```powershell
$id = Read-Host "Skill 条目编号"
uv run examples/install_skill.py --origin http://127.0.0.1:8765 --project lab --workspace . --username bob --id $id --version 1
uv run ".dsh/skills/ember-$id/clean.py"
```

这里的 `.` 仅用于在此仓库内复现演示。实际使用时指定专属的课题仓库根目录，或选没有 Git 祖先的独立目录并在该目录启动 DSH。校内服务须用 HTTPS，内网 CA 可通过 `--ca` 指定。安装目录为 `<课题根>/.dsh/skills/ember-<编号>/`，本地版本记录在 `.ember-version.json`。安装程序用 `.ember/project.json` 核对服务器和课题绑定。换用旧版号可回退，替换前的目录会保留在课题根下的 `.ember/previous-*` 中。下架会关闭该版本的下载入口，成员仍须自行移除本机的已安装版和留存副本。

本机 DSH 0.3.0-rc.4 安装包中，`@deepseek-ai/dsh-skill-filesystem/src/discover.ts` 第 150 至 186 行会从工作目录向上查找最近的 `.git`，没有则用当前目录。项目下的 `.dsh/skills` 优先于 `.agents/skills`。该包的 `src/index.ts` 第 382 至 383 行把 `DSH_AGENTS_HOME` 视为用户级来源，因此安装器不改该变量。安装到课题目录只限制发现范围，脚本仍然拥有当前用户对文件和网络的权限。

## 接口

路径均相对于 `/api/projects/{project}`，每次请求须附上本人的有效会话。未特别标注的写操作使用 POST 和 JSON。权限或状态错误不回显条目或私稿内容。

| 路径 | 用途及字段 |
| --- | --- |
| `GET /methods?q=…`、`GET /methods/{id}/{version}` | 检索本人可读的历史或取指定版本。普通成员只见已发布内容，作者和审核人可见待审、退回记录及审核意见 |
| `/methods` | `kind` 取 `knowledge` 或 `skill`，填写 `title`、`body`，可选 `evidence` 编号数组。更正带原 `id`。Skill 的 `files` 为文件名到 UTF-8 文本的映射，须含 `SKILL.md`。单层目录，至多 16 个文件，共 256 KiB，限 md、txt、py、csv、json、toml |
| `/methods/{id}/{version}/{action}` | 其他审核人通过用 `approve` 加 `checked: true`，退回用 `reject` 加 `comment`。对已发布 Skill 可用 `retire` 下架该版 |
| `GET /methods/{id}/{version}/download` | 返回已发布 Skill 的 ZIP，包注释记录课题、条目和版本。审核时从详情接口查看文件 |
| `GET /tasks`、`POST /tasks` | 查询本课题的普通交接或新建。新建填 `title`、`body`、`assignee`。本课题的研究成员均能阅读，勿放受限信息 |
| `/tasks/{id}/{action}` | `reply` 填回复 `body`。当前接手人可用 `transfer` 指定新 `assignee`，或用 `complete` 填结论 `body` |
| `GET /reviews?q=…`、`GET /reviews/{paper_id}/{round}` | 按轮次查本人可见的稿件。每条 `request_ids` 仅列操作者本人已成功的请求编号 |
| `/reviews` | `request_id`、`mentor`、`title`、`url`、`label`、`question`。初次省略 `paper_id`，再次送审带原编号 |
| `/reviews/{paper_id}/{round}/{action}` | 各操作均需 `request_id`。导师用 `correct` 加 `comment` 退回补正，用 `return` 或 `close` 加 `result_label` 和 `comment` 返还或结案。作者用 `withdraw` 撤回 |

每次送审操作生成新的请求编号。断线后先查状态，重试同一操作时复用原编号和原载荷。出现 `409` 时刷新。每轮只有作者及该轮指定导师可见，撤回后只留给作者。普通项目地址默认为 `https://www.overleaf.com/project/<24 位十六进制编号>`。部署时可用 `EMBER_OVERLEAF_HOST` 指定一个受信任的主机名和可选端口。服务不连接 Overleaf。邀请、标签和版本比对需要师生在原项目中核对。撤回送审不会取消 Overleaf 授权。

## 本机验收记录

运行 `uv run pytest tests/test_methods.py tests/test_reviews.py -q` 可复核以下结果。使用临时 SQLite 数据库、应用真实鉴权、合成样本和虚构标签，不访问真实论文。

| 测试 | 核验结果 |
| --- | --- |
| T5 | 甲不能自审。草稿、退回版和审核意见对普通成员不可见。撤销乙的数据授权后证据返回 403，已审知识仍可读。甲停用后乙仍能查看已发布的两个历史版本。普通事项完成了回复、转交和结案 |
| T6 | 乙安装 v1、升级到 v2、回退到 v1。复算与甲一致，4 行有效数据，均值 8.125 mm，种子 42 的 1,000 次重抽样标准误 3.7489827699403087 mm，绝对误差容限 1e-9。下架 v1 后无法再下载，v2 仍可用 |
| T7 第一稿 | 第 1 轮 `student-v1` 返还 `review-v1`，第 2 轮 `student-v2` 返还 `review-v2`，第 3 轮 `student-v3` 以 `review-v3` 结案。重复提交没有增加轮次，结案后新提交返回 409 |
| T7 其他稿件 | 另稿依次补正、撤回、更换导师重提，原导师无法查看撤回轮或新导师轮。并发撤回与返还只有一方写入，另一方收到 409。未实测真实 Overleaf 邀请、标签保存和取消授权 |

另做了两次本机检查。先在独立回环服务上用安装程序完成登录、下载和退出，校验三个文件与送审内容逐字节一致。随后直接调用本机 DSH 0.3.0-rc.4 随附的 `FileSystemSkillProvider.list/get`，在同一实例中依次查询安装课题、空白对照课题、安装课题子目录和对照课题。仅安装课题及其子目录发现了 `rainfall-clean`，来源为 `project-dsh`，且成功加载指令正文。检查使用临时用户根，未发起模型请求，尚未验证不同电脑上的实际会话。
