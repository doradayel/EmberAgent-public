import { h, api, post, state, Failure, modal, pair, hint, check, button } from './ui.js'

// Only the dedicated bridge supplies this exact parent origin and pins frame-ancestors.
const parentOrigin = document.querySelector('meta[name="ember-dsh"]')?.content
export const embedded = window.parent !== window && /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}$/.test(parentOrigin)
let connection

function request(body, signal) {
  return new Promise(resolve => {
    const { port1, port2 } = new MessageChannel()
    const cancel = () => finish(null)
    function finish(result) {
      clearTimeout(timer)
      signal?.removeEventListener('abort', cancel)
      port1.close()
      resolve(result)
    }
    const timer = setTimeout(cancel, body.action === 'disconnect' ? 5000 : 90000)
    port1.onmessage = event => finish(event.data)
    port1.onmessageerror = cancel
    if (signal?.aborted) return cancel()
    signal?.addEventListener('abort', cancel, { once: true })
    try {
      window.parent.postMessage({ type: 'ember-assistant', ...body }, parentOrigin, [port2])
    } catch {
      cancel()
    }
  })
}

// Invalidate locally before awaiting anything, including a server-side revocation.
export function forgetAssistant() {
  if (!connection) return false
  const { binding, expiry } = connection
  connection = undefined
  clearTimeout(expiry)
  void request({ action: 'disconnect', binding })
  return true
}

export async function revokeAssistant() {
  forgetAssistant()
  await api('/mcp-token', { method: 'DELETE' })
  await state.saved('已断开助手并吊销本会话的项目令牌。')
}

async function call(action, payload) {
  const current = connection
  if (!current) throw new Failure(403, '请重新连接助手。')
  const result = await request({ action, binding: current.binding, ...payload }, state.controller.signal)
  if (connection !== current) throw new Failure(0)
  const valid = action === 'connect'
    ? Number.isSafeInteger(result?.count) && result.count >= 0
    : typeof result?.directory === 'string' && typeof result.summary === 'string'
  if (result?.ok !== true || !valid) {
    forgetAssistant()
    await api('/mcp-token', { method: 'DELETE' })
    throw new Failure(403, '助手操作未确认完成。请核对数据权限和本机工作区后重新连接。')
  }
  return result
}

export function connectAssistant() {
  if (!embedded) return
  const { user, project } = state
  modal('连接本机助手', h`
    <dl>${pair('个人账号', user.name + ' · ' + user.id)}${pair('当前项目', project.name + ' · ' + project.id)}</dl>
    ${hint('仅使用合成样例，不调用模型。此连接只允许 DSH 读取你在本项目获准访问的数据。结果保存在个人工作区。')}
    ${check('我已核对账号和项目，同意为本次登录签发个人只读令牌并连接本机 DSH。')}
    <div class="actions">${button('revoke', '吊销本会话令牌', '', 'red')}</div>`, {
    submit: '确认连接',
    onAction: revokeAssistant,
    async onSubmit() {
      const { token, expires } = await post('/mcp-token')
      const expiry = setTimeout(state.login, Math.max(0, expires * 1000 - Date.now()))
      connection = { binding: crypto.randomUUID(), expiry }
      const { count } = await call('connect', { member: user.id, project: project.id, token })
      connection.count = count
      await state.saved(`已连接个人只读助手，可见 ${count} 个版本。`)
    },
  })
}

export function assistantControls(visibleCount) {
  if (!connection) return button('connect', '连接助手', '', 'ghost')
  // Reflect permission changes on refresh. Searching should not change the total.
  if (visibleCount !== undefined) connection.count = visibleCount
  return h`<span class="tag green" id="assistant-status">已连接 · 可见 ${connection.count} 个版本</span>
    ${button('disconnect', '断开并吊销', '', 'ghost')}`
}

export function canRun(item, file) {
  return connection && item.dataset === '测站降雨样例' && item.version === 'v3' && file.name === 'rain.csv'
}

export async function runSample(fileId, share) {
  const { directory, summary, mean, max } = await call('run', { fileId })
  const chart = Number.isFinite(mean) && Number.isFinite(max) && max > 0
  modal('本机复算完成', h`
    <strong id="result-summary">${summary}</strong>
    <p>结果已保存到个人工作区，尚未上传。</p>
    ${chart && h`<canvas id="summary-chart" width="720" height="200" style="width:100%"
      aria-label="平均和最大降雨量对比"></canvas>${button('save-chart', '另存统计图')}`}
    <code id="result-directory">${directory}</code>
    ${hint('需要图表时先另存统计图。分享时只选 result.csv 和需要的统计图，请勿选原始样本。')}`, {
    submit: '选择分享文件',
    onAction() {
      const link = document.createElement('a')
      link.download = 'station-summary.png'
      link.href = document.querySelector('#summary-chart').toDataURL('image/png')
      link.click()
    },
    onSubmit: () => share({
      directory,
      notes: '剔除 -999 后按有效测站计算平均值和最大值。',
      code: 'examples/stations.py', parameters: 'missing=-999', skills: '无',
    }),
  })
  if (!chart) return
  const ctx = document.querySelector('#summary-chart').getContext('2d')
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, 720, 200)
  ctx.font = '24px "Microsoft YaHei", sans-serif'
  for (const [label, value, y, color] of [['平均值', mean, 52, '#086560'], ['最大值', max, 142, '#3665ad']]) {
    ctx.fillStyle = '#1c3440'
    ctx.fillText(label, 16, y + 9)
    ctx.fillText(value.toFixed(1) + ' mm', 585, y + 9)
    ctx.fillStyle = color
    ctx.fillRect(125, y - 17, 420 * value / max, 34)
  }
}
