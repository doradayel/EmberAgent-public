import assert from 'node:assert/strict'
import test from 'node:test'
import { readReport } from '../ember/static/paper-check.js'

function report() {
  const table = { file: '数据.csv', sheet: '数据' }
  return {
    version: '0.2.0',
    files: [{ file: table.file, sha256: 'a'.repeat(64) }, { file: '稿件.pdf', sha256: 'b'.repeat(64) }],
    errors: [], ignored: [], matches: [], duplicates: [],
    sheets: [{ ...table, numbers: 2, covered: 0, rand_count: 0, rand_examples: [] }],
    checks: [{
      ...table, address: 'B2:B3', source: '清单', role: '实测', figure: '',
      actual: { n: 2, mean: 1.00000001, sd: 0 }, reported: { n: '', mean: '1.00000000', sd: '' },
      issues: ['均值不一致'],
    }],
    pdf: {
      documents: [{
        file: '稿件.pdf', pages: [{ page: 1, source: '文本层' }], checks: {}, findings: [], notes: [],
        tables: [{ name: '表一', headers: ['<img src=x>'] }],
      }],
      notes: [], image_pairs: [], plot_matches: [], reuse: [],
    },
  }
}

test('import preserves reported precision, escapes headers and distinguishes missing coverage', () => {
  const html = readReport(report()).value
  assert.match(html, /均值报值 1\.00000000，复算 1\.00000001/)
  assert.match(html, /PDF 数值检查次数（含范围判断）/)
  assert.match(html, /没有记录任何数值检查/)
  assert.match(html, /待复核项 \/ 汇总项/)
  assert.match(html, /&lt;img src=x&gt;/)
})

test('unreadable PDF and insufficient observations remain inspectable', () => {
  const r = report()
  r.pdf.documents = []
  r.files.pop()
  r.errors.push('损坏的 PDF')
  r.checks[0].actual = { n: 0, mean: null, sd: null }
  assert.match(readReport(r).value, /复算 不可用/)
  r.sheets = r.checks = r.files = []
  assert.match(readReport(r).value, /没有成功读取的材料/)
})

test('import rejects malformed metadata, counts, numeric fields and nested details', () => {
  for (const change of [
    r => delete r.files[0].file,
    r => delete r.files[0].sha256,
    r => { r.files[0].sha256 = 'z'.repeat(64) },
    r => r.files.push(r.files[0]),
    r => { r.sheets[0].covered = 3 },
    r => { r.sheets[0].numbers = '2' },
    r => { r.sheets[0].rand_count = -1 },
    r => delete r.checks[0].reported.n,
    r => delete r.checks[0].actual.mean,
    r => { r.checks[0].actual.mean = null },
    r => { r.checks[0].reported.mean = 1.2 },
    r => { r.checks[0].reported.mean = '1e999' },
    r => { r.checks[0].actual.sd = JSON.parse('1e999') },
    r => { r.checks[0].issues = [false] },
    r => { r.pdf.documents[0].checks = [] },
    r => { r.pdf.documents[0].checks = { a: Number.MAX_SAFE_INTEGER, b: 1 } },
    r => { r.pdf.documents[0].tables[0].headers = [{}] },
    r => { r.pdf.notes = '说明' },
    r => r.matches.push(null),
    r => r.checks.push(...Array(30).fill(r.checks[0]), { ...r.checks[0], reported: {} }),
  ]) {
    const r = report()
    change(r)
    assert.throws(() => readReport(r), String(change))
  }
})
