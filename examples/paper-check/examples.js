// Excerpts from five synthetic 0.2.0 reports. Paths, hashes and raw rows omitted.
const shortTable = { file: '另一组.tsv', sheet: '数据', covered: 0, numbers: 2, rand_count: 0 }
const shortReport = {
  version: '0.2.0', files: [{ file: shortTable.file }], sheets: [shortTable],
  ignored: [], matches: [], duplicates: [], checks: [], errors: [],
}
const emptyPdf = { documents: [], image_pairs: [], reuse: [], plot_matches: [], notes: [] }
const damaged = { ...shortReport, errors: ['损坏.pdf 未完成 · PDF 无法打开'], pdf: emptyPdf }

function comparison(headers, numbers, checks, findings) {
  const book = { file: 'book.xlsx', sheet: 'Sheet1' }
  const csv = { file: '模拟.csv', sheet: '数据' }
  const file = '测试稿.pdf'
  const sheets = [
    { ...book, covered: 0, numbers: 4, rand_count: 1, rand_examples: ['C2'] },
    shortTable,
    { ...csv, covered: 16, numbers: 32, rand_count: 0 },
    { file, sheet: 'p1 表1', covered: 0, numbers, rand_count: 0 },
  ]
  return {
    ...shortReport, sheets, files: sheets.map(s => ({ file: s.file })),
    matches: [{ ...csv, address: 'B2:B17', n: 16, generator: 'Python random.random', seed: 42, role: '待确认' }],
    checks: [{
      ...book, address: 'B2:B5', source: '清单', issues: ['均值不一致'],
      reported: { n: '4', mean: '3.50', sd: '1.29' }, actual: { n: 4, mean: 2.5, sd: 1.2909944487358056 },
    }],
    pdf: { ...emptyPdf, documents: [{
      file, pages: [{ page: 1, source: '文本层' }], tables: [{ name: 'p1 表1', headers }],
      checks, findings, notes: [],
    }] },
  }
}

const examples = [
  {
    tab: '指标差异', title: '首行方法名为 Model A',
    note: '程序识别出 3 行和 3 个指标，发现 Beta 行的 MAE 大于 RMSE。切换到“漏检对照”，观察只改首行名称后的结果。',
    report: comparison(['MSE', 'RMSE', 'MAE'], 9, { '误差非负': 9, 'MSE 与 RMSE': 3, 'MAE 与 RMSE': 3 }, [{
      kind: 'MAE 与 RMSE', table: 'p1 表1', where: 'Beta', priority: '优先核对',
      reason: 'MAE 4.00 与 RMSE 3.00 换算后顺序异常。同一样本、同一权重下 MAE 应不超过 RMSE。',
    }]),
  },
  {
    tab: '漏检对照', title: '首行方法名为 Alpha',
    note: '只把首行方法名从 Model A 改为 Alpha。程序把首行的三个数当成了表头，漏掉了 Beta 行的差异。请查看“检查范围”中的表头。',
    report: comparison(['4.00', '2.00', '1.50'], 6, {}, []),
  },
  {
    tab: '部分完成', title: '一份可读表格和一份损坏的 PDF',
    note: '表格可读，PDF 读取失败。报告只覆盖可读部分。', report: damaged,
  },
  {
    tab: '读取失败', title: '仅有一份损坏的 PDF',
    note: '引擎也生成了报告，但没有成功读取任何输入。', report: { ...damaged, files: [], sheets: [] },
  },
  {
    tab: '序列无覆盖', title: '仅有两个数值的短表',
    note: '程序读到了表格。这张表没有达到比对所需的连续数值长度。', report: shortReport,
  },
]
