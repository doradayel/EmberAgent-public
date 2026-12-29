import {
  $, h, render, state, api, post, path, icon, tag, field, button, check, empty,
  saveBlob, notice, bytes, actions,
} from './ui.js'

const tools = { chat: ['web', 'AI 对话'], write: ['write', '写作助手'], csv: ['chart', 'CSV 统计'] }
const styles = { polish: '润色文字', draft: '起草初稿', summary: '撰写摘要', outline: '整理提纲' }

export async function workspace(fileId) {
  const { provider } = await api('/web/model')
  const initial = fileId || !provider ? 'csv' : 'chat'
  const panel = $('#panel')
  render(panel, h`<div class="heading">
    <div><h1>网页助手</h1><p>任务在服务器运行。离开网页助手或刷新时会清空本页内容。</p></div>
    ${provider ? tag(provider.model, 'green') : tag('AI 尚未配置', 'amber')}
  </div>
  <div class="web-tools" role="group" aria-label="选择任务">
    ${Object.entries(tools).map(([key, [symbol, label]]) => button(key, [icon(symbol), label]))}
  </div>
  <div class="workspace">
    ${Object.keys(tools).map(key => h`<section data-tool="${key}" hidden></section>`)}
  </div>`)
  const menu = $('.web-tools')
  const select = async key => {
    for (const el of menu.children) el.setAttribute('aria-pressed', el.dataset.action === key)
    for (const el of $('.workspace').children) el.hidden = el.dataset.tool !== key
    const current = $('[data-tool=' + key + ']')
    if (key === 'csv') return statistics(current, fileId)
    if (current.childElementCount) return
    if (provider) return writer(current, provider, key === 'chat')
    render(current, h`<article class="web-disabled">
      <div class="title"><i>${icon(tools[key][0])}</i><h3>等待管理员配置模型</h3></div>
      <p>请联系管理员为服务器配置模型端点和密钥。无需在网页输入密钥，也无需安装 DSH。</p>
      ${button('csv', '使用 CSV 统计', '', 'primary')}
    </article>`)
    actions(current, () => select('csv'))
  }
  actions(menu, select)
  await select(initial)
}

// Each pane owns its text. Nothing is persisted, shared between projects or fetched from project files.
function writer(pane, provider, chat) {
  render(pane, h`<article class="web-editor">
    <div class="line"><h3>${chat ? '新对话' : '文字编辑'}</h3>${button('clear', '清空', '', 'ghost')}</div>
    <div class="web-thread" aria-live="polite"></div>
    <form autocomplete="off">
      ${!chat && field('写作任务', h`<select name="style">
        ${Object.entries(styles).map(([value, name]) => h`<option value="${value}">${name}</option>`)}
      </select>`)}
      <textarea name="question" aria-label="${chat ? '消息' : '写作内容'}" maxlength="8000" required
        rows="${chat ? 4 : 7}" spellcheck="false" placeholder="${chat
          ? '输入问题，例如“如何判断缺失值是否随机分布？”'
          : '粘贴允许发送的文字，或提供素材、写作要求和目标字数。'}"></textarea>
      <div class="web-consent">
        <small>${icon('lock')} ${provider.origin} · ${provider.model}</small>
        ${check(chat ? '允许向此模型发送本次输入和上方对话。' : '允许向此模型发送本次写作内容。')}
      </div>
      <div class="line"><small class="web-status" role="status"></small>
        <button type="button" class="web-stop" hidden>停止等待</button>
        <button class="primary" type="submit">${chat ? '发送' : '生成文稿'} ${icon('arrow')}</button>
      </div>
    </form>
  </article>
  <aside class="web-guide"><strong>发送前请核对</strong>
    <p>只输入允许交给此模型的文字。项目文件、统计结果和个人身份不会自动发送。</p>
    <p>${chat ? '每轮会带上此前的对话，最多 7 轮。' : '每次只处理输入框里的内容。可把结果放回输入框继续改。'}服务端不保存对话正文，模型方按其规则处理。</p>
    <p>请核实生成内容中的数据和引用。需要保留时可下载文本。</p>
  </aside>`)
  const form = pane.querySelector('form')
  const input = form.elements.question
  const send = form.querySelector('[type=submit]')
  const stop = form.querySelector('.web-stop')
  const thread = pane.querySelector('.web-thread')
  const status = pane.querySelector('.web-status')
  const turns = []
  function update() {
    status.textContent = turns.length === 7 ? '已到 7 轮上限，清空后可继续。' : input.value.length + ' / 8000'
    send.disabled = turns.length >= 7
    if (chat) pane.querySelector('h3').textContent = turns.length ? '当前对话 · ' + turns.length + ' 轮' : '新对话'
  }
  input.oninput = update
  update()
  actions(pane, async (action, i) => {
    if (action === 'clear') {
      turns.length = 0
      form.reset()
      thread.replaceChildren()
      update()
      return input.focus()
    }
    const text = turns[i].answer
    if (action === 'edit') {
      if (text.length > input.maxLength) return notice('生成内容超过输入上限，请分段复制。', true)
      input.value = text
      update()
      return input.focus()
    }
    if (action === 'save') return saveBlob(new Blob([text], { type: 'text/plain;charset=utf-8' }), 'EmberAgent.txt')
    if (action === 'copy') {
      try {
        await navigator.clipboard.writeText(text)
        notice('已复制文字。')
      } catch {
        notice('浏览器不允许自动复制，请手动选择文字。', true)
      }
    }
  })
  form.onsubmit = event => {
    event.preventDefault()
    state.run(async () => {
      const question = input.value.trim()
      if (!question || turns.length >= 7) return notice('请检查输入和对话轮数。', true)
      const abort = new AbortController()
      stop.onclick = () => abort.abort()
      stop.hidden = false
      input.readOnly = send.hidden = true
      status.textContent = '正在等待模型回复…'
      try {
        const mode = chat ? 'chat' : form.elements.style.value
        const body = { mode, question, history: chat ? turns : [],
          revision: provider.revision, confirmed: form.elements.checked.checked }
        const { answer, truncated } = await api('/web/chat', { method: 'POST', body, signal: abort.signal })
        if (abort.signal.aborted || !pane.isConnected) return
        if (!chat) {
          turns.length = 0
          thread.replaceChildren()
        }
        const index = turns.push({ question, answer }) - 1
        const block = document.createElement('div')
        render(block, h`${chat && h`<p class="web-question prose">${question}</p>`}
          <strong>${chat ? '助手' : styles[mode]}</strong>
          <p class="web-answer prose">${answer}</p>
          ${truncated && tag('回答达到长度限制，内容可能不完整', 'amber')}
          <div class="actions">${button('copy', '复制', index)}${button('save', '下载文本', index)}
            ${!chat && button('edit', '继续编辑', index)}</div>`)
        thread.append(block)
        if (chat) input.value = ''
        thread.scrollTop = Math.min(block.offsetTop, thread.scrollHeight)
        if (!chat) thread.scrollIntoView({ block: 'nearest' })
      } catch (error) {
        if (!abort.signal.aborted) throw error
        notice('已停止等待。已经发送的内容无法撤回。')
      } finally {
        stop.hidden = true
        stop.onclick = null
        input.readOnly = send.hidden = false
        update()
      }
    })
  }
}

async function statistics(pane, fileId) {
  pane.replaceChildren()
  const list = await api('/datasets')
  const files = list.flatMap(source => source.files.filter(f => /\.csv$/i.test(f.name) && f.size <= 1048576)
    .map(file => ({ source, file })))
  if (!files.length) {
    render(pane, empty('暂无可统计的 CSV', '请核对当前项目和版本授权。网页统计支持 1 MiB 以内的 CSV 文件。'))
    return
  }
  render(pane, h`<article class="web-csv">
    <div class="line"><h3>按列统计</h3>${tag('服务器计算 · 不调用模型', 'green')}</div>
    <form>
      ${field('数据版本与文件', h`<select name="file">${files.map(({ source, file }) =>
        h`<option value="${file.id}" ${file.id === fileId ? 'selected' : ''}>${source.dataset} · ${source.version} · ${file.name} (${bytes(file.size)})</option>`)}</select>`)}
      ${field('额外缺测标记', h`<input name="missing" maxlength="64" placeholder="可留空，如 NA">`)}
      <button class="primary">${icon('chart')}开始统计</button>
    </form>
    <div class="web-results" aria-live="polite"></div>
  </article>
  <aside class="web-guide"><strong>统计口径</strong>
    <p>空白和指定标记计为缺测。文本、NaN 和无穷值归入“其他”。只对有效数值计算。</p>
    <p>使用带表头的 UTF-8 CSV，最多 32 列、1 万行、10 万个单元格。原件保持只读。</p>
    <p>下载结果时会再次检查权限。分享前请核对来源版本和接收人。</p>
  </aside>`)
  const form = pane.querySelector('form')
  const results = pane.querySelector('.web-results')
  const selected = () => files[form.elements.file.selectedIndex]
  function choose() {
    const { source, file } = selected()
    form.elements.missing.value = source.dataset === '测站降雨样例' && source.version === 'v3' && file.name === 'rain.csv' ? '-999' : ''
    results.replaceChildren()
  }
  form.elements.file.onchange = choose
  form.elements.missing.oninput = () => results.replaceChildren()
  choose()
  form.onsubmit = event => {
    event.preventDefault()
    state.run(async () => {
      results.replaceChildren()
      const { source, file } = selected()
      const url = '/web/csv/' + path(file.id)
      const missing = form.elements.missing.value.trim()
      const { rows, columns } = await post(url, { missing })
      if (selected().file !== file || form.elements.missing.value.trim() !== missing) return
      state.sources.add(source.id)
      const number = n => n == null ? '—' : Number(n.toPrecision(8))
      render(results, h`<div class="line"><strong>共 ${rows} 行 · ${columns.length} 列</strong>
        ${button('export', [icon('download'), '下载统计表'])}</div>
        ${columns.map(c => h`<section><div class="line"><strong>${c.name}</strong>
          <small>有效数值 ${c.valid}　缺测 ${c.missing}　其他 ${c.other}</small></div>
          ${c.valid > 0 && h`<dl>${[['均值', c.mean], ['中位数', c.median], ['最小值', c.min], ['最大值', c.max]]
            .map(([label, value]) => h`<div><dt>${label}</dt><dd>${number(value)}</dd></div>`)}</dl>`}</section>`)}
        <small>来源 ${source.evidence} · 页面最多显示 8 位有效数字</small>`)
      actions(results, async () => {
        const blob = await api(url, { method: 'POST', binary: true, body: { missing, export: true } })
        saveBlob(blob, 'statistics.csv')
      })
    })
  }
}
