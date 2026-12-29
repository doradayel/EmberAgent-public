import {
  h, path, state, api, post, Failure, download, role, person, colleagues, date, page, modal, dismiss,
  hint, icon, tag, button, add, field, input, area, select, check, empty,
} from './ui.js'
import { evidence } from './data.js'

const labels = { pending: '待审核', published: '已发布', rejected: '已退回', retired: '已下架' }
const actions = { approve: '审核通过', reject: '退回修改', retire: '下架版本', download: '下载此版本' }
const endpoint = item => '/methods/' + path(item.id) + '/' + item.version
const warning = '项目成员可阅读公开内容。请勿包含受限数据名称、结果、路径、密钥、私人对话或论文送审信息。'

function contents(files) {
  return Object.entries(files || {}).map(([name, text]) =>
    h`<details><summary>${name}</summary><pre>${text}</pre></details>`)
}

async function prepare(form, previous) {
  const data = {
    id: previous?.id, kind: state.tab, title: form.get('title'), body: form.get('body'),
    evidence: form.get('evidence').split(/[,，\s]+/).filter(Boolean),
  }
  if (data.kind === 'skill') {
    const files = form.getAll('files')
    if (files.length > 16 || files.reduce((n, f) => n + f.size, 0) > 262144) {
      throw new Failure(413, '最多 16 个文件，合计不超过 256 KiB。')
    }
    if (new Set(files.map(f => f.name.toLowerCase())).size !== files.length) {
      throw new Failure(422, '文件名不能重复。')
    }
    const decoder = new TextDecoder('utf-8', { fatal: true })
    try {
      data.files = Object.fromEntries(await Promise.all(files.map(async f => [f.name, decoder.decode(await f.arrayBuffer())])))
    } catch {
      throw new Failure(422, '请检查每个文件是否为 UTF-8 文本。')
    }
  }
  return data
}

export function proposeKnowledge(code) {
  propose(undefined, code)
}

function propose(previous, code) {
  const skill = !code && state.tab === 'skill'
  let data
  modal(previous ? '提交更正版本' : code ? '起草实验知识' : '提交' + state.title, h`
    ${hint(warning)}
    ${field('标题', input('title', previous?.title))}
    ${field(skill ? '用途、输入输出、依赖、联网及文件访问' : '问题、结论或失败原因、适用条件、复现步骤',
      area('body', previous?.body, skill ? '写明运行前提和脚本行为' : '说明同伴如何独立复现', 6, 12000))}
    ${field('证据编号（可选，多个用空格分隔）', h`<input name="evidence" value="${code || previous?.evidence.join(' ')}" placeholder="EV-…">`)}
    ${skill && field('上传含 name、description 的 SKILL.md 与脚本、样例等 UTF-8 文本，合计不超过 256 KiB',
      h`<input type="file" name="files" accept=".md,.py,.csv,.txt,.toml,.json" multiple required>`)}
  `, {
    submit: '提交审核',
    async preview(form) {
      data = await prepare(form, previous)
      if (code) data.kind = 'knowledge'
      return h`<h3>${data.title}</h3><p class="prose">${data.body}</p>
        <code>${data.evidence.join(' ')}</code>${contents(data.files)}${hint(warning)}`
    },
    async onSubmit() {
      await post('/methods', data)
      await state.saved('已提交，等待项目审核人核对。', skill ? 'skill' : 'knowledge')
    },
  })
}

async function moderate(item, action) {
  const record = await api(endpoint(item))
  const skill = item.kind === 'skill'
  const get = action === 'download'
  if (record.status !== item.status) return state.saved('条目状态已更新，请核对。')
  modal(actions[action], h`
    <h3>${item.title} · v${item.version}</h3><p class="prose">${record.body}</p>
    ${contents(record.files)}
    ${get && hint('仅安装到当前项目“' + state.project.name + '”目录。脚本仍可能以你的权限访问本机文件和网络。')}
    ${get && h`<p>项目编号 <code>${state.project.id}</code> · 条目编号 <code>${item.id}</code> · 版本 ${item.version}</p>`}
    ${get && check('已检查内容和脚本，确认下载此版本。')}
    ${action === 'retire' && hint('下架后不能再下载此版本。请另行通知成员停用或移除本地副本。')}
    ${action === 'reject' && field('退回原因', area('comment'))}
    ${action === 'approve' && check('已核对读者范围、脱敏和历史版本。' + (skill ? '已检查脚本、依赖、联网、文件访问和样例。' : ''))}
  `, {
    submit: actions[action], danger: action === 'retire',
    async onSubmit(form) {
      if (get) {
        await download(endpoint(item) + '/download', 'ember-' + item.id + '-v' + item.version + '.zip')
        return dismiss()
      }
      await post(endpoint(item) + '/' + action, { checked: form.has('checked'), comment: form.get('comment') })
      await state.saved('条目状态已更新。')
    },
  })
}

export async function methods(q = '') {
  const list = (await api('/methods?q=' + path(q))).filter(item => item.kind === state.tab)
  const skill = state.tab === 'skill'
  const description = skill ? '核对依赖和访问范围后，按版本下载到当前项目。回退时重新选择历史版本。' :
    '发布后本项目成员均可阅读。证据编号不授予访问权，打开时单独核验。'
  page(description, add(skill ? '提交 Skill' : '提交知识'), list.length ? list.map((item, i) => {
    const mine = item.author === state.user.id
    const pending = item.status === 'pending'
    const reviewer = role('reviewer') && !mine
    return h`<article>
      <div class="title">${tag(labels[item.status], pending ? 'amber' : item.status === 'published' ? 'green' : '')}
        <h3>${item.title}</h3>${tag('v' + item.version)}</div>
      <div class="byline">${person(item.author)}<time>${date(item.created_at)}</time>
        ${item.reviewer && '审核 · ' + person(item.reviewer)}</div>
      <p class="prose">${item.body}</p>
      ${item.comment && h`<p class="prose">审核意见 · ${item.comment}</p>`}
      <div class="line">
        <div class="actions">${item.evidence.map(code => h`<button class="mono" data-action="evidence"
          data-code="${code}">${icon('lock')}${code}</button>`)}</div>
        <div class="actions">
          ${mine && !pending && button('revise', '更正', i)}
          ${pending && reviewer && [button('reject', '退回修改', i), button('approve', '核对并发布', i, 'primary')]}
          ${skill && item.status === 'published' && [
            reviewer && button('retire', '下架版本', i, 'red'), button('download', '检查并下载', i),
          ]}
        </div>
      </div>
    </article>`
  }) : empty('暂无' + state.title, '提交后由其他审核人核对并发布。'),
  (action, i, target) => {
    if (action === 'new') return propose()
    if (action === 'evidence') return evidence(target.dataset.code)
    if (action === 'revise') return propose(list[i])
    return moderate(list[i], action)
  }, { q, placeholder: '搜索标题或正文', run: methods })
}

const taskActions = { new: '新建交接', reply: '回复', transfer: '转交', complete: '完成' }

export async function tasks() {
  const list = await api('/tasks')
  page('普通事项面向本项目成员。受限证据和私稿请使用单独入口。', add('新建交接'),
    list.length ? list.map((item, i) => {
      const open = item.status === 'open'
      return h`<article>
        <div class="title">${tag(open ? '待处理' : '已完成', open ? 'amber' : 'green')}<h3>${item.title}</h3></div>
        <div class="byline">${person(item.author)} ${icon('arrow')} ${person(item.assignee)}
          <time>${date(item.created_at)}</time></div>
        <p class="prose">${item.body}</p>
        ${item.replies.map(r => h`<blockquote>
          <div class="byline">${person(r.author)} · ${taskActions[r.action]} <time>${date(r.created_at)}</time></div>
          <p class="prose">${r.body}</p>
        </blockquote>`)}
        ${open && h`<div class="actions">${button('reply', '回复', i)}
          ${item.assignee === state.user.id && [button('transfer', '转交', i), button('complete', '完成', i, 'primary')]}
        </div>`}
      </article>`
    }) : empty('暂无协作事项', '围绕复核问题创建交接，记录接手人和结论。'),
    (action, i) => {
      const start = action === 'new'
      const transfer = action === 'transfer'
      modal(taskActions[action], h`
        ${hint(warning)}
        ${start ? field('任务标题', input('title')) : h`<strong>${list[i].title}</strong>`}
        ${(start || transfer) && field('接手人', select('assignee', colleagues()))}
        ${field(start ? '获准共享的材料与复核问题' : action === 'complete' ? '结论' : transfer ? '转交说明' : '回复内容',
          area('body', '', '', 4, 12000))}
      `, {
        submit: taskActions[action],
        async onSubmit(form) {
          await post(start ? '/tasks' : '/tasks/' + path(list[i].id) + '/' + action, Object.fromEntries(form))
          await state.saved('交接记录已更新。')
        },
      })
    })
}
