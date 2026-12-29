// Executed with the installed desktop runtime in Node mode and private, empty user roots.
import assert from 'node:assert/strict'
import { dirname, join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const bundle = join(dirname(process.execPath), 'resources/app.asar/dsh/node_modules/@deepseek-ai')
const { FileSystemSkillProvider } = await import(pathToFileURL(join(bundle, 'dsh-skill-filesystem/lib/index.js')))
const { signal } = new AbortController()
const ctx = { inject() {}, get() {}, logger: { warn() { throw Error('Unexpected discovery warning') } } }
const provider = new FileSystemSkillProvider(ctx, { signal, invalidate() {} }, { watch: false })
try {
  for (const [folder, count] of [['lab', 1], ['control', 0], ['lab/sub', 1], ['control', 0]]) {
    const options = { cwd: resolve(folder), signal }
    const list = await provider.list(options)
    assert.ok(Array.isArray(list))
    assert.equal(list.length, count)
    if (!count) continue
    const entry = await provider.get(list[0], options)
    assert.equal(entry.name, 'rainfall-clean')
    assert.equal(entry.source, 'project-dsh')
    assert.match(entry.content, /sample\.csv/)
  }
} finally {
  await provider.dispose()
}
console.log('PASS DSH project-only provider')
