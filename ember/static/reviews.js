import {
  h, path, state, api, post, person, colleagues, role, date, page, modal, notice,
  hint, icon, tag, button, add, field, input, area, pair, select, check, empty, Failure,
} from './ui.js'
import { pluginActions, openPlugin } from './plugins.js'
import { evidence } from './data.js'

const status = {
  pending: '待审', returned: '已返还', correction: '已退回补正', withdrawn: '已撤回', closed: '已结案',
}
const actionLabel = { return: '返还', correct: '退回补正', withdraw: '撤回送审', close: '确认终稿' }
const warning = '撤回送审不会取消 Overleaf 授权。'
const endpoint = item => '/reviews/' + path(item.paper_id) + '/' + item.round

async function send(url, body) {
  // A lost response does not imply a failed write. Never create a second request ID on retry.
  state.retry = async () => {
    const list = await api('/reviews')
    state.retry = null
    if (list.some(row => row.request_ids.includes(body.request_id))) {
      return notice('已核实，上一次操作已完成。')
    }
    modal('核对送审结果', h`<p>当前可见记录中未查到上一次操作，是否沿用原请求编号重试？</p>`, {
      submit: '重试', onSubmit: () => send(url, body),
    })
  }
  const result = await post(url, body)
  await state.saved('第 ' + result.round + ' 轮 · ' + status[result.status])
}

function submit(item) {
  const mentors = colleagues().filter(m => m.roles.includes('mentor'))
  const request_id = crypto.randomUUID()
  modal(item ? '再次送审 · 第 ' + (item.round + 1) + ' 轮' : '新稿送审', h`
    ${hint('先在 Overleaf 邀请导师编辑，标记送审版本。此处只登记送审信息。')}
    ${field('论文标题', input('title', item?.title))}
    ${field('Overleaf 普通项目地址', input('url', item?.url, 'https://www.overleaf.com/project/…', 512))}
    <div class="split">
      ${field('指定导师', select('mentor', mentors, item?.mentor))}
      ${field('送审版本标签', input('label', '', '与原项目标签一致', 120))}
    </div>
    ${field('请导师审阅的问题', area('question'))}
    ${field('定向快照证据编号（可选）', h`<input name="evidence" placeholder="EV-…" maxlength="19">`)}
    <small>仅引用已分享给本轮导师的快照，撤回送审不会同时撤回快照。</small>
    ${check('已邀请指定导师，并核对项目地址和版本标签。', 'invited')}
  `, {
    submit: '提交送审',
    async onSubmit(form) {
      form.delete('invited')
      const code = form.get('evidence').trim().toUpperCase()
      form.delete('evidence')
      if (code) {
        if (!/^EV-[0-9A-F]{16}$/.test(code)) throw new Failure(422, '请填写完整的证据编号。')
        const { kind, object } = await api('/evidence/' + path(code))
        if (kind !== 'snapshot' || object.author !== state.user.id ||
            !object.recipients.includes(form.get('mentor'))) {
          throw new Failure(422, '请使用本人已发给指定导师的快照。')
        }
        if (object.parameters.startsWith('送审标签 ') && object.parameters !== '送审标签 ' + form.get('label').trim()) {
          throw new Failure(422, '快照的送审标签与本轮不一致，请核对稿件版本。')
        }
        const question = form.get('question').trim() + '\n\n复核证据 ' + code
        if (question.length > 4000) throw new Failure(422, '审阅问题过长，请为证据编号预留空间。')
        form.set('question', question)
      }
      return send('/reviews', { ...Object.fromEntries(form), request_id, paper_id: item?.paper_id })
    },
  })
}

function decide(action, item) {
  const label = actionLabel[action]
  const withdraw = action === 'withdraw'
  const correction = action === 'correct'
  const final = action === 'close'
  const request_id = crypto.randomUUID()
  modal(label, h`<h3>${item.title}</h3><p>第 ${item.round} 轮 · ${item.label}</p>
    ${withdraw ? hint(warning) : h`
      ${!correction && field(final ? '最终版本标签' : '返还版本标签', input('result_label', '', '', 120))}
      ${field(correction ? '补正原因' : final ? '通过意见' : '返还意见', area('comment'))}
      ${!correction && check(final ? '已核对最终标签，结案后不能再送审。' : '已在 Overleaf 核对并标记返还版本。')}
    `}`, {
    submit: label, danger: withdraw || final,
    onSubmit(form) {
      form.delete('checked')
      return send(endpoint(item) + '/' + action, { ...Object.fromEntries(form), request_id })
    },
  })
}

function card(item, i, latest) {
  const code = item.question.match(/\n\n复核证据 (EV-[0-9A-F]{16})$/)?.[1]
  const mine = item.author === state.user.id
  const pending = item.status === 'pending'
  return h`<article>
    <div class="line">
      <div class="title">${tag(status[item.status], pending ? 'amber' : item.status === 'closed' ? 'green' : '')}
        <h3>${item.title}</h3></div>
      <small>第 ${item.round} 轮</small>
    </div>
    <div class="byline">${person(item.author)} ${icon('arrow')} ${person(item.mentor)}
      <time>${date(item.created_at)}</time></div>
    <dl>${pair('送审标签', item.label)}${pair('审阅问题', item.question)}
      ${item.result_label && pair('返还标签', item.result_label)}
      ${item.comment && pair('导师意见', item.comment)}
    </dl>
    <div class="line">
      <a href="${item.url}" target="_blank" rel="noopener noreferrer">打开 Overleaf ${icon('arrow')}</a>
      <div class="actions">
        ${code && button('evidence', '查看复核证据', i)}
        ${pending && mine && button('withdraw', '撤回送审', i, 'red')}
        ${pending && !mine && [
          button('correct', '退回补正', i), button('close', '确认终稿', i), button('return', '返还', i, 'primary'),
        ]}
        ${mine && !pending && item.status !== 'closed' && latest && button('again', '再次送审', i, 'primary')}
      </div>
    </div>
  </article>`
}

export async function reviews(q = '', filter = 'all') {
  const list = await api('/reviews')
  const latest = new Map()
  for (const r of list) latest.set(r.paper_id, Math.max(r.round, latest.get(r.paper_id) || 0))
  const rows = list.filter(r => {
    if (filter === 'mine' && r.author !== state.user.id) return false
    if (filter === 'waiting' && (r.mentor !== state.user.id || r.status !== 'pending')) return false
    return [r.title, r.label].some(s => s.toLowerCase().includes(q.toLowerCase()))
  })
  const tab = (id, name) => button(id, name, '', filter === id ? 'selected' : '')
  page('每轮仅作者和指定导师可见。' + warning, [
    await pluginActions('reviews.beforeSubmit'), add('新稿送审'),
  ], [
    role('mentor') && h`<div class="actions">${tab('all','全部记录')}${tab('mine','我的送审')}${tab('waiting','待我审阅')}</div>`,
    rows.length ? rows.map((r, i) => card(r, i, r.round === latest.get(r.paper_id))) :
      empty('暂无送审记录', '在 Overleaf 邀请指定导师后，即可发起送审。'),
  ], async (action, i, target) => {
    if (action === 'plugin') return openPlugin(target.dataset.plugin)
    if (action === 'new') return submit()
    if (['all', 'mine', 'waiting'].includes(action)) return reviews(q, action)
    const fresh = await api(endpoint(rows[i]))
    if (fresh.status !== rows[i].status) return state.saved('该轮状态已更新，请核对。')
    if (action === 'evidence') {
      const code = fresh.question.match(/\n\n复核证据 (EV-[0-9A-F]{16})$/)?.[1]
      if (code) return evidence(code)
      return
    }
    if (action === 'again') return submit(fresh)
    decide(action, fresh)
  }, { q, placeholder: '搜索论文标题或送审标签', run: value => reviews(value, filter) })
}
