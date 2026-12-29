window.__ModuleLoader__.load({
  id: 'ember-research-panel',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const icon = () => h('svg', { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none',
      stroke: 'currentColor', strokeWidth: 1.7, strokeLinejoin: 'round' },
      h('path', { d: 'M10 3h4 M11 3v7L4 19a1 1 0 0 0 1 2h14a1 1 0 0 0 1-2l-7-9V3 M8 14h8' }))
    function Panel() {
      const [config, setConfig] = React.useState(undefined)
      const frame = React.useRef(null)
      React.useEffect(() => {
        const controller = new AbortController()
        fetch('/ember-team-origin', { headers: { 'X-Ember-Panel': '1' }, signal: controller.signal,
          cache: 'no-store', redirect: 'error' })
          .then(r => r.ok ? r.json() : null)
          .then(value => setConfig(value?.origin ? value : null))
          .catch(() => { if (!controller.signal.aborted) setConfig(null) })
        return () => controller.abort()
      }, [])
      React.useEffect(() => {
        if (!config?.personal) return
        let binding
        const request = body => fetch('/ember-team-tools', {
          method: 'POST', headers: { 'X-Ember-Panel': '1', 'Content-Type': 'application/json' },
          body: JSON.stringify(body), cache: 'no-store', redirect: 'error',
          keepalive: body.action === 'disconnect'
        }).then(r => r.ok ? r.json() : { ok: false }).catch(() => ({ ok: false }))
        // A browser outage also blocks loopback fetch. Retain the binding ID
        // (never the token) so reconnect can finish the interrupted release.
        const release = async () => {
          const previous = binding
          if (!previous) return
          const result = await request({ action: 'disconnect', binding: previous })
          if (result.ok && binding === previous) binding = undefined
        }
        async function message(event) {
          if (event.origin !== config.origin || event.source !== frame.current?.contentWindow ||
              event.data?.type !== 'ember-assistant' || event.ports.length !== 1) return
          const { type, ...body } = event.data
          const port = event.ports[0]
          if (body.action === 'connect') {
            if (binding) await release()
            binding = body.binding
          }
          const result = await request(body)
          if (body.action === 'disconnect' && result.ok && binding === body.binding) binding = undefined
          port.postMessage(result)
          port.close()
        }
        window.addEventListener('message', message)
        window.addEventListener('pagehide', release)
        window.addEventListener('online', release)
        const panel = frame.current
        panel.addEventListener('load', release)
        return () => {
          window.removeEventListener('message', message)
          window.removeEventListener('pagehide', release)
          window.removeEventListener('online', release)
          panel.removeEventListener('load', release)
          release()
        }
      }, [config])
      if (!config) return h('div', { style: { padding: 32 } }, config === null
        ? '未连接科研服务。请核对本机 EMBER_ORIGIN 和课题组批准的 HTTPS 地址。' : '正在连接课题组…')
      return h('iframe', { ref: frame, src: config.origin, title: '课题组', referrerPolicy: 'no-referrer',
        sandbox: 'allow-forms allow-same-origin allow-scripts allow-downloads allow-popups allow-popups-to-escape-sandbox',
        style: { width: '100%', height: '100%', border: 0, display: 'block' } })
    }
    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: 'ember-lab' }, Panel))
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: 'ember-lab', order: -1, label: '课题组'
        }, icon))
      }
    }
  },
  meta: () => ({ stylesheets: {} })
})
