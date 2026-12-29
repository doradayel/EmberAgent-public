// Only templates and icon paths are trusted. API values, filenames and form fields are text.
class Markup {
  constructor(value) { this.value = value }
}

const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
function escape(value) {
  if (typeof value === 'boolean') return ''
  if (value instanceof Markup) return value.value
  if (Array.isArray(value)) return value.map(escape).join('')
  return String(value ?? '').replace(/[&<>"']/g, c => entities[c])
}

export function h(parts, ...values) {
  return new Markup(parts.reduce((html, part, i) => html + part + escape(values[i]), ''))
}

export const $ = selector => document.querySelector(selector)
export const render = (element, markup) => { element.innerHTML = escape(markup) }
export const path = encodeURIComponent

const icons = {
  tools: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17.5 14v7M14 17.5h7',
  web: 'M4 4h16v13H9l-5 4zM8 9h8m-8 4h5',
  write: 'M4 16 16 4l4 4L8 20H4zM13 7l4 4M14 20h6',
  chart: 'M4 4v16h16M9 16v-4m5 4V5m5 11V9',
  data: 'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
  snapshots: 'M3 7h6l2-3h10v15H3zM7 12h10m-10 3h6',
  knowledge: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  skill: 'M8 7l-5 5 5 5m8-10 5 5-5 5M14 4l-4 16',
  tasks: 'M5 5h15v15H5zM9 12l2 2 5-5',
  reviews: 'M14 3H5v18h14V8l-5-5v5h5M9 12h6m-6 4h4',
  grants: 'M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8 11l3 3 5-5',
  refresh: 'M20 10a8 8 0 1 0-2 7M20 4v6h-6',
  exit: 'M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 1 0 0-14M16 16l5 5',
  plus: 'M12 5v14m-7-7h14',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  close: 'M5 5l14 14M19 5 5 19',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  back: 'M20 12H4m6-6-6 6 6 6',
  lock: 'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',
  group: 'M4 21v-2a6 6 0 0 1 12 0v2M10 3a4 4 0 1 0 0 8 4 4 0 1 0 0-8M17 4q5 4 0 7m1 3q3 1 3 6',
}
export function icon(name) {
  return h`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[name]}"/></svg>`
}

export const state = {
  token: '', user: null, members: [], project: null, tab: 'data',
  sources: new Set(), retry: null,
}
export const role = name => state.project?.roles.includes(name)
export const person = id => state.members.find(m => m.id === id)?.name || id
export const colleagues = () => state.members.filter(m => m.id !== state.user.id && m.roles.includes('member'))
export const date = ts => ts ? new Date(ts)
  .toLocaleString('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''
export const bytes = n => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KiB' : (n / 1048576).toFixed(1) + ' MiB'

export class Failure extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : '请求未完成，请核对输入及访问权限。')
    this.status = status
  }
}

export async function api(url, options = {}) {
  const { method = 'GET', body, global = false, binary = false } = options
  const base = global ? '/api' : '/api/projects/' + path(state.project.id)
  const headers = {}
  if (options.requestId) headers['X-Ember-Request'] = options.requestId
  if (state.token) headers.Authorization = 'Bearer ' + state.token
  const json = body != null && !(body instanceof Blob)
  if (json) headers['Content-Type'] = 'application/json'
  // A project change or logout invalidates pending responses, including blob downloads.
  const signal = AbortSignal.any([state.controller.signal, AbortSignal.timeout(90000), options.signal].filter(Boolean))
  let response
  try {
    response = await fetch(base + url, {
      headers, method, body: json ? JSON.stringify(body) : body, signal,
      mode: 'same-origin', redirect: 'error', credentials: 'omit', cache: 'no-store',
    })
    // A local bridge can stay up while the campus gateway or VPN is unavailable.
    if ([502, 503, 504].includes(response.status)) throw new Failure(0, '连接中断，操作未确认完成。')
    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new Failure(response.status, error.detail)
    }
    if (response.status === 204) return
    const result = await (binary ? response.blob() : response.json())
    signal.throwIfAborted()
    return result
  } catch (error) {
    if (error instanceof Failure) throw error
    throw new Failure(0, '连接中断，操作未确认完成。')
  }
}
export const post = (url, body = {}) => api(url, { method: 'POST', body })

export function saveBlob(blob, name) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export async function download(url, name) {
  saveBlob(await api(url, { binary: true }), name)
}

let timer
export function notice(message, error = false) {
  const box = $('#notice')
  clearTimeout(timer)
  box.hidden = !message
  box.textContent = message
  box.className = error ? 'error' : ''
  timer = setTimeout(() => { box.hidden = true }, 5800)
}

export const tag = (label, color = '') => h`<span class="tag ${color}">${label}</span>`
export const hint = text => h`<p class="hint">${icon('lock')}<span>${text}</span></p>`
export const button = (action, label, index = '', cls = '') =>
  h`<button type="button" data-action="${action}" data-i="${index}" class="${cls}">${label}</button>`
export const add = label => button('new', [icon('plus'), label], '', 'primary')
export const field = (label, control) => h`<label class="field"><span>${label}</span>${control}</label>`
export const input = (name, value = '', placeholder = '', max = 180) =>
  h`<input name="${name}" value="${value}" placeholder="${placeholder}" maxlength="${max}" required>`
export const area = (name, value = '', placeholder = '', rows = 3, max = 4000) =>
  h`<textarea name="${name}" rows="${rows}" maxlength="${max}" placeholder="${placeholder}" required>${value}</textarea>`
export const select = (name, options, current) => h`<select name="${name}" required>
  <option value="">请选择</option>
  ${options.map(m => h`<option value="${m.id}" ${m.id === current ? 'selected' : ''}>${m.name} · ${m.id}</option>`)}
</select>`
export const pair = (key, value) => h`<div class="pair"><dt>${key}</dt><dd>${value}</dd></div>`
export const check = (label, name = 'checked') => h`<label class="check"><input type="checkbox" name="${name}" required>${label}</label>`
export const empty = (label, detail) => h`<div class="empty"><i>${icon(state.tab)}</i><strong>${label}</strong><p>${detail}</p></div>`

export function actions(container, handle) {
  container.onclick = event => {
    const target = event.target.closest('button[data-action]')
    if (target) state.run(() => handle(target.dataset.action, Number(target.dataset.i), target))
  }
}

export function page(description, controls, list, handle, search) {
  const panel = $('#panel')
  render(panel, h`<div class="heading"><div><h1>${state.title}</h1><p>${description}</p></div>
    <div class="actions">${controls}</div></div>
    ${search && h`<form id="search">${icon('search')}<input placeholder="${search.placeholder}" type="search"
      name="q" aria-label="搜索" value="${search.q || ''}"><button>搜索</button></form>`}
    <div class="stack">${list}</div>`)
  actions(panel, handle)
  if (search) $('#search').onsubmit = event => {
    event.preventDefault()
    state.run(() => search.run(event.target.elements.q.value.trim()))
  }
}

export function dismiss() {
  const dialog = $('#dialog')
  dialog.close()
  dialog.replaceChildren()
  dialog.onclick = dialog.onsubmit = null
}

export function modal(title, content, options = {}) {
  const { submit, onSubmit, onAction, preview, danger } = options
  const dialog = $('#dialog')
  render(dialog, h`<form autocomplete="off" method="dialog">
    <header><h2 id="dialog-title">${title}</h2>
      <button type="button" data-action="cancel" aria-label="关闭" class="ghost">${icon('close')}</button>
    </header>
    <div class="scroll"><div id="fields">${content}</div><div id="preview" hidden></div>
      <p id="warning" class="error" role="alert" hidden></p></div>
    <footer><button type="button" data-action="cancel">${submit ? '取消' : '关闭'}</button>
      ${preview && h`<button type="button" data-action="edit" hidden>返回修改</button>`}
      ${submit && h`<button type="submit" class="${danger ? 'danger' : 'primary'}">${preview ? '核对内容' : submit}</button>`}
    </footer></form>`)
  const fields = $('#fields')
  const summary = $('#preview')
  const back = dialog.querySelector('[data-action="edit"]')
  const confirm = dialog.querySelector('[type="submit"]')
  dialog.oncancel = e => { e.preventDefault(); if (!state.busy) dismiss() }
  actions(dialog, (action, i, target) => {
    if (action === 'cancel') return dismiss()
    if (action !== 'edit') return onAction?.(action, i, target)
    fields.hidden = false
    summary.hidden = back.hidden = $('#warning').hidden = true
    confirm.textContent = '核对内容'
  })
  dialog.onsubmit = e => {
    e.preventDefault()
    if (!onSubmit) return
    state.run(async () => {
      $('#warning').hidden = true
      const form = new FormData(e.target)
      if (preview && summary.hidden) {
        render(summary, await preview(form))
        fields.hidden = true
        summary.hidden = back.hidden = false
        confirm.textContent = submit
        dialog.querySelector('.scroll').scrollTop = 0
      } else {
        await onSubmit(form)
      }
    })
  }
  if (!dialog.open) dialog.showModal()
  dialog.querySelector('.scroll').scrollTop = 0
}
