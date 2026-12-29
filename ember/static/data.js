import {
  $, h, path, state, api, post, Failure, download, role, person, colleagues, date, bytes,
  page, modal, hint, icon, tag, button, add, field, input, area, pair, check, empty, notice,
} from './ui.js'
import { embedded, connectAssistant, revokeAssistant, assistantControls, canRun, runSample } from './assistant.js'
import { pluginActions, openPlugin } from './plugins.js'

const version = data => data.dataset + ' · ' + data.version
const source = data => h`<span class="mono">${data.evidence}</span>`
const snapshotSummary = item => h`<div class="byline">${person(item.author)} ${icon('arrow')}
  ${item.recipients.map(person).join('、')} <time>${date(item.created_at)}</time></div>`
const run = item => h`<dl>
    ${pair('来源版本', (item.source_versions?.map(version) ?? item.sources).join('、'))}
    ${pair('代码版本', item.code)}
    ${pair('运行参数', item.parameters)}
    ${pair('Skill', item.skills)}
  </dl>`

function files(item, index, catalog = false, extra) {
  return h`<div class="files">${item.files.map((f, i) => h`<div class="file">
    ${icon('reviews')}<div class="name"><strong>${f.name}</strong>
      <details><summary>${bytes(f.size)} · SHA-256</summary><code>${f.sha256}</code></details></div>
    <div class="actions">
      ${extra?.(f, index, i)}
      ${catalog && canRun(item, f) && h`<button type="button" data-action="run" data-i="${index}" data-file="${i}">在本机复算</button>`}
      ${catalog && window.self === window.top && /\.csv$/i.test(f.name) && f.size <= 1048576 &&
        h`<button type="button" data-action="web" data-i="${index}" data-file="${i}">${icon('chart')}服务器统计</button>`}
      <button type="button" data-action="preview" data-i="${index}" data-file="${i}">预览</button>
      <button type="button" data-action="download" data-i="${index}" data-file="${i}">${icon('download')}下载</button>
    </div>
  </div>`)}</div>`
}

async function read(item, action, target) {
  const file = item.files[Number(target.dataset.file)]
  const url = '/files/' + path(file.id)
  const { signal } = state.controller
  if (action === 'download') await download(url, file.name)
  else {
    const blob = await api(url + '?preview=true', { binary: true })
    const text = await blob.text()
    if (signal.aborted) return
    const binary = /[\x00-\x08\x0e-\x1f]/.test(text)
    modal(file.name, h`<p>${bytes(file.size)} · UTF-8 文本预览，最多显示前 4 KiB。</p>
      <pre>${binary ? '此文件包含二进制内容，请下载后在本地查看。' : text}</pre>`, {
      submit: '下载文件', onSubmit: () => read(item, 'download', target),
    })
  }
  if (!signal.aborted) {
    if (item.dataset) state.sources.add(item.id)
    for (const id of item.sources || []) state.sources.add(id)
  }
}

export async function evidence(id) {
  const { kind, object } = await api('/evidence/' + path(id))
  modal('证据 · ' + id, h`${kind === 'dataset' ? h`<h3>${version(object)}</h3>` :
    h`${snapshotSummary(object)}<p class="prose">${object.notes}</p>${run(object)}`}
    ${files(object, 0)}`, { onAction: (action, i, target) => read(object, action, target) })
}

function manualToken() {
  const revoke = button('revoke', '吊销本会话令牌', '', 'red')
  const warning = hint('仅复制到本机 DSH 的凭据配置，切勿粘贴到对话或分享给他人。只读 MCP 连接不会调用模型。')
  const lifetime = h`<p>令牌只授予当前项目的只读访问权。退出登录后失效，再次申请会替换本会话旧令牌。</p>`
  async function onAction(action, i, target) {
    if (action === 'revoke') {
      await api('/mcp-token', { method: 'DELETE' })
      return state.saved('已吊销本会话的助手令牌。')
    }
    const input = $('#' + action)
    input.select()
    try {
      await navigator.clipboard.writeText(input.value)
      target.textContent = '已复制'
    } catch {
      target.textContent = '请按 Ctrl+C'
    }
  }
  modal('连接助手', h`
    ${warning}${lifetime}
    ${check('已确认本机 DSH 的模型端点和允许外发的内容。')}
    <div class="actions">${revoke}</div>`, {
    submit: '签发个人令牌', onAction,
    async onSubmit() {
      const { token, expires, endpoint } = await post('/mcp-token')
      const time = date(typeof expires === 'number' ? expires * 1000 : expires)
      const row = (id, label, value) => field(label, h`<div class="copy">
        <input id="${id}" value="${value}" readonly spellcheck="false" autocomplete="off">
        ${button(id, '复制')}</div>`)
      modal('个人只读 MCP 连接', h`
        ${warning}
        ${row('endpoint', '服务地址', location.origin + endpoint)}
        ${row('token', 'Bearer 令牌 · 仅本次显示', token)}
        <p>有效期至 ${time}。关闭窗口后无法再次查看。</p>
        ${lifetime}<div class="actions">${revoke}</div>`, { onAction })
    },
  })
}

async function draft(item) {
  const { proposeKnowledge } = await import('./methods.js')
  await api('/evidence/' + path(item.evidence))
  proposeKnowledge(item.evidence)
}

export async function datasets(q = '') {
  const list = await api('/datasets?q=' + path(q))
  const extra = await pluginActions('datasets.selection')
  page('仅列出你获准读取的版本。预览或下载的版本会预填到本次实验。', [
    assistantControls(q ? undefined : list.length), button('reset', '开始新实验'), add('分享成果'),
  ], list.length ? list.map((item, i) => h`<article>
    <div class="line"><div class="title"><i>${icon('data')}</i><h3>${item.dataset}</h3>
      ${tag(item.version, 'green')}</div>${source(item)}</div>
    <p>${item.reason}</p>${files(item, i, true, extra)}
    ${button('draft', '据此起草知识', i)}
  </article>`) : empty(q ? '没有匹配的版本' : '暂无可读取的数据', '请联系项目负责人核对版本授权。'),
  async (action, i, target) => {
    if (action === 'plugin') return openPlugin(target.dataset.plugin, list[i].files[Number(target.dataset.file)])
    if (action === 'draft') return draft(list[i])
    if (action === 'new') return share()
    if (action === 'connect') return embedded ? connectAssistant() : manualToken()
    if (action === 'disconnect') return revokeAssistant()
    if (action === 'run') return runSample(list[i].files[Number(target.dataset.file)].id, share)
    if (action === 'web') return state.go('web', state.project.id, list[i].files[Number(target.dataset.file)].id)
    if (action === 'reset') {
      await api('/mcp-sources', { method: 'DELETE' })
      state.sources.clear()
      return notice('已开始新实验，之前的来源不再预填。')
    }
    return read(list[i], action, target)
  }, { q, placeholder: '搜索数据集或版本', run: datasets })
}

function boxes(name, options, selected = new Set()) {
  if (!options.length) return h`<p>暂无可选项，请先核对项目成员和版本授权。</p>`
  return h`<div class="checks">${options.map(item => h`<label class="check">
    <input type="checkbox" name="${name}" value="${item.id}" ${selected.has(item.id) && 'checked'}>
    ${item.name}</label>`)}</div>`
}

async function share(record) {
  const list = await api('/datasets')
  const options = list.map(d => ({ id: d.id, name: version(d) }))
  const members = colleagues().map(m => ({ id: m.id, name: m.name + ' · ' + m.id }))
  const recent = await api('/mcp-sources')
  const selected = new Set([...state.sources, ...recent, ...(record?.sources || [])])
  const metadata = form => ({
    notes: form.get('notes'), code: form.get('code'), parameters: form.get('parameters'), skills: form.get('skills'),
    sources: form.getAll('sources'), recipients: form.getAll('recipients'),
    files: form.getAll('files').map(({ name, size }) => ({ name, size })),
  })
  modal('分享实验成果', h`
    ${hint('确认前文件留在本机。仅选取获准分享的输出，不要上传对话、日志或原始样本。')}
    <fieldset><legend>来源版本</legend>${boxes('sources', options, selected)}</fieldset>
    <fieldset><legend>接收人</legend>${boxes('recipients', members)}</fieldset>
    ${field('运行说明', area('notes', record?.notes, '描述本次实验及复核步骤'))}
    ${field('代码版本', input('code', record?.code, '提交编号或脚本版本', 200))}
    <div class="split">
      ${field('运行参数', area('parameters', record?.parameters, '参数、随机种子', 2, 2000))}
      ${field('Skill 与版本', area('skills', record?.skills, '未使用请填写“无”', 2, 2000))}
    </div>
    ${record?.directory && field('本次结果路径 · 复制到文件选择框',
      h`<input id="result-path" readonly value="${record.directory}\\result.csv">`)}
    ${field('选取输出文件 · 合计不超过 50 MiB', h`<input type="file" name="files" multiple required>`)}
  `, {
    submit: '确认并上传',
    preview(form) {
      const item = metadata(form)
      if (!item.sources.length || !item.recipients.length) throw new Failure(422, '请勾选来源版本和接收人。')
      const size = item.files.reduce((sum, f) => sum + f.size, 0)
      if (size > 50 * 1024 * 1024) throw new Failure(413, '文件总量超过 50 MiB。')
      return h`<h3>仅向 ${item.recipients.map(person).join('、')} 分享</h3>
        <p class="prose">${item.notes}</p>
        ${run({ ...item, sources: list.filter(d => item.sources.includes(d.id)).map(version) })}
        <strong>${item.files.length} 个文件 · ${bytes(size)}</strong>
        ${item.files.map(f => h`<div class="line">${f.name}<small>${bytes(f.size)}</small></div>`)}
        ${hint('请核对来源是否完整。服务会检查所有人的来源权限，无法判断是否漏填。')}`
    },
    onSubmit: form => publishSnapshot(metadata(form), form.getAll('files')),
  })
}

export async function publishSnapshot(item, files) {
  const requestId = crypto.randomUUID().replaceAll('-', '')
  state.retry = async () => {
    try {
      const { id } = await api('/pending-snapshots/' + requestId)
      await checkUpload(id, files)
    } catch (error) {
      if (error.status !== 404) throw error
      await state.saved('未找到暂存或服务版本较旧。请核对快照记录，勿重复上传。', 'snapshots')
    }
  }
  const { id } = await api('/snapshots', { method: 'POST', body: { ...item, confirmed: true }, requestId })
  await upload(id, files)
}

async function checkUpload(id, files) {
  const url = '/uploads/' + path(id)
  const list = await api('/snapshots')
  if (list.some(s => s.id === id)) return state.saved('已核实，快照已发布。', 'snapshots')
  const progress = await api(url)
  state.retry = null
  modal('上传尚未完成', h`<p>已核验服务端状态，尚未发布快照。</p>
    ${progress.files.map(f => h`<div class="line">${f.name}${tag(f.sha256 ? '已上传' : '未上传')}</div>`)}
    ${button('discard', '清除服务器暂存', '', 'red')}`, {
    submit: '继续上传并发布',
    onSubmit: () => upload(id, files, progress.files),
    async onAction() {
      await api(url, { method: 'DELETE' })
      await state.saved('已清除暂存文件。')
    },
  })
}

async function upload(id, files, finished = []) {
  const url = '/uploads/' + path(id)
  state.retry = () => checkUpload(id, files)
  try {
    for (const [i, file] of files.entries()) {
      if (!finished[i]?.sha256) await api(url + '/' + i, { method: 'PUT', body: file })
    }
    await post(url + '/publish')
    await state.saved('已发布只读快照。', 'snapshots')
  } catch (error) {
    if (error.status && error.status < 500) {
      state.retry = null
      await api(url, { method: 'DELETE' }).catch(() => {})
    }
    throw error
  }
}

export async function snapshots() {
  const list = await api('/snapshots')
  page('接收人每次取用时都须持有全部来源权限。撤回不会删除已下载的副本。', add('分享成果'),
    list.length ? list.map((item, i) => h`<article>
      <div class="line"><div class="title">${tag(item.author === state.user.id ? '我发出的' : '发给我的', 'blue')}
        ${tag(item.withdrawn ? '已撤回' : item.available ? '可取用' : '来源不可用', item.available && 'green')}
        ${source(item)}</div>
        <div class="actions">${item.available && button('draft', '据此起草知识', i)}
          ${item.author === state.user.id && !item.withdrawn && [
          item.available && button('reuse', '复用记录', i), button('withdraw', '撤回快照', i, 'red'),
        ]}</div>
      </div>${snapshotSummary(item)}
      ${item.available && h`<p class="prose">${item.notes}</p>
        <details><summary>运行记录</summary>${run(item)}</details>${files(item, i)}`}
    </article>`) : empty('还没有快照', '选取实验输出，发送给指定成员复核。'),
    (action, i, target) => {
      const item = list[i]
      if (action === 'draft') return draft(list[i])
      if (action === 'new') return share()
      if (action === 'reuse') return share(item)
      if (action === 'withdraw') return modal('撤回快照', h`<p>接收人将无法再查看或下载快照，已下载的副本仍会保留。</p>
        ${snapshotSummary(item)}`, {
        submit: '确认撤回', danger: true,
        async onSubmit() {
          await post('/snapshots/' + path(item.id) + '/withdraw')
          await state.saved('已撤回快照。')
        },
      })
      return read(item, action, target)
    })
}

export async function grants() {
  if (!role('owner')) throw new Failure(403, '仅项目负责人可管理授权。')
  const list = await api('/grants')
  const members = state.members.filter(m => m.roles.includes('member'))
  page('逐版本授权。未获读取权限时，请按维护人提供的版本编号核对。', button('members', [icon('group'), '项目成员']),
    list.length ? list.map((item, i) => h`<article>
      <div class="title"><h3>${item.dataset}</h3>${tag(item.version, 'blue')}</div>
      ${members.map((m, index) => {
        const granted = item.members.includes(m.id)
        return h`<div class="grant"><strong>${m.name}</strong><small>${m.id}</small>
          ${tag(granted ? '可读取' : '未授权', granted ? 'green' : '')}
          <button data-action="grant" data-i="${i}" data-member="${index}" class="${granted ? 'red' : ''}">
            ${granted ? '撤销授权' : '授予读取'}</button></div>`
      })}
    </article>`) : empty('暂无可授权的版本', '版本由独立维护人手动发布。'),
    (action, i, target) => {
      if (action === 'members') return manageMembers()
      const item = list[i]
      const member = members[Number(target.dataset.member)]
      const read = !item.members.includes(member.id)
      modal(read ? '授予读取权限' : '撤销授权', h`<dl>${pair('成员', member.name + ' · ' + member.id)}
        ${pair('数据版本', version(item))}</dl>
        ${check(read ? '确认该成员可持有此版本的副本。' : '确认停止访问此版本和相关快照。')}`, {
        submit: read ? '确认授权' : '确认撤销', danger: !read,
        async onSubmit() {
          await api('/datasets/' + path(item.id) + '/grants/' + path(member.id), { method: 'PUT', body: { read } })
          await state.saved('版本权限已更新。')
        },
      })
    })
}

const roles = {
  member: '项目成员', mentor: '导师', reviewer: '审核人', maintainer: '独立维护人', owner: '项目负责人',
}
const canEdit = member => member.id !== state.user.id && !member.roles.includes('owner')
const roleNames = names => names.map(key => roles[key]).join('、')

async function manageMembers() {
  const members = await api('/members')
  modal('项目成员', h`
    <div class="line"><strong>${state.project.name}</strong>${button('add', [icon('plus'), '添加成员'])}</div>
    <div>${members.map((m, i) => h`<div class="grant">
      <div class="name"><strong>${m.name}</strong> <small>${m.id}</small><br><small>${roleNames(m.roles)}</small></div>
      ${canEdit(m) && [
        !m.roles.includes('maintainer') && button('roles', '调整角色', i),
        button('remove', '移除', i, 'red'),
      ]}
    </div>`)}</div>
    ${hint('只能管理当前项目。加入项目后，数据读取仍需按版本授权。负责人变更由运维单独登记。')}`, {
    onAction(action, i) {
      const member = action === 'add' ? null : members[i]
      if (member && !canEdit(member)) return
      if (action === 'remove') {
        return modal('移除项目成员', h`
          <dl>${pair('项目', state.project.name)}${pair('成员', member.name + ' · ' + member.id)}</dl>
          ${check('确认移除该成员，同时撤销其在本项目的全部数据授权。')}`, {
          submit: '确认移除', danger: true, onSubmit: () => assign(member.id, []),
        })
      }
      editRoles(members, member)
    },
  })
}

function editRoles(members, member) {
  const options = ['mentor', 'reviewer'].map(id => ({ id, name: roles[id] }))
  const settings = form => {
    const id = member?.id || form.get('member').trim()
    if (!id || /[/?#\\]/.test(id) || id === '.' || id === '..') throw new Failure(422, '请核对成员编号。')
    if (!member && members.some(m => m.id === id)) throw new Failure(422, '此成员已加入本项目。')
    const roles = form.has('maintenance') ? ['maintainer'] : ['member', ...form.getAll('roles')]
    return { id, roles }
  }
  modal(member ? '调整项目角色' : '添加项目成员', h`
    ${member ? h`<strong>${member.name} · ${member.id}</strong>` : [
      field('已登记的成员编号', input('member', '', '按课题组核准的编号填写', 96)),
      h`<label class="check"><input type="checkbox" name="maintenance">这是独立维护账号，仅负责手动发布数据。</label>`,
    ]}
    <fieldset id="extra-roles">
      <legend>项目成员可兼任以下角色</legend>
      ${boxes('roles', options, new Set(member?.roles))}
    </fieldset>
    ${hint('成员可读本课题已发布的知识和普通协作事项。审核人还可查看待审条目，导师仅能查看发给本人的送审记录。')}`, {
    submit: member ? '确认修改' : '确认添加',
    preview(form) {
      const item = settings(form)
      return h`<dl>
        ${pair('项目', state.project.name)}${pair('成员编号', item.id)}
        ${member && pair('原角色', roleNames(member.roles))}
        ${pair('新角色', roleNames(item.roles))}
      </dl>${hint('请核对成员编号与角色，确认后立即生效。')}`
    },
    onSubmit(form) {
      const item = settings(form)
      return assign(item.id, item.roles)
    },
  })
  if (!member) {
    $('#dialog [name=maintenance]').onchange = e => {
      const extras = $('#extra-roles')
      extras.hidden = extras.disabled = e.target.checked
    }
  }
}

async function assign(id, roles) {
  await api('/members/' + path(id), { method: 'PUT', body: { roles } })
  await state.saved(roles.length ? '项目成员与角色已更新。' : '已移除成员并撤销其全部数据授权。')
}
