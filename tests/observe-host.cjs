// Only injected into the temporary DSH verification process. Never record addresses or payloads.
const { Socket } = require('node:net')
const { appendFileSync } = require('node:fs')
const output = process.env.EMBER_NETWORK_OBSERVATION
const bridge = new URL(process.env.EMBER_ORIGIN)
const original = Socket.prototype.connect
appendFileSync(output, 'started\n')
Socket.prototype.connect = function (...args) {
  const first = Array.isArray(args[0]) ? args[0][0] : args[0]
  const { host, port, path } = typeof first === 'object'
    ? first : { port: first, host: typeof args[1] === 'string' ? args[1] : undefined }
  if (!path) {
    const local = ['127.0.0.1', '::1', 'localhost', undefined].includes(host)
    const kind = !local ? 'blocked' : host === bridge.hostname && String(port) === bridge.port ? 'bridge' : 'loopback'
    appendFileSync(output, kind + '\n')
    if (!local) throw Error('Unapproved destination in synthetic verification')
  }
  return original.apply(this, args)
}
