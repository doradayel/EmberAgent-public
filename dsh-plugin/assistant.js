// DSH Web host only. Use the native MCP manager and tool pipeline without an LLM turn.
import { execFile } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const server = 'ember-personal'
const prefix = 'mcp__' + server + '__'
const executeFile = promisify(execFile)
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex')
// Match ember.demo.SAMPLE independently of labels and the remote manifest.
const sampleDigest = '49c9410f313dfe84152414bb68e705aa5d2abec581ed555f42f0bc46a4b237c7'
const identifier = /^[a-zA-Z0-9_-]{1,64}$/
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const objectId = /^[0-9a-f]{32}$/
const matches = (pattern, value) => typeof value === 'string' && pattern.test(value)

function check(condition) {
  if (!condition) throw new Error('Assistant unavailable')
}

async function call(ctx, tool, args, signal) {
  const name = prefix + tool
  check(ctx.tools.get(name))
  const { results } = await ctx.tools.execute({
    calls: [{ type: 'tool-call', id: randomUUID(), name, arguments: JSON.stringify(args) }],
    signal
  })
  const result = results[0].result
  check(!result.isError && result.value.content[0].type === 'text')
  return JSON.parse(result.value.content[0].text)
}

async function catalog(ctx, signal) {
  const entries = await call(ctx, 'list_datasets', {}, signal)
  check(Array.isArray(entries))
  return entries
}

async function sample(ctx, fileId, signal) {
  const entries = await catalog(ctx, signal)
  const entry = entries.find(row => row.dataset === '测站降雨样例' && row.version === 'v3')
  const file = entry?.files.find(f => f.name === 'rain.csv' && f.id === fileId)
  check(file?.size === 47 && file.sha256 === sampleDigest && matches(objectId, entry.id))
  const block = await call(ctx, 'read_dataset_file', { file_id: fileId, offset: 0 }, signal)
  check(block.source === entry.id && block.version === entry.version && block.next_offset === null)
  const bytes = Buffer.from(block.base64, 'base64')
  check(bytes.length === file.size && bytes.toString('base64') === block.base64 && sha256(bytes) === file.sha256)
  return bytes
}

async function personalDirectory(workspace, { member, project }) {
  // The prefix avoids Windows device names. Preserve case distinctions even on NTFS.
  let parent = await realpath(workspace)
  for (const [role, id] of [['member', member], ['project', project]]) {
    parent = path.join(parent, role + '-' + id.slice(0, 12) + '-' + sha256(id).slice(0, 16))
    await mkdir(parent, { recursive: true, mode: 0o700 })
    check(await realpath(parent) === parent) // Reject pre-existing symlinks or junctions.
  }
  return mkdtemp(path.join(parent, 'stations-'))
}

async function summarize(workspace, session, bytes, signal) {
  const python = process.env.EMBER_PYTHON
  const script = process.env.EMBER_STATIONS || fileURLToPath(new URL('../examples/stations.py', import.meta.url))
  check(path.isAbsolute(python) && path.isAbsolute(script) && path.isAbsolute(workspace))
  signal.throwIfAborted()
  const directory = await personalDirectory(workspace, session)
  await writeFile(path.join(directory, 'rain.csv'), bytes, { flag: 'wx', mode: 0o600 })
  const env = {}
  for (const key of ['SystemRoot', 'WINDIR', 'TEMP', 'TMP']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  await executeFile(python, ['-I', '-B', '-S', script, 'rain.csv', 'result.csv'], {
    env, cwd: directory, windowsHide: true, signal, timeout: 10000
  })
  const csv = await readFile(path.join(directory, 'result.csv'), 'utf8')
  check(csv === 'valid_stations,missing_stations,mean_mm,max_mm\r\n4,1,2.0,4.2\r\n')
  const [, , mean, max] = csv.trim().split('\n')[1].split(',').map(Number)
  return { ok: true, directory, mean, max, summary: '有效 4 站，缺测 1 站，平均降雨量 2.0 mm' }
}

export function createAssistant(ctx, origin, workspace) {
  const manager = ctx.mcpManager
  const status = () => manager.list().find(item => item.name === server)?.status
  const lifetime = new AbortController()
  let active
  let queue = Promise.resolve()

  function release() {
    const current = active
    active = undefined
    current?.unregister()
  }

  async function dispatch(body) {
    const { action, binding, member, project, token, fileId } = body
    check(matches(uuid, binding) && (!active || binding === active.binding))
    const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(25000)])
    signal.throwIfAborted()
    if (action === 'disconnect') {
      check(Object.keys(body).length === 2 && active)
      release()
      return { ok: true }
    }
    if (action === 'run') {
      check(Object.keys(body).length === 3 && active && matches(objectId, fileId))
      const session = active
      const bytes = await sample(ctx, fileId, signal)
      return summarize(workspace, session, bytes, signal)
    }
    check(action === 'connect' && Object.keys(body).length === 5)
    check(matches(/^http:\/\/127\.0\.0\.1:\d{1,5}$/, origin) && new URL(origin).origin === origin)
    check(matches(identifier, member) && matches(identifier, project) && matches(/^[\w-]{43}$/, token))
    check(!active || (active.member === member && active.project === project))
    release()
    // Removal is asynchronous in DSH. Never dispatch to the previous registration.
    while (status()) await delay(50, undefined, { signal })
    const unregister = manager.register(server, {
      transport: 'streamable-http', url: origin + '/mcp/' + project,
      headers: { Authorization: 'Bearer ' + token }, startupTimeoutMs: 10000, toolCallTimeoutMs: 10000
    })
    active = { binding, member, project, unregister }
    try {
      while (status()?.state === 'connecting') await delay(50, undefined, { signal })
      check(status()?.state === 'connected' && status().toolCount === 2)
      check(ctx.tools.get(prefix + 'read_dataset_file'))
      return { ok: true, count: (await catalog(ctx, signal)).length }
    } catch (error) {
      release()
      throw error
    }
  }

  return {
    request(body) {
      // Serialize registration, reads and release. Never relay SDK errors or upstream bodies.
      queue = queue.then(() => dispatch(body)).catch(() => ({ ok: false }))
      return queue
    },
    dispose() {
      lifetime.abort()
      release()
    }
  }
}
