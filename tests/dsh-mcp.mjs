// Windows DSH Web smoke test. Only synthetic credentials and loopback endpoints.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const stub = process.argv.includes('--stub')
const origin = process.env.EMBER_TEST_ORIGIN || 'http://127.0.0.1:8767'
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
const install = path.join(process.env.LOCALAPPDATA, 'Programs/DeepSeek Harness')
mkdirSync('.tmp', { recursive: true })
const root = mkdtempSync(path.resolve('.tmp/dsh-mcp-'))
const members = ['alice', 'bob']
const sessions = new Map()
const tokens = new Map()
const events = []

// Keep the header only in memory. The report never contains tokens, request bodies or DSH URLs.
const server = http.createServer(async (req, res) => {
  const member = members.find(name => req.headers.authorization === 'Bearer ' + tokens.get(name))
  if (!member || req.url !== '/mcp/lab') {
    res.writeHead(403).end()
    return
  }
  if (req.method !== 'POST') {
    res.writeHead(405, { Allow: 'POST' }).end()
    return
  }
  let raw = ''
  for await (const chunk of req) raw += chunk
  const { id, method, params } = JSON.parse(raw)
  events.push({ member, method, version: params?.protocolVersion || req.headers['mcp-protocol-version'] })
  if (id === undefined) {
    res.writeHead(202).end()
    return
  }
  let result
  if (method === 'initialize') {
    result = {
      protocolVersion: '2025-06-18', capabilities: { tools: {} },
      serverInfo: { name: 'ember-test', version: '0.1' },
    }
  } else if (method === 'tools/list') {
    result = { tools: [{ name: 'list_datasets', description: 'List datasets', inputSchema: { type: 'object', properties: {} } }] }
  }
  const reply = result ? { result } : { error: { code: -32601, message: 'Method not found' } }
  res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ jsonrpc: '2.0', id, ...reply }))
})

async function api(member, route, body) {
  const headers = { 'Content-Type': 'application/json' }
  if (sessions.has(member)) headers.Authorization = 'Bearer ' + sessions.get(member)
  const res = await fetch(origin + '/api' + route, {
    method: body === undefined ? 'GET' : 'POST', redirect: 'error',
    headers, body: JSON.stringify(body), signal: AbortSignal.timeout(5000),
  })
  assert.ok(res.ok, route + ' failed with ' + res.status)
  return res.json()
}

async function login(member) {
  const login = await api(member, '/login', { username: member, password: 'Test-pass-1234' })
  sessions.set(member, login.token)
  if (member !== 'ops') {
    const auth = await api(member, '/projects/lab/mcp-token', {})
    assert.ok(auth.token && auth.token !== login.token && auth.token !== tokens.get(member))
    tokens.set(member, auth.token)
  }
}

async function readCatalog(member) {
  return fetch(origin + '/mcp/lab', {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(5000),
    headers: {
      'Content-Type': 'application/json', Accept: 'application/json, text/event-stream',
      Authorization: 'Bearer ' + tokens.get(member), 'MCP-Protocol-Version': '2025-11-25',
    },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'list_datasets', arguments: {} } }),
  })
}

// Direct Node requests test authorization without generating an LLM turn in the Web profile.
async function verifyCatalogAndLogout(member) {
  const visible = await api(member, '/projects/lab/datasets')
  const result = await (await readCatalog(member)).json()
  const entries = JSON.parse(result.result.content[0].text)
  assert.ok(JSON.stringify(visible) === JSON.stringify(entries))
  await api(member, '/logout', {})
  sessions.delete(member)
  const denied = await readCatalog(member)
  assert.equal(denied.status, 401)
  await denied.body.cancel()
  events.push({ member, method: 'node/tools/call', count: entries.length, afterLogout: denied.status })
}

let cursor = 0
async function readAudit(member) {
  let rows
  do {
    rows = await api('ops', '/ops/audit?after=' + cursor)
    for (const row of rows) {
      cursor = row.id
      if (row.actor === member && row.project === 'lab' && row.result === 'ok' &&
        ['mcp.initialize', 'mcp.tools.list'].includes(row.action)) {
        events.push({ member, method: row.action.slice(4).replace('.', '/'), id: row.id })
      }
    }
  } while (rows.length === 500)
}

async function run(member) {
  if (!stub) await readAudit(null)
  const start = events.length
  const work = path.join(root, member)
  const patch = path.join(work, 'probe.yml')
  const env = {}
  for (const key of ['SystemRoot', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'LOCALAPPDATA',
    'APPDATA', 'ProgramFiles', 'USERPROFILE', 'SystemDrive', 'PROCESSOR_ARCHITECTURE']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  Object.assign(env, {
    ELECTRON_RUN_AS_NODE: '1', DSH_HOME: path.join(work, 'home'), DSH_AGENTS_HOME: path.join(work, 'agents'),
    DSH_TELEMETRY_MODE: 'DISABLED', TEMP: work, TMP: work, EMBER_MCP_TOKEN: tokens.get(member),
  })
  mkdirSync(work, { recursive: true })
  const endpoint = (stub ? 'http://127.0.0.1:' + server.address().port : origin) + '/mcp/lab'
  writeFileSync(patch, [
    '- id: session-log-deepseek', '  config:', '    enabled: false',
    '- id: workspace-controller', '  config:', '    documentsDirectory: !!js process.cwd()',
    '- id: mcp-manager', '  config:', '    servers:', '      ember:',
    '        transport: streamable-http', '        url: ' + endpoint,
    '        headers:', "          Authorization: 'Bearer ${credential:EMBER_MCP_TOKEN}'", '',
  ].join('\n'))
  const child = spawn(path.join(install, 'DeepSeek Harness.exe'), [
    '--expose-internals', path.join(install, 'resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'),
    '--profile', 'web', '--patch', patch, '--no-open', '--port', '0',
  ], { cwd: work, env, windowsHide: true })
  let logs = ''
  const capture = chunk => { logs = (logs + chunk).slice(-3000) }
  child.stdout.on('data', capture)
  child.stderr.on('data', capture)
  const end = once(child, 'exit')
  try {
    for (let i = 0; i < 80; i++) {
      await delay(250)
      if (child.exitCode !== null) break
      if (!stub) await readAudit(member)
      const methods = events.slice(start).filter(e => e.member === member).map(e => e.method)
      if (methods.includes('initialize') && methods.includes('tools/list')) return
    }
    console.error(logs.replaceAll(tokens.get(member), '[redacted]').replace(/https?:\/\/\S+|[\w-]{30,}/g, '[redacted]'))
    throw Error('DSH tools/list missing for ' + member)
  } finally {
    if (child.exitCode === null) child.kill()
    await end
  }
}

try {
  if (stub) {
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    for (const member of members) tokens.set(member, randomUUID())
  } else {
    for (const member of [...members, 'ops']) await login(member)
  }
  assert.ok(tokens.get('alice') !== tokens.get('bob'))
  for (const member of members) {
    await run(member)
    if (!stub) await verifyCatalogAndLogout(member)
  }
  if (!stub) {
    await login('alice')
    await run('alice')
    await verifyCatalogAndLogout('alice')
  }
  console.log('PASS DSH Web, independent MCP sessions, no model calls')
} finally {
  if (stub) server.close()
  for (const member of sessions.keys()) await api(member, '/logout', {})
  writeFileSync(path.join(root, 'events.json'), JSON.stringify(events, null, 2))
  console.log(path.relative(process.cwd(), root), events)
}
