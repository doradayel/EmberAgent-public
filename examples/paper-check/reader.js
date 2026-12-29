// Offline report preview. Treat every string in the selected file as text.
'use strict'
const get = id => document.getElementById(id)
const sum = values => values.reduce((total, value) => {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error()
  return total + value
}, 0)

function add(parent, tag, text = '', className = '') {
  const node = document.createElement(tag)
  node.textContent = text
  node.className = className
  parent.append(node)
  return node
}

function lists(record, keys) {
  if (!keys.every(key => Array.isArray(record[key]))) throw new Error()
}

function show(report, title, note, selected) {
  if (report.version !== '0.2.0') throw new Error()
  lists(report, ['files', 'ignored', 'sheets', 'matches', 'duplicates', 'checks', 'errors'])
  const { files, sheets, checks, matches, errors, pdf } = report
  if (pdf !== undefined) lists(pdf, ['documents', 'image_pairs', 'reuse', 'plot_matches', 'notes'])
  const docs = pdf?.documents ?? []
  const warnings = []
  const numbers = sum(sheets.map(s => s.numbers))
  const covered = sum(sheets.map(s => s.covered))
  const formulas = sum(sheets.map(s => s.rand_count))
  const issues = checks.filter(c => {
    lists(c, ['issues'])
    return c.issues.length
  })
  let tests = 0, tables = 0, pages = 0, findings = 0, unchecked = 0, unread = 0
  for (const doc of docs) {
    lists(doc, ['pages', 'tables', 'findings', 'notes'])
    const count = sum(Object.values(doc.checks))
    tests += count
    findings += doc.findings.length
    tables += doc.tables.length
    pages += doc.pages.length
    unread += doc.pages.filter(p => p.source === '无可读文字').length
    if (!count) unchecked++
  }
  const notes = (pdf?.notes.length ?? 0) + sum(docs.map(doc => doc.notes.length))
  if (errors.length) warnings.push('有 ' + errors.length + ' 条运行错误，请打开原报告查看失败位置。')
  if (report.ignored.length) warnings.push('跳过了 ' + report.ignored.length + ' 个文件。')
  if (notes) warnings.push('原报告有 ' + notes + ' 条补充说明，请核实检查限制。')
  if (unread) warnings.push(unread + ' 页没有可读文字。')
  if (unchecked) warnings.push(unchecked + ' 篇 PDF 没有记录任何数值复算，请核对表头、行列和适用指标。')
  if (!covered && files.length) warnings.push('没有数值进入严格序列比对。')

  get('error').hidden = true
  get('summary').hidden = get('result').hidden = false
  get('source').textContent = title
  get('comparison').textContent = note
  get('warnings').hidden = !warnings.length
  get('warnings').textContent = warnings.join(' ')
  get('status').textContent = !files.length ? '无成功读取记录' : errors.length ? '部分完成' : '未报告运行错误'
  get('status').className = 'tag ' + (errors.length || !files.length ? 'amber' : 'blue')
  for (const button of get('cases').querySelectorAll('button')) {
    button.classList.toggle('selected', button === selected)
    button.setAttribute('aria-pressed', String(button === selected))
  }
  const metrics = get('metrics')
  metrics.replaceChildren()
  for (const [label, n, total] of [
    ['已读文件', files.length], ['PDF 数值复算次数', tests],
    ['汇总差异 / 核对项', issues.length, checks.length], ['序列比对值 / 提取值', covered, numbers],
  ]) {
    const cell = add(metrics, 'div')
    add(cell, 'dt', label)
    const value = add(cell, 'dd', n)
    if (total !== undefined) add(value, 'span', ' / ' + total)
  }

  const coverage = get('coverage')
  coverage.replaceChildren()
  for (const [label, n] of [
    ['PDF 篇数 / 页数 / 表数', [docs.length, pages, tables].join(' / ')],
    ['论文数值提示', findings], ['汇总待核对', issues.length], ['严格序列匹配段', matches.length],
    ['随机公式单元格', formulas], ['重复列段', report.duplicates.length],
    ['图像相似候选对', pdf?.image_pairs.length ?? 0], ['数值复用线索', pdf?.reuse.length ?? 0],
    ['绘图坐标近似匹配段', pdf?.plot_matches.length ?? 0],
  ]) {
    const row = add(coverage, 'div', '', 'pair')
    add(row, 'dt', label)
    add(row, 'dd', n)
  }
  const extracted = get('tables')
  extracted.replaceChildren()
  if (tables) add(extracted, 'p', '识别出的 PDF 表头 · 前 5 张表', 'strong')
  let remaining = 5
  for (const doc of docs) {
    for (const table of doc.tables.slice(0, remaining)) {
      add(extracted, 'p', [doc.file, table.name, table.headers.join(' / ')].join(' · '))
      remaining--
    }
    if (!remaining) break
  }

  const items = get('items')
  items.replaceChildren()
  let count = 0
  function finding(label, message, where, color = 'amber') {
    if (++count > 30) return
    const item = add(items, 'div', '', 'finding')
    add(item, 'span', label, 'tag ' + color)
    add(item, 'p', message)
    add(item, 'div', where.filter(Boolean).join(' · '), 'location')
  }
  for (const d of docs) {
    for (const f of d.findings) finding(f.priority + ' · ' + f.kind, f.reason, [d.file, f.table, f.where])
  }
  for (const c of issues) {
    const values = [['n', '样本量'], ['mean', '均值'], ['sd', '样本标准差']]
      .filter(([key, label]) => c.reported[key] !== '' && c.issues.some(issue => issue.startsWith(label)))
      .map(([key, label]) => label + '报值 ' + c.reported[key] + '，复算 ' +
        (c.actual[key] === null ? '不可用' : String(c.actual[key])))
    finding(c.issues.join('、'), values.length ? values.join('。') + '。请核实选区和统计口径。' : '请逐格核对统计范围。',
      [c.file, c.sheet, c.address, c.source])
  }
  for (const m of matches) {
    finding('核实数据用途', m.n + ' 个值与 ' + m.generator + ' 的参考序列匹配，种子 ' + m.seed + '。',
      [m.file, m.sheet, m.address, m.role], 'blue')
  }
  for (const s of sheets) {
    if (s.rand_count) finding('核实公式', '检测到 ' + s.rand_count + ' 个随机公式单元格，请核对用途。',
      [s.file, s.sheet, s.rand_examples.join('、')], 'blue')
  }
  if (report.duplicates.length || pdf?.image_pairs.length || pdf?.reuse.length || pdf?.plot_matches.length) {
    finding('复查原图和数值', '存在重复或近似匹配线索，请查看原报告的配对位置和截图。', [], 'blue')
  }
  if (!count) add(items, 'p', errors.length || !files.length ? '本次扫描未完整完成，请先处理读取问题。'
    : '摘要未列出待核对项，请先确认检查范围。', 'note')
  if (count > 30) add(items, 'p', '仅展示前 30 项，请在原报告中核对其余内容。', 'note')
}

let revision = 0
for (const sample of examples) {
  const button = add(get('cases'), 'button', sample.tab)
  button.onclick = () => {
    revision++
    show(sample.report, sample.title, sample.note, button)
  }
}
get('open').onclick = () => get('report').click()
get('report').onchange = async event => {
  const file = event.target.files[0]
  if (!file) return
  event.target.value = ''
  const current = ++revision
  const oversized = file.size > 20 * 1024 * 1024
  try {
    if (oversized) throw new Error()
    const text = await file.text()
    if (current === revision) show(JSON.parse(text), file.name, '本机导入的摘要仅反映报告内容，未验证输入原件或执行过程。')
  } catch {
    if (current !== revision) return
    get('summary').hidden = get('result').hidden = true
    for (const button of get('cases').querySelectorAll('button')) {
      button.classList.remove('selected')
      button.setAttribute('aria-pressed', 'false')
    }
    get('error').hidden = false
    get('error').textContent = oversized ? '原型最多读取 20 MiB 的 JSON，请在本机打开同名 HTML。'
      : '无法读取，请选择 PaperDataCheck 0.2.0 生成的完整 JSON。'
  }
}
get('cases').querySelector('button').click()
