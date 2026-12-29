// Native service boundaries are mocked here. The offline Python computation runs for real.
import assert from 'node:assert/strict'
import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile, readdir, symlink } from 'node:fs/promises'
import path from 'node:path'
import test from 'node:test'
import { createAssistant } from '../dsh-plugin/assistant.js'

const origin = 'http://127.0.0.1:18001'
const data = Buffer.from('station,rain_mm\nA,2.3\nB,0.1\nC,-999\nD,1.4\nE,4.2\n')
const fileId = 'a'.repeat(32)
const source = 'b'.repeat(32)
const digest = createHash('sha256').update(data).digest('hex')
const failed = { ok: false }
const connected = { ok: true, count: 1 }
process.env.EMBER_PYTHON ||= path.resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
process.env.EMBER_STATIONS = path.resolve('examples/stations.py')

async function fixture(t, target = origin) {
  await mkdir('.tmp', { recursive: true })
  const workspace = await mkdtemp(path.resolve('.tmp/assistant-'))
  const binding = randomUUID()
  const token = randomBytes(32).toString('base64url')
  const connect = { action: 'connect', binding, member: 'alice', project: 'lab', token }
  const run = { action: 'run', binding, fileId }
  const disconnect = { action: 'disconnect', binding }
  const state = {
    registrations: 0, status: { state: 'connected', toolCount: 2 }, calls: [],
    catalog: [{ id: source, dataset: '测站降雨样例', version: 'v3',
      files: [{ id: fileId, name: 'rain.csv', size: data.length, sha256: digest }] }],
    block: { source, version: 'v3', next_offset: null, base64: data.toString('base64') }
  }
  const ctx = {
    mcpManager: {
      list: () => state.live ? [{ name: 'ember-personal', status: state.status }] : [],
      register(name, config) {
        state.registrations++
        assert.equal(name, 'ember-personal')
        assert.equal(config.url, origin + '/mcp/lab')
        assert.ok(config.headers.Authorization === 'Bearer ' + token)
        state.live = true
        return () => { state.live = false }
      }
    },
    tools: {
      get: () => state.live,
      async execute({ calls: [call] }) {
        state.calls.push(call.name)
        if (state.error) throw Error(token)
        const list = call.name === 'mcp__ember-personal__list_datasets'
        if (!list) assert.equal(call.name, 'mcp__ember-personal__read_dataset_file')
        assert.deepEqual(JSON.parse(call.arguments), list ? {} : { file_id: fileId, offset: 0 })
        const text = JSON.stringify(list ? state.catalog : state.block)
        return { results: [{ result: { value: { content: [{ type: 'text', text }] } } }] }
      }
    }
  }
  const assistant = createAssistant(ctx, target, workspace)
  t.after(() => assistant.dispose())
  return { ...assistant, workspace, state, connect, run, disconnect }
}

test('one binding at a time, no pathname input, separate Windows-safe results', async t => {
  const { request, dispose, workspace, state, connect, run, disconnect } = await fixture(t)
  const other = randomUUID()
  const responses = await Promise.all([connect, { ...connect, binding: other }, { ...disconnect, binding: other },
    { ...run, binding: other }, { ...connect, member: 'bob' }, { ...run, directory: '..' }].map(request))
  assert.deepEqual(responses, [connected, failed, failed, failed, failed, failed])
  assert.deepEqual(await request(connect), connected)
  const first = await request(run)
  assert.equal(first.summary, '有效 4 站，缺测 1 站，平均降雨量 2.0 mm')
  assert.equal(path.isAbsolute(first.directory), true)
  assert.ok(first.directory.startsWith(workspace + path.sep))
  assert.deepEqual((await readdir(first.directory)).sort(), ['rain.csv', 'result.csv'])
  assert.deepEqual(await readFile(path.join(first.directory, 'rain.csv')), data)
  assert.match(await readFile(path.join(first.directory, 'result.csv'), 'utf8'), /4,1,2\.0,4\.2/)
  assert.notEqual((await request(run)).directory, first.directory)
  assert.deepEqual(await request(disconnect), { ok: true })
  assert.deepEqual(await request({ ...connect, binding: other, member: 'ALICE' }), connected)
  assert.deepEqual(await request(disconnect), failed)
  assert.deepEqual(await request(run), failed)
  const second = await request({ ...run, binding: other })
  assert.notEqual(path.dirname(first.directory).toLowerCase(), path.dirname(second.directory).toLowerCase())
  dispose()
  assert.equal(state.live, false)
  assert.deepEqual(await request(connect), failed)
})

test('only the verified v3 sample may be saved, including after a grant change', async t => {
  const { request, workspace, state, connect, run } = await fixture(t)
  assert.deepEqual(await request(connect), connected)
  const original = state.block
  for (const patch of [{ source: fileId }, { version: 'v4' }, { next_offset: 1 },
    { base64: Buffer.alloc(data.length).toString('base64') }]) {
    state.block = { ...original, ...patch }
    assert.deepEqual(await request(run), failed)
  }
  state.block = original
  state.catalog[0].files[0].sha256 = '0'.repeat(64)
  assert.deepEqual(await request(run), failed)
  state.catalog = []
  assert.deepEqual(await request(run), failed)
  assert.equal(state.calls.at(-1), 'mcp__ember-personal__list_datasets')
  assert.deepEqual(await readdir(workspace), [])
})

test('reject junctions, invalid identifiers and unexpected endpoints', async t => {
  const { request, workspace, state, connect, run } = await fixture(t)
  for (const patch of [{ member: ['alice'] }, { project: '../lab' }, { token: 'x' }, { server: origin }]) {
    assert.deepEqual(await request({ ...connect, ...patch }), failed)
  }
  assert.equal(state.registrations, 0)
  const other = await fixture(t, 'https://example.invalid')
  assert.deepEqual(await other.request(other.connect), failed)
  assert.equal(other.state.registrations, 0)
  const id = createHash('sha256').update('alice').digest('hex').slice(0, 16)
  await symlink(other.workspace, path.join(workspace, 'member-alice-' + id), 'junction')
  assert.deepEqual(await request(connect), connected)
  assert.deepEqual(await request(run), failed)
  assert.deepEqual(await readdir(other.workspace), [])
})

test('failed discovery or credential rejection removes the registration and hides diagnostics', async t => {
  const { request, state, connect } = await fixture(t)
  state.status.toolCount = 3
  assert.deepEqual(await request(connect), failed)
  assert.equal(state.live, false)
  state.status.toolCount = 2
  state.error = true
  assert.deepEqual(await request(connect), failed)
  assert.equal(state.live, false)
  state.error = false
  state.catalog = []
  assert.deepEqual(await request(connect), { ok: true, count: 0 })
})
