// Only shipped adapters are trusted. Server data and local manifests never name executable modules.
export const catalog = [{
  id: 'paper-data-check',
  version: '0.2.0',
  name: '论文数据核对',
  packageName: 'PaperDataCheck-0.2.0-Windows-x64.zip',
  platform: 'Windows x64',
  description: '从 PDF 和实验表格中定位指标差异、重复数据和图像线索。安装原版 ZIP 后可在本机核对，也可直接读取已有报告。',
  inputs: ['.pdf', '.xlsx', '.csv', '.tsv'],
  entryPoints: ['reviews.beforeSubmit', 'datasets.selection', 'tools.openReport'],
  action: '本机核对',
  readLabel: '导入核对报告',
  readReport: async report => (await import('./paper-check.js')).readReport(report),
  configure: async () => (await import('./paper-check.js')).configure(),
  summary: async job => (await import('./paper-check.js')).summary(job.summary, job),
  shareLabel: '分享核对摘要',
  share: async job => (await import('./plugin-share.js')).sharePlugin(job),
}]
