// Build the exact, previewed attachment from an allowlist. Never serialize the job or report.
import { h, api, modal, pair, field, area, check, select, colleagues, person, hint, Failure } from './ui.js'
import { publishSnapshot } from './data.js'

export async function sharePlugin(job) {
  if (job.plugin !== 'paper-data-check' || job.state !== 'done' || !job.sources.length ||
      job.sources.length > 32 || !job.summary) throw new Failure(422, '请核对运行状态及来源版本。')
  const list = await api('/datasets')
  const sources = job.sources.map(id => list.find(row => row.id === id))
  if (sources.some(row => !row)) throw new Failure(403, '来源版本已不可用。')
  const mentors = colleagues().filter(m => m.roles.includes('mentor'))
  const s = job.summary
  let preview
  modal('分享核对摘要', h`
    ${hint('只分享下方预览的统计摘要和手写说明。原文、文件名、核对明细和截图留在本机。')}
    ${job.localCount > 0 && h`<p>本次还读取了 ${job.localCount} 个本机文件。请核实这些材料允许生成对外摘要，并确认没有遗漏受限来源。</p>`}
    ${field('指定导师', select('mentor', mentors))}
    ${field('送审版本标签', h`<input name="label" maxlength="120" value="${s.label}" required ${s.label && 'readonly'}>`)}
    ${field('给导师的复核说明', area('notes', '', '请说明已复核的范围和仍需核实的问题，勿填原始数值或路径。', 3, 1500))}
    ${check('本人已核对全部来源，并确认导师有权接收这些材料的摘要。')}`, {
    submit: '确认并上传',
    preview(form) {
      const mentor = form.get('mentor')
      const label = form.get('label').trim()
      const notes = form.get('notes').trim()
      if (!mentors.some(m => m.id === mentor) || !notes || !label || (s.label && s.label !== label)) {
        throw new Failure(422, '请核对指定导师、版本标签和说明。')
      }
      const code = 'PaperDataCheck ' + job.version
      const parameters = '送审标签 ' + label
      const content = [
        '投稿前核对摘要 · ' + code, parameters,
        '读取 ' + s.files + ' 份文件，PDF ' + s.documents + ' 篇，共 ' + s.pages + ' 页、' + s.tables + ' 张表。',
        'PDF 数值检查 ' + s.tests + ' 次（含范围判断），未执行数值检查的论文 ' + s.unchecked + ' 篇，无可读文字 ' + s.unread + ' 页。',
        '统计汇总核对 ' + s.checks + ' 项，其中 ' + s.issues + ' 项需复核。',
        '严格序列比对 ' + s.covered + ' 个值，提取 ' + s.numbers + ' 个值。',
        '运行错误 ' + s.errors + ' 条，引擎跳过文件 ' + s.ignored + ' 份，补充说明 ' + s.notes + ' 条。',
        '范围限本次提交给引擎的材料，不含目录预筛跳过项或来源版本中未选的文件。',
        '请结合原始记录人工复核。摘要由作者提供，不能单独证明原件或数据真实性。',
        '', '作者说明', notes,
      ].join('\n')
      const file = new File([content], 'check-summary.txt', { type: 'text/plain;charset=utf-8' })
      preview = {
        item: {
          sources: job.sources, recipients: [mentor], notes, code, parameters, skills: '无',
          files: [{ name: file.name, size: file.size }],
        },
        file,
      }
      return h`<dl>${pair('接收人', person(mentor))}
        ${pair('来源版本', sources.map(d => d.dataset + ' · ' + d.version).join('、'))}
        ${pair('文件', file.name)}${pair('Skill', '无')}</dl>
        <pre class="prose">${content}</pre>
        ${hint('确认后生成定向成果快照。可将快照的 EV 编号填入当轮送审，撤回送审不会撤回快照。')}`
    },
    async onSubmit() {
      const members = await api('/members')
      if (!members.some(m => m.id === preview.item.recipients[0] && m.roles.includes('mentor'))) {
        throw new Failure(403, '指定导师资格已变化，请重新检查。')
      }
      await publishSnapshot(preview.item, [preview.file])
    },
  })
}
