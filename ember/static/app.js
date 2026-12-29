import { $, h, render, state, api, Failure, role, icon, notice, dismiss, actions, field, empty } from './ui.js'
import { datasets, snapshots, grants } from './data.js'
import { forgetAssistant } from './assistant.js'
import { methods, tasks } from './methods.js'
import { reviews } from './reviews.js'
import { tools, resetTools } from './plugins.js'

const app = $('#app')
const standalone = window.self === window.top
const directWeb = standalone && /^\/web\/?$/.test(location.pathname)
if (directWeb) document.title = '网页助手 · ' + document.title
const tabs = {
  data: ['数据目录', datasets],
  ...(standalone && { web: ['网页助手', async file => (await import('./web.js')).workspace(file)] }),
  snapshots: ['成果快照', snapshots],
  knowledge: ['实验知识', methods],
  skill: ['科研 Skill', methods],
  tools: ['科研工具', tools],
  tasks: ['协作交接', tasks],
  reviews: ['论文送审', reviews],
  grants: ['数据授权', grants],
}
const brand = h`<span class="brand">
  <svg viewBox="0 0 32 36" aria-hidden="true"><path fill="currentColor" d="M17 1C18 11 2 13 2 23a14 13 0 0 0 28-1c0-5-3-9-6-12 1 4 0 6-2 7 1-7 0-12-5-16Z"/>
  <path fill="#ffd5a5" d="M16 17c0 4-6 6-6 11a6 6 0 0 0 12-1c0-4-3-5-6-10Z"/></svg>EmberAgent</span>`

function purge() {
  resetTools()
  forgetAssistant()
  state.controller?.abort()
  state.controller = new AbortController()
  state.retry = null
  state.sources.clear()
  state.members = []
  dismiss()
  notice('')
  app.replaceChildren()
}

function login() {
  purge()
  Object.assign(state, { token: '', user: null, project: null, tab: 'data' })
  render(app, h`<section class="login">
    <aside>${brand}<div><small>RESEARCH WORKSPACE</small>
      ${directWeb ? h`<h1>网页助手</h1><p>直接在服务器上做统计。<br>接入模型后，还能对话和写作。</p>`
        : h`<h1>课题组</h1><p>在个人目录里做实验，<br>把选定的成果交给同伴复核。</p>`}</div>
      <div class="endpoint">${icon('lock')}${location.host}</div>
    </aside>
    <form id="login" autocomplete="off">
      <h2>登录科研服务</h2><p>请使用你的个人账号。</p>
      ${field('账号', h`<input name="username" required autocomplete="username" placeholder="输入账号">`)}
      ${field('密码', h`<input name="password" type="password" required autocomplete="off" placeholder="输入密码">`)}
      <button class="primary">登录 ${icon('arrow')}</button>
      ${standalone && h`<a class="switch-mode" href="${directWeb ? '/' : '/web'}">${directWeb ? '返回课题组面板' : '使用网页助手 · 无需安装 DSH'}</a>`}
      <p class="fine">仅显示你获准访问的项目和材料。校外使用请先连接校园 VPN。</p>
    </form></section>`)
  if (window.self === window.top) $('#login [name="username"]').focus()
  $('#login').onsubmit = e => {
    e.preventDefault()
    state.run(async () => {
      const body = Object.fromEntries(new FormData(e.target))
      const { token, ...user } = await api('/login', { global: true, method: 'POST', body })
      e.target.reset()
      state.token = token
      state.user = user
      await go(directWeb ? 'web' : 'data', user.projects[0]?.id)
    })
  }
}

async function logout() {
  resetTools()
  forgetAssistant()
  const request = api('/logout', { method: 'POST', global: true })
  dismiss()
  app.replaceChildren()
  let offline = false
  try { await request } catch { offline = true }
  login()
  if (offline) notice('已清除本机登录信息。服务端退出未确认，请联系管理员核验会话。', true)
}

function shell() {
  const { user, project, tab } = state
  const tabsVisible = Object.keys(tabs).filter(key => key !== 'grants' || role('owner'))
  const labels = { mentor: '导师', owner: '负责人', reviewer: '审核人', maintainer: '维护人' }
  const scope = project?.roles.map(r => labels[r]).filter(Boolean).join(' · ') || '项目成员'
  render(app, h`<div class="top"><div class="wrap">
    <div class="bar">
      ${brand}
      ${project && h`<label class="project">${icon('group')}<select id="project" aria-label="切换项目">
        ${user.projects.map(p => h`<option value="${p.id}" ${p.id === project.id ? 'selected' : ''}>${p.name}</option>`)}
      </select></label>`}
      <div class="identity"><b>${user.name}</b><small>${user.id}${project ? ' · ' + scope : ''}</small></div>
      <button type="button" class="ghost" data-action="refresh" title="刷新" aria-label="刷新">${icon('refresh')}</button>
      <button type="button" class="ghost" data-action="exit" title="退出登录" aria-label="退出登录">${icon('exit')}</button>
    </div>
    ${project && h`<nav>${tabsVisible.map(key => h`<button data-action="${key}" aria-current="${String(key === tab)}">
      ${icon(key)}${tabs[key][0]}</button>`)}</nav>`}
  </div></div><section id="panel" class="wrap"></section>`)
  actions($('.top'), action => {
    if (action === 'exit') return logout()
    if (action === 'refresh') return go()
    return go(action)
  })
  if (project) $('#project').onchange = e => {
    if (state.busy) e.target.value = project.id
    else state.run(() => go(tab === 'web' ? 'web' : 'data', e.target.value))
  }
  $('nav [aria-current=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

async function go(tab = state.tab, projectId = state.project?.id, file) {
  resetTools()
  notice('')
  const changed = state.project?.id !== projectId
  if (changed) {
    const revoke = forgetAssistant()
    purge()
    if (revoke) await api('/mcp-token', { method: 'DELETE' })
  }
  dismiss()
  app.replaceChildren()
  const user = await api('/me', { global: true })
  if (user.id !== state.user.id) throw new Failure(401, '登录身份已变更，请重新登录。')
  state.user = user
  const maintenance = state.user.projects.some(p => p.roles.includes('maintainer'))
  state.user.projects = state.user.projects.filter(p => p.roles.includes('member'))
  state.project = state.user.projects.find(p => p.id === projectId) || state.user.projects[0]
  if (state.project?.id !== projectId) purge()
  if (!state.project || (tab === 'grants' && !role('owner'))) tab = 'data'
  state.tab = tab
  state.title = tabs[tab][0]
  shell()
  if (!state.project) {
    render($('#panel'), maintenance
      ? empty('维护身份请使用独立入口', '请退出面板，在隔离环境中重新认证后手动发布版本。')
      : empty('没有可访问的项目', '请联系项目负责人核对成员权限。'))
    return
  }
  state.members = await api('/members')
  await tabs[tab][1](file)
}

async function saved(message, tab) {
  state.retry = null
  await go(tab)
  notice(message)
}

function disconnected() {
  resetTools()
  forgetAssistant()
  state.controller.abort()
  state.controller = new AbortController()
  state.members = []
  state.sources.clear()
  notice('')
  dismiss()
  if (!state.token) {
    login()
    notice('连接中断，请检查团队地址和网络。', true)
    return
  }
  render(app, h`<section class="outage"><i>${icon('lock')}</i><h1>与科研服务的连接已中断</h1>
    <p>操作未确认完成。恢复网络后，先核对服务端记录再决定是否重试。</p>
    <div class="actions"><button data-action="exit">退出登录</button>
    <button class="primary" data-action="retry">${icon('refresh')}重新验证</button></div></section>`)
  actions($('.outage'), async action => {
    if (action === 'exit') return logout()
    await go()
    // A lost disconnect may have left a still-valid tool token on the server.
    if (state.project && document.querySelector('meta[name="ember-dsh"]')) {
      await api('/mcp-token', { method: 'DELETE' })
    }
    if (state.retry) await state.retry()
    else notice('已重新验证。请核对最新记录。')
  })
}

async function run(operation) {
  if (state.busy) return
  state.busy = true
  document.body.setAttribute('aria-busy', 'true')
  try {
    await operation()
  } catch (error) {
    if (error.status === 0) return disconnected()
    state.retry = null
    const message = error instanceof Failure ? error.message : '操作未完成，请刷新后重试。'
    if (error.status === 401) {
      login()
    } else if ([403, 404, 409, 410].includes(error.status) || error.status >= 500 || !app.childElementCount) {
      purge()
      try {
        await go()
      } catch (retryError) {
        if (retryError.status === 0) return disconnected()
        login()
      }
    } else if ($('#dialog').open) {
      const warning = $('#warning')
      warning.hidden = false
      warning.textContent = message
      warning.scrollIntoView({ block: 'nearest' })
      return
    }
    notice(message, true)
  } finally {
    state.busy = false
    document.body.removeAttribute('aria-busy')
  }
}

Object.assign(state, { login, run, go, saved })
window.addEventListener('offline', disconnected)
window.addEventListener('pagehide', login)
login()
