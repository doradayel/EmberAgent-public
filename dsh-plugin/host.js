import { createAssistant } from './assistant.js'

export const inject = ['webServer', 'mcpManager', 'tools']

export function teamOrigin(value) {
  if (!value || !/^(?:https:\/\/[a-zA-Z0-9.-]+(?::\d+)?|http:\/\/127\.0\.0\.1:\d+)\/?$/.test(value)) return null
  try {
    return new URL(value).origin
  } catch {
    return null
  }
}

export function apply(ctx) {
  const origin = teamOrigin(process.env.EMBER_ORIGIN)
  const personal = process.env.EMBER_PERSONAL === '1' && origin?.startsWith('http://127.0.0.1:')
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: '/ember-team-origin', auth: 'required',
    handler(req, res, peer) {
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.setHeader('Cache-Control', 'no-store')
      if (!peer || req.method !== 'GET' || req.headers['x-ember-panel'] !== '1') {
        res.writeHead(403)
        return res.end('{}')
      }
      res.end(JSON.stringify({ origin, personal }))
    }
  }), 'EmberAgent team origin')

  if (!personal) return
  // The only upstream credential seen here is the session's read-only MCP token.
  // No login password, REST bearer or arbitrary tool names cross this endpoint.
  const assistant = createAssistant(ctx, origin, process.cwd())
  ctx.effect(() => () => assistant.dispose(), 'Personal MCP connection')
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: '/ember-team-tools', auth: 'required',
    async handler(req, res, peer) {
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.setHeader('Cache-Control', 'no-store')
      if (!peer || req.method !== 'POST' || req.headers['x-ember-panel'] !== '1' ||
          req.headers.origin !== 'http://' + req.headers.host ||
          req.headers['content-type'] !== 'application/json' ||
          !(Number(req.headers['content-length']) <= 1024)) {
        res.writeHead(403)
        return res.end('{}')
      }
      try {
        let raw = ''
        for await (const chunk of req) raw += chunk
        res.end(JSON.stringify(await assistant.request(JSON.parse(raw))))
      } catch {
        res.end('{"ok":false}')
      }
    }
  }), 'Personal MCP tools')
}
