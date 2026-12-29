// Anonymous, with the same explicit certificate as the Python transport.
import { readFileSync } from 'node:fs'
import { request } from 'node:https'
import { isIP } from 'node:net'
import { lookup } from 'node:dns'
import assert from 'node:assert/strict'
const { host, port, ca } = JSON.parse(readFileSync(0, 'utf8'))
const privateIP = ip => isIP(ip) === 4 && /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip)
if (isIP(host)) assert.ok(privateIP(host))
const resolve = (name, options, cb) => lookup(name, { all: true, family: 4 }, (error, rows) => {
  if (error || !rows.length || !rows.every(row => privateIP(row.address))) return cb(Error('DNS'))
  return options.all ? cb(null, rows) : cb(null, rows[0].address, 4)
})
for (const [path, method, expected] of [['/health', 'GET', 200], ['/api/me', 'GET', 401], ['/mcp/lab', 'POST', 401]]) {
  await new Promise((ok, fail) => {
    const req = request({ host, port, path, method, ca, lookup: resolve, agent: false, family: 4,
      minVersion: 'TLSv1.2', rejectUnauthorized: true, headers: { 'Content-Type': 'application/json' } }, res => {
      res.resume()
      if (!res.socket.authorized || res.statusCode !== expected) return fail(Error('Unexpected response'))
      res.on('end', ok)
    })
    req.on('error', fail).setTimeout(12000, () => req.destroy(Error('Timeout')))
    req.end(method === 'POST' ? '{}' : undefined)
  })
}
console.log(JSON.stringify({ node: process.versions.node, electron: process.versions.electron ?? null }))
