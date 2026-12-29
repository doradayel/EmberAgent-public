import {
  $, api, button, bytes, date, empty, field, Failure, h, hint, icon, modal, page, pair, path, render, saveBlob,
  state, tag,
} from './ui.js'
import { catalog } from './plugin-catalog.js'

// Only a bridge-authored page can send a local file. Never fall back to the upstream API.
const nonce = $('meta[name="ember-local"]')?.content
const local = /^http:\/\/127\.0\.0\.1:\d+$/.test(location.origin) && /^[\w-]{43}$/.test(nonce ?? '')
let scope = new AbortController()

export function resetTools() {
  scope.abort()
  scope = new AbortController()
}

async function request(body, suffix = '', signal = scope.signal) {
  if (!local) throw new Failure(422, '请从本机启动器打开科研工具。')
  const binary = body instanceof Blob
  const headers = {
    Authorization: 'Bearer ' + state.token, 'X-Ember-Local': nonce,
    'Content-Type': binary ? 'application/octet-stream' : 'application/json',
  }
  const url = '/_local/' + path(state.project.id) + suffix
  try {
    const response = await fetch(url, {
      method: 'POST', body: binary ? body : JSON.stringify(body), headers,
      credentials: 'omit', mode: 'same-origin', redirect: 'error', cache: 'no-store',
      signal: AbortSignal.any([signal, AbortSignal.timeout(binary ? 300000 : 90000)]),
    })
    if ([502, 503, 504].includes(response.status)) throw new Failure(0)
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}))
      throw new Failure(response.status, problem.detail || '本机工具不可用，请刷新后核对状态。')
    }
    const result = body.action === 'openResult' ? await response.blob() : await response.json()
    signal.throwIfAborted()
    return result
  } catch (error) {
    if (error instanceof Failure) throw error
    throw new Failure(0)
  }
}

async function list() {
  if (!local) return { plugins: [], jobs: [] }
  const { plugins, jobs } = await request({ action: 'list' })
  if (!Array.isArray(plugins) || !Array.isArray(jobs)) throw new Failure(422, '请核对本机启动器版本。')
  return { plugins, jobs }
}

const accepted = (tool, file) => tool.inputs.some(ext => file.name.toLowerCase().endsWith(ext))
const ready = plugin => plugin?.available && plugin.enabled && plugin.installed

// Optional entry points cannot block ordinary submission or file access.
export async function pluginActions(entry) {
  const { signal } = scope
  const candidates = catalog.filter(tool => tool.entryPoints.includes(entry))
  let plugins = []
  if (local && candidates.length) {
    try {
      plugins = (await list()).plugins
    } catch (e) {
      if (e.status === 401 || e.status === 403 || signal.aborted || !state.project) throw e
    }
  }
  const actions = (file, index, i) => candidates.map(tool => {
    const runnable = ready(plugins.find(p => p.id === tool.id))
    if (file ? !runnable || !accepted(tool, file) : !runnable && !tool.readReport) return ''
    return h`<button type="button" data-action="plugin" data-plugin="${tool.id}" data-i="${index}" data-file="${i}">
      ${runnable ? tool.action : tool.readLabel}</button>`
  })
  return entry === 'datasets.selection' ? actions : actions()
}

function importReport(tool) {
  modal(tool.readLabel, h`
    ${hint('只在当前页面读取选中的报告，不上传、不执行扫描。请核对来源和版本。')}
    ${field('选择本机 JSON 报告 · 不超过 20 MiB', h`<input name="report" required type="file" accept=".json">`)}
  `, {
    submit: '查看报告',
    async onSubmit(form) {
      const file = form.get('report')
      if (file.size > 20 * 1024 * 1024) throw new Failure(413, '报告超过 20 MiB，请在本机查看原报告。')
      const { signal } = scope
      try {
        const report = await tool.readReport(JSON.parse(await file.text()))
        if (!signal.aborted) modal(tool.name + ' · 本机导入', h`
          ${hint('仅显示导入的内容，未验证输入原件或执行过程。')}
          ${report}`)
      } catch {
        if (!signal.aborted) throw new Failure(422, '报告格式或版本不匹配，请选择完整的 JSON 报告。')
      }
    },
  })
}

function install(tool) {
  modal('安装本机引擎', h`
    <strong>${tool.name}</strong>
    ${tool.packageName && h`<code>${tool.packageName}</code>`}
    ${hint('选取原始 ZIP，启动器会在本机校验版本和文件摘要，安装后为当前项目启用。若同版本安装目录已被修改，请先将旧目录移走。')}
    ${field('选择引擎安装包', h`<input name="zip" required type="file" accept=".zip">`)}
  `, {
    submit: '确认安装',
    preview(form) {
      const file = form.get('zip')
      return h`<dl>${pair('当前项目', state.project.name)}${pair('安装包', file.name)}${pair('大小', bytes(file.size))}</dl>
        <p>安装时请保持启动器和页面打开。</p>`
    },
    async onSubmit(form) {
      await request(form.get('zip'), '/install/' + path(tool.id))
      await state.saved('已在本机安装并启用 ' + tool.name + '。')
    },
  })
}

function card(tool, i, p) {
  const installed = p?.versions.filter(v => v.installed) || []
  const status = !local ? '浏览器模式' : !p?.available ? '本机不支持' :
    !p.installed ? '未安装引擎' : p.enabled ? '已启用' : '已停用'
  return h`<article>
    <div class="line"><div class="title"><i>${icon('tools')}</i><h3>${tool.name}</h3>
      ${tag(status, ready(p) ? 'green' : '')}</div>
      <small>${p?.version || tool.version} · ${tool.platform}</small>
    </div>
    <p>${tool.description}</p>
    <div class="actions">
      ${ready(p) && button('start', tool.action, i, 'primary')}
      ${tool.readReport && button('import', tool.readLabel, i)}
      ${p?.available && !p.installed && button('install', '安装引擎', i, 'primary')}
      ${p?.available && p.installed && button('toggle', p.enabled ? '停用' : '启用', i)}
      ${p?.available && p.installed && h`<details><summary>管理版本</summary><div class="actions">
        ${button('install', '安装其他版本', i)}
        ${installed.filter(v => v.version !== p.version).map(v => h`
          <button data-action="version" data-version="${v.version}" data-i="${i}">启用 ${v.version}</button>`)}
      </div></details>`}
    </div>
  </article>`
}

const states = { running: '运行中', done: '运行结束', partial: '部分完成', failed: '未完成', cancelled: '已取消' }
function jobCards(jobs) {
  return jobs.map(job => {
    const tool = catalog.find(t => t.id === job.plugin)
    const active = job.state === 'running'
    return h`<article>
      <div class="line"><div class="title"><h3>${tool?.name || job.plugin}</h3>
        ${tag(states[job.state] || '状态未知', active || job.state === 'done' ? 'blue' : 'amber')}</div>
        <small>${job.created && date(job.created * 1000)} · ${job.version} · 任务 ${job.id.slice(0, 10)}</small></div>
      <p>${job.message}</p>
      ${job.directory && job.outputs.length > 0 && h`<details><summary>本机结果目录</summary><code>${job.directory}</code></details>`}
      <div class="actions">
        ${active && button('stop', '取消任务', job.id, 'red')}
        ${job.summary && button('summary', '查看摘要', job.id, 'primary')}
        ${job.outputs.map(key => h`<button data-action="download" data-i="${job.id}" data-output="${key}">
          ${icon('download')}下载 ${key.toUpperCase()}</button>`)}
      </div>
    </article>`
  })
}

function watch(container, jobs) {
  const { signal } = scope
  const poll = async () => {
    if (signal.aborted || !container.isConnected) return
    if (state.busy || $('#dialog').open) return setTimeout(poll, 1500)
    try {
      const next = (await list()).jobs
      if (signal.aborted || !container.isConnected) return
      jobs.splice(0, jobs.length, ...next)
      render(container, jobCards(jobs))
      if (jobs.some(job => job.state === 'running')) setTimeout(poll, 1500)
    } catch (e) {
      if (!signal.aborted && container.isConnected) {
        container.replaceChildren()
        await state.run(() => { throw e })
      }
    }
  }
  if (jobs.some(job => job.state === 'running')) setTimeout(poll, 1500)
}

export async function tools() {
  const { plugins, jobs } = await list()
  const find = tool => plugins.find(p => p.id === tool.id)
  page(local ? '启停设置只影响本机的当前项目。任务在个人电脑运行，结果由本人保管。'
    : '当前页面仅能读取已有报告。运行本机任务请使用学生包的普通面板或 DSH 入口。', [], [
    catalog.length ? catalog.map((tool, i) => card(tool, i, find(tool))) :
      empty('暂无科研工具', '请使用带有已审核插件的客户端。'),
    jobs.length > 0 && h`<div class="line"><h2>本机任务</h2><small>仅列本次会话，退出前请保存结果路径。</small></div>
      <div class="stack" id="plugin-jobs">${jobCards(jobs)}</div>`,
  ], async (action, index, target) => {
    const tool = catalog[index]
    if (action === 'install') return install(tool)
    if (action === 'import') return importReport(tool)
    if (action === 'start') return openPlugin(tool.id)
    if (action === 'toggle' || action === 'version') {
      const p = find(tool)
      const enabled = action === 'version' || !p.enabled
      const version = target.dataset.version || p.version
      await request({ action: 'enable', plugin: tool.id, enabled, version })
      return state.saved(tool.name + (enabled ? ' 已启用。' : ' 已停用，保留本机历史结果。'))
    }
    const job = jobs.find(item => item.id === target.dataset.i)
    if (!job) return
    if (action === 'stop') {
      await request({ action: 'cancel', job: job.id })
      return state.saved('已请求取消，请核对任务状态。')
    }
    if (action === 'download') {
      const output = target.dataset.output
      const blob = await request({ action: 'openResult', job: job.id, output })
      return saveBlob(blob, job.plugin + '-' + job.id.slice(0, 10) + '.' + output)
    }
    if (action === 'summary') {
      const { signal } = scope
      const current = await request({ action: 'status', job: job.id })
      const adapter = catalog.find(t => t.id === job.plugin)
      const content = adapter?.summary ? await adapter.summary(current) :
        h`<pre>${JSON.stringify(current.summary, null, 2)}</pre>`
      if (signal.aborted) return
      const share = adapter?.share && current.state === 'done' && current.sources.length > 0 && current.sources.length <= 32
      modal((adapter?.name || job.plugin) + ' · 任务摘要', content, share ? {
        submit: adapter.shareLabel,
        async onSubmit() {
          const fresh = await request({ action: 'status', job: job.id })
          if (fresh.state === 'done' && fresh.sources.length) await adapter.share(fresh)
        },
      } : {})
    }
  })
  if (jobs.length) watch($('#plugin-jobs'), jobs)
}

function checkInputs(entries) {
  if (!entries.length) throw new Failure(422, '请至少选择一个支持的文件。')
  if (entries.length > 64 || entries.reduce((total, f) => total + f.size, 0) > 512 * 1024 * 1024) {
    throw new Failure(422, '一次最多 64 个文件，合计不超过 512 MiB。请分批处理。')
  }
  const names = new Set()
  for (const { name, size } of entries) {
    if (!size) throw new Failure(422, '无法处理空文件。' + name)
    if (name.length > 180 || name.split('/').some(part =>
      !part || /^(?:\.|~\$)|[. ]$|[<>:"\\|?*\x00-\x1f]|^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)/i.test(part)
    )) throw new Failure(422, '请调整文件名或相对路径后重试。' + name)
    const key = name.normalize('NFC').toLowerCase()
    if (names.has(key)) throw new Failure(422, '有同名文件，请调整选择。' + name)
    names.add(key)
  }
}

async function submit(tool, batch) {
  const { files, remote, options } = batch
  const { selection } = await request({
    action: 'prepare', plugin: tool.id, files: files.map(({ name, size }) => ({ name, size })),
    remote: remote.map(f => f.id), options,
  })
  const { signal } = scope
  const transfer = new AbortController()
  const status = $('#plugin-progress')
  const stop = $('#plugin-stop')
  stop.hidden = false
  stop.onclick = () => transfer.abort()
  try {
    for (const [i, f] of files.entries()) {
      status.textContent = '正在写入本机任务目录 · ' + (i + 1) + ' / ' + files.length
      await request(f.file, '/upload/' + path(selection) + '/' + i, AbortSignal.any([signal, transfer.signal]))
    }
    transfer.signal.throwIfAborted()
    stop.hidden = true
    status.textContent = '正在启动本机任务…'
    await request({ action: 'start', selection })
  } catch (error) {
    if (!signal.aborted) await request({ action: 'discard', selection }).catch(() => {})
    if (transfer.signal.aborted) throw new Failure(422, '已停止写入，未启动任务。')
    throw error
  } finally {
    stop.hidden = true
    status.textContent = ''
  }
  await state.saved('任务已在本机启动。', 'tools')
}

function selectedFiles(form, choices, tool) {
  const files = []
  let skipped = 0
  for (const file of form.getAll('files')) {
    if (file.name) files.push({ file, name: file.name, size: file.size })
  }
  for (const file of $('#fields [name=folder]').files) {
    const parts = file.webkitRelativePath.split('/').slice(1)
    if (!accepted(tool, file) || parts.some(part => /^(?:\.|~\$)/.test(part))) {
      skipped++
      continue
    }
    files.push({ file, name: parts.join('/'), size: file.size })
  }
  const selected = new Set(form.getAll('remote'))
  return { files, remote: choices.filter(f => selected.has(f.id)), skipped }
}

export async function openPlugin(id, initial) {
  const { signal } = scope
  const tool = catalog.find(item => item.id === id)
  if (!tool) throw new Failure(422, '未找到该工具。')
  const p = (await list()).plugins.find(item => item.id === id)
  if (!ready(p)) {
    if (tool.readReport && !initial) return importReport(tool)
    throw new Failure(422, '请在“科研工具”检查引擎安装和启用状态。')
  }
  const datasets = tool.entryPoints.includes('datasets.selection') ? await api('/datasets') : []
  const choices = datasets.flatMap(d => d.files.filter(f => accepted(tool, f)).map(f => ({
    ...f, source: d.dataset + ' · ' + d.version,
  })))
  if (initial && !choices.some(f => f.id === initial.id && f.sha256 === initial.sha256)) {
    throw new Failure(403, '该文件已不可用，请重新选择。')
  }
  const extension = await tool.configure?.()
  if (signal.aborted) return
  let batch
  modal(tool.name + ' · 选择输入', h`
    ${hint('本机文件仅交给这台电脑的引擎，授权数据将取回到本机。合成试点期间只使用模拟资料。')}
    ${field('选择一个或多个本机文件', h`<input type="file" name="files" multiple accept="${tool.inputs.join(',')}">`)}
    <details><summary>也可选择整个文件夹</summary>
      ${field('保留子目录，只纳入支持的文件', h`<input type="file" name="folder" webkitdirectory multiple>`)}
    </details>
    ${choices.length > 0 && h`<details ${initial ? 'open' : ''}>
      <summary>从获准的项目数据中选择 · ${choices.length} 个文件</summary>
      <div class="checks plugin-files">${choices.map(f => h`<label class="check">
        <input type="checkbox" name="remote" value="${f.id}" ${initial?.id === f.id ? 'checked' : ''}>
        <span>${f.name} · ${bytes(f.size)}<br><small>${f.source}</small></span>
      </label>`)}</div></details>`}
    ${extension?.fields}
    <small>支持 ${tool.inputs.join('、')}，最多 64 个文件，合计 512 MiB。</small>`, {
    submit: '确认并在本机运行',
    preview(form) {
      const { files, remote, skipped } = selectedFiles(form, choices, tool)
      const unsupported = files.find(file => !accepted(tool, file))
      if (unsupported) throw new Failure(422, '不支持此文件类型。' + unsupported.name)
      checkInputs([...files, ...remote])
      const settings = extension?.prepare(form, [...files, ...remote]) || {}
      for (const file of settings.files || []) files.push({ file, name: file.name, size: file.size })
      checkInputs([...files, ...remote])
      batch = { files, remote, options: settings.options || {} }
      return h`<dl>${pair('项目', state.project.name)}${pair('执行位置', '本机')}
        ${pair('引擎', tool.name + ' · ' + p.version)}
        ${pair('材料', files.length + ' 个本机文件，' + remote.length + ' 个授权文件')}</dl>
        ${skipped > 0 && hint('已跳过文件夹内不支持或隐藏的文件，共 ' + skipped + ' 个。')}
        ${[...files, ...remote].map(f => h`<div class="line"><strong>${f.name}</strong>
          <small>${f.source || '本机'} · ${bytes(f.size)}</small></div>`)}
        ${settings.preview}
        ${hint('请逐项核对清单。确认后仅在个人任务目录生成结果，不会自动分享。')}
        <div class="line"><span id="plugin-progress" role="status"></span>
          <button id="plugin-stop" type="button" hidden>停止写入</button></div>`
    },
    onSubmit: () => submit(tool, batch),
  })
  extension?.mount?.($('#fields'), () => {
    const { files, remote } = selectedFiles(new FormData($('#dialog form')), choices, tool)
    return [...files, ...remote].map(file => file.name)
  })
}
