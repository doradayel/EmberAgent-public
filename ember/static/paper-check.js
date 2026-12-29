import { Failure, field, h, hint, pair, render, tag } from './ui.js'

const manifest = '核对清单.csv'
const columns = ['文件', '工作表', '区域', '用途', '图表', '样本量', '均值', '样本标准差']
const isTable = name => name !== manifest && /\.(csv|tsv|xlsx)$/i.test(name)
const csvLine = row => row.map(value => '"' + value.replaceAll('"', '""') + '"').join(',')
const decimal = value => /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value) && Number.isFinite(Number(value))

function editor(fields, names) {
  const entries = fields.querySelector('#check-rows')
  const refresh = () => {
    const tables = names().filter(isTable)
    for (const select of entries.querySelectorAll('[name=tableFile]')) {
      const previous = select.value
      render(select, h`<option value="">${tables.length ? '请选择' : '请先选择数据表'}</option>
        ${tables.map(name => h`<option value="${name}">${name}</option>`)}`)
      if (tables.includes(previous)) select.value = previous
      else if (!previous && tables.length === 1) select.value = tables[0]
      select.onchange()
    }
  }
  fields.addEventListener('change', event => {
    if (['files', 'folder', 'remote'].includes(event.target.name)) refresh()
  })
  fields.querySelector('#check-add').onclick = () => {
    const row = document.createElement('fieldset')
    row.className = 'check-row'
    const box = (name, placeholder) => h`<input name="${name}" placeholder="${placeholder}">`
    render(row, h`
      ${field('数据表', h`<select name="tableFile"></select>`)}
      <div class="split">${field('工作表', box('sheet', 'Sheet1'))}${field('单列区域', box('range', 'B2:B5'))}</div>
      <div class="split">${field('用途', box('role', '实测、仿真等'))}${field('对应图表', box('figure', '附表一'))}</div>
      <div class="check-stats">
        ${field('样本量', box('n', '4'))}${field('均值', box('mean', '3.50'))}${field('样本标准差', box('sd', '1.29'))}
      </div>
      <button type="button" class="red">移除此项</button>`)
    row.querySelector('button').onclick = () => row.remove()
    const select = row.querySelector('select')
    const sheet = row.querySelector('[name=sheet]')
    select.onchange = () => {
      const text = /\.(csv|tsv)$/i.test(select.value)
      if (text !== sheet.readOnly) sheet.value = text ? '数据' : ''
      sheet.readOnly = text
    }
    entries.append(row)
    refresh()
    select.focus()
  }
}

function mapping(form, index, names) {
  const row = ['tableFile', 'sheet', 'range', 'role', 'figure', 'n', 'mean', 'sd']
    .map(key => form.getAll(key)[index].trim())
  const [name, sheet, range, , , n, mean, sd] = row
  const fail = message => { throw new Failure(422, '核对项 ' + (index + 1) + ' · ' + message) }
  if (!isTable(name) || !names.includes(name) || !sheet) fail('请选取数据表并填入工作表名。')
  const coords = /^([A-Z]{1,3})([1-9]\d*):\1([1-9]\d*)$/.exec(range.toUpperCase())
  if (!coords || Number(coords[2]) > Number(coords[3]) || Number(coords[3]) > 1048576 ||
      (coords[1].length === 3 && coords[1] > 'XFD')) fail('请填写单列连续范围，例如 B2:B5。')
  if (n && !/^\d+$/.test(n)) fail('样本量应为非负整数。')
  if ((mean && !decimal(mean)) || (sd && (!decimal(sd) || Number(sd) < 0))) fail('请检查均值和样本标准差。')
  return row
}

export function configure() {
  return {
    fields: h`
      ${field('送审版本标签（选填）', h`<input name="label" maxlength="120" placeholder="与 Overleaf 版本标签一致">`)}
      <details class="check-editor"><summary>填写核对清单（可选）</summary>
        <p class="fine">按图表指定单列范围。统计量可留空，请保留原稿中的小数位。也可直接选择已有的核对清单.csv 和数据表。</p>
        <div id="check-rows"></div>
        <button type="button" id="check-add">添加核对项</button>
      </details>
      <p class="fine">请从对应版本导出 PDF。多篇论文同批运行会相互比较，文件夹中的核对清单.csv 应放在所选目录的根层。</p>`,
    mount: editor,
    prepare(form, entries) {
      const names = entries.map(e => e.name)
      if (names.every(name => name === manifest)) throw new Failure(422, '请同时选择清单对应的数据表。')
      if (names.some(name => name !== manifest && name.split('/').pop().toLowerCase() === manifest)) {
        throw new Failure(422, '请选取直接包含核对清单.csv 的文件夹。')
      }
      const rows = form.getAll('tableFile').map((_, i) => mapping(form, i, names))
      if (rows.length && names.includes(manifest)) throw new Failure(422, '请在手工填写和选择已有清单之间选一种。')
      const label = form.get('label').trim()
      const csv = '\ufeff' + [columns, ...rows].map(csvLine).join('\r\n') + '\r\n'
      return {
        options: { label },
        files: rows.length ? [new File([csv], manifest, { type: 'text/csv' })] : [],
        preview: h`${label && h`<dl>${pair('送审标签', label)}</dl>`}
          ${rows.map(row => h`<dl>${row.map((value, i) => value && pair(columns[i], value))}</dl>`)}`,
      }
    },
  }
}

export function summary(s, job) {
  const pairs = s.duplicates || s.images || s.reuse || s.plots
  const warnings = [
    !s.files && '没有成功读取的材料。',
    s.errors > 0 && `有 ${s.errors} 条运行错误，请在原报告查看失败位置。`,
    s.ignored > 0 && `跳过了 ${s.ignored} 个文件。`,
    s.notes > 0 && `原报告有 ${s.notes} 条补充说明，请核实覆盖限制。`,
    s.unread > 0 && `${s.unread} 页没有可读文字。`,
    s.unchecked > 0 && `${s.unchecked} 篇 PDF 没有记录任何数值检查，请核对表头、行列和适用指标。`,
    s.files > 0 && !s.covered && '没有数值进入严格序列比对。',
  ].filter(Boolean)
  const counts = [
    ['已读文件', s.files], ['PDF 数值检查次数（含范围判断）', s.tests], ['待复核项 / 汇总项', s.issues + ' / ' + s.checks],
    ['序列比对值 / 提取值', s.covered + ' / ' + s.numbers],
  ]
  const other = [
    ['PDF 篇数 / 页数 / 表数', [s.documents, s.pages, s.tables].join(' / ')], ['论文数值提示', s.findings],
    ['严格序列匹配段', s.matches], ['随机公式单元格', s.formulas], ['重复列段', s.duplicates],
    ['图像相似候选对', s.images], ['数值复用线索', s.reuse], ['绘图坐标近似匹配段', s.plots],
  ]
  return h`
    ${s.label && h`<div class="line"><strong>送审版本</strong>${s.label}</div>`}
    <dl class="check-counts">${counts.map(([name, n]) => h`<div><dt>${name}</dt><dd>${n}</dd></div>`)}</dl>
    ${warnings.length > 0 && h`<div class="check-warning">${warnings.map(text => h`<p>${text}</p>`)}</div>`}
    ${s.headers.length > 0 && h`<div><strong>识别出的 PDF 表头 · 最多 5 张表</strong>
      ${s.headers.map(header => h`<p class="fine">${header}</p>`)}</div>`}
    <details class="check-details"><summary>检查范围和分类计数</summary>
      <dl>${other.map(([name, n]) => pair(name, n))}</dl></details>
    <h3>待人工复核</h3>
    ${pairs > 0 && h`<p class="check-warning">存在重复或近似匹配线索，请查看原报告的配对位置和截图。</p>`}
    ${s.items.map(item => h`<div class="check-item">${tag(item.label, 'amber')}
      <p>${item.message}</p><small>${item.where}</small></div>`)}
    ${s.truncated && h`<p class="fine">摘要仅列部分内容，更多线索请看完整报告。</p>`}
    ${!s.items.length && !pairs && h`<p>${s.errors || !s.files ? '请先处理读取问题。' : '摘要未列出待复核项，请先确认检查范围。'}</p>`}
    ${hint('请核对原页、统计口径和实验记录。匹配可能来自仿真或共用对照，未命中也不能证明数据真实。完整报告可能包含原文和数据，请按原稿权限保存。')}
    ${job?.state === 'done' && !job.sources.length && h`<p class="fine">本次仅用了本机文件，没有授权数据版本，无法通过成果快照分享。</p>`}
    ${job?.sources.length > 32 && h`<p class="fine">一次成果快照最多关联 32 个来源版本，请分批核对后再分享。</p>`}`
}

// Imported reports stay inside this page. Keep version checks and field mapping separate from live jobs.
const text = value => typeof value === 'string'
const strings = values => Array.isArray(values) && values.every(text)
const digest = value => text(value) && /^[a-f0-9]{64}$/i.test(value)
const count = value => Number.isSafeInteger(value) && value >= 0
const record = value => value && typeof value === 'object' && !Array.isArray(value)

function expect(condition) {
  if (!condition) throw new Error('报告字段无效')
}

// JSON.parse accepts overflowing exponents such as 1e999. Reject them even in detail rows
// beyond the display limit, before formatting or adding any numbers.
function finiteNumbers(value) {
  if (typeof value === 'number') expect(Number.isFinite(value))
  else if (Array.isArray(value)) value.forEach(finiteNumbers)
  else if (record(value)) Object.values(value).forEach(finiteNumbers)
}

function sum(values) {
  return values.reduce((total, value) => {
    expect(count(value) && count(total + value))
    return total + value
  }, 0)
}

function lists(object, keys) {
  expect(record(object) && keys.every(key => Array.isArray(object[key]) && object[key].every(record)))
}

function statistics({ actual, reported, issues }) {
  expect(strings(issues) && record(actual) && record(reported))
  expect(count(actual.n))
  expect(actual.n ? Number.isFinite(actual.mean) : actual.mean === null)
  expect(actual.n > 1 ? Number.isFinite(actual.sd) && actual.sd >= 0 : actual.sd === null)
  // A blank reported value is intentional. Preserve decimal strings and their trailing zeros.
  for (const value of [reported.n, reported.mean, reported.sd]) {
    expect(text(value) && (!value || decimal(value)))
  }
  if (reported.n) expect(count(Number(reported.n)))
}

export function readReport(report) {
  expect(report?.version === '0.2.0')
  finiteNumbers(report)
  lists(report, ['files', 'sheets', 'matches', 'duplicates', 'checks'])
  expect(strings(report.ignored) && strings(report.errors))
  expect(report.files.length || report.errors.length)
  const names = new Set()
  for (const { file, sha256 } of report.files) {
    expect(text(file) && file.trim() && !names.has(file) && digest(sha256))
    names.add(file)
  }
  if ('manifest_sha256' in report) expect(digest(report.manifest_sha256))
  const table = row => record(row) && names.has(row.file) && text(row.sheet) && row.sheet.length
  const range = row => table(row) && text(row.address) && row.address.length
  const { sheets, matches, checks, pdf } = report
  for (const row of report.duplicates) expect(range(row) && range(row.other) && count(row.n))
  if (pdf !== undefined) {
    lists(pdf, ['documents', 'image_pairs', 'reuse', 'plot_matches'])
    expect(strings(pdf.notes))
    for (const row of pdf.reuse) expect(range(row.first) && range(row.second) && count(row.n))
    for (const row of pdf.plot_matches) expect(table(row) && count(row.n) && count(row.seed))
    for (const row of pdf.image_pairs) expect(text(row.first) && text(row.second) && Number.isFinite(row.score))
  }
  const docs = pdf?.documents ?? []
  const s = {
    files: report.files.length, ignored: report.ignored.length, errors: report.errors.length,
    numbers: sum(sheets.map(f => f.numbers)), covered: sum(sheets.map(f => f.covered)),
    formulas: sum(sheets.map(f => f.rand_count)), matches: matches.length, duplicates: report.duplicates.length,
    documents: docs.length, checks: checks.length, issues: 0, tests: 0, tables: 0, pages: 0, findings: 0,
    unchecked: 0, unread: 0, notes: pdf?.notes.length ?? 0, images: pdf?.image_pairs.length ?? 0,
    reuse: pdf?.reuse.length ?? 0, plots: pdf?.plot_matches.length ?? 0, headers: [], items: [],
  }
  function clip(text, length) {
    if (typeof text !== 'string') throw new Error()
    if (text.length > length) s.truncated = true
    return text.slice(0, length)
  }
  function finding(label, message, where) {
    if (s.items.length === 30) {
      s.truncated = true
      return
    }
    s.items.push({ label: clip(label, 120), message: clip(message, 500), where: clip(where.filter(Boolean).join(' · '), 300) })
  }
  for (const d of docs) {
    lists(d, ['pages', 'tables', 'findings'])
    expect(names.has(d.file) && strings(d.notes) && record(d.checks))
    expect(d.pages.every(p => count(p.page) && p.page > 0 && text(p.source)))
    const tests = sum(Object.values(d.checks))
    s.tests = sum([s.tests, tests])
    s.findings += d.findings.length
    s.tables += d.tables.length
    s.pages += d.pages.length
    s.notes += d.notes.length
    s.unread += d.pages.filter(p => p.source === '无可读文字').length
    if (!tests) s.unchecked++
    for (const t of d.tables) {
      expect(text(t.name) && strings(t.headers))
      if (s.headers.length < 5) s.headers.push(clip([d.file, t.name, t.headers.join(' / ')].join(' · '), 480))
    }
    for (const f of d.findings) {
      expect([f.priority, f.kind, f.reason, f.table, f.where].every(text))
      finding(f.priority + ' · ' + f.kind, f.reason, [d.file, f.table, f.where])
    }
  }
  if (s.tables > s.headers.length) s.truncated = true
  for (const c of checks) {
    expect(range(c) && text(c.source) && text(c.figure) && text(c.role))
    statistics(c)
    if (!c.issues.length) continue
    s.issues++
    const values = [['n', '样本量'], ['mean', '均值'], ['sd', '样本标准差']]
      .filter(([key, label]) => c.reported[key] !== '' && c.issues.some(issue => issue.startsWith(label)))
      .map(([key, label]) => label + '报值 ' + c.reported[key] + '，复算 ' +
        (c.actual[key] === null ? '不可用' : String(c.actual[key])))
    finding(c.issues.join('、'), values.length ? values.join('。') + '。请核实选区和统计口径。' : '请逐格核对统计范围。',
      [c.file, c.sheet, c.address, c.source, c.figure])
  }
  for (const m of matches) {
    expect(range(m) && count(m.n) && count(m.seed) && text(m.generator) && text(m.role))
    finding('核实数据用途', m.n + ' 个值与 ' + m.generator + ' 的参考序列匹配，种子 ' + m.seed + '。',
      [m.file, m.sheet, m.address, m.role])
  }
  for (const f of sheets) {
    expect(table(f) && f.covered <= f.numbers && strings(f.rand_examples) && f.rand_examples.length <= f.rand_count)
    if (f.rand_count) finding('核实公式', '检测到 ' + f.rand_count + ' 个随机公式单元格，请核对用途。',
      [f.file, f.sheet, f.rand_examples.join('、')])
  }
  return summary(s)
}
