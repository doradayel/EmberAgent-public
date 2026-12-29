import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import path from 'node:path'
import { chromium } from 'playwright'
import { teamOrigin } from '../dsh-plugin/host.js'

const base = path.resolve('.tmp/dsh-pilot')
const install = path.join(process.env.LOCALAPPDATA, 'Programs/DeepSeek Harness')
const origin = process.env.EMBER_TEST_ORIGIN || 'http://127.0.0.1:8767'
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
for (const url of [undefined, 'http://untrusted.example', 'https://a@b', 'https://x/?token=bad', 'file:///tmp']) {
  assert.equal(teamOrigin(url), null)
}
assert.equal(teamOrigin('https://intranet.example:8443'), 'https://intranet.example:8443')
const env = {}
for (const key of ['SystemRoot','WINDIR','PATH','PATHEXT','COMSPEC','LOCALAPPDATA','APPDATA','ProgramFiles','USERPROFILE','SystemDrive','PROCESSOR_ARCHITECTURE']) {
  if (process.env[key]) env[key] = process.env[key]
}
Object.assign(env, {
  ELECTRON_RUN_AS_NODE: '1', DSH_HOME: path.join(base, 'home'), EMBER_ORIGIN: origin,
  DSH_TELEMETRY_MODE: 'DISABLED', DSH_AGENTS_HOME: path.join(base,'agents'),
  TEMP: path.join(base, 'temp'), TMP: path.join(base, 'temp')
})
const child = spawn(path.join(install, 'DeepSeek Harness.exe'), [
  '--expose-internals', path.join(install, 'resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'),
  '--profile', 'web', '--patch', path.join(base,'workspace.yml'), '--no-open', '--port', '0'
], { cwd: path.join(base, 'work'), env, windowsHide: true })

let browser, page
try {
  const address = await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(Error('DSH startup timed out')), 25000)
    let logs = ''
    const report = chunk => {
      logs += chunk
      const url = logs.match(/http:\/\/127\.0\.0\.1:\d+[^\s\x1b]*/)
      if (url) {
        clearTimeout(timeout)
        resolve(url[0])
      }
    }
    child.stdout.on('data', report)
    child.stderr.on('data', report)
    child.once('error', reject)
    child.once('exit', code => {
      clearTimeout(timeout)
      if (code) console.log(logs.replace(/https?:\/\/\S+/g,'(address)').slice(-1200))
      reject(Error('DSH exited'))
    })
  })
  browser = await chromium.launch({ channel: 'chrome', headless: true,
    args:['--disable-background-networking','--disable-sync','--disable-component-update','--no-first-run'] })
  const context = await browser.newContext({ viewport:{width:1400,height:895}, locale:'zh-CN', serviceWorkers:'block' })
  const blocked = new Set()
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    if ([new URL(address).origin, origin].includes(url.origin)) return route.continue()
    blocked.add(url.hostname)
    return route.abort()
  })
  page = await context.newPage()
  page.setDefaultTimeout(10000)
  page.on('pageerror', error => console.log('page error', error.message.slice(0,240)))
  await page.goto(address, {waitUntil:'domcontentloaded'})
  const panel = page.getByText('课题组', {exact:true}).first()
  await panel.waitFor()
  const welcome = page.getByRole('button', {name:'继续',exact:true})
  if (await welcome.waitFor({timeout:2000}).then(()=>true,()=>false)) await welcome.click()
  const setup = page.getByText('添加 API Key', {exact:true}).first()
  if (await setup.waitFor({timeout:1800}).then(()=>true,()=>false)) await page.keyboard.press('Escape')
  await panel.click()
  assert.equal(await page.getByText('无法创建默认工作区',{exact:false}).count(),0)
  const lab = page.frameLocator('iframe[title="课题组"]')
  for (const member of ['alice','bob']) {
    await lab.locator('[name=username]').fill(member)
    await lab.locator('[name=password]').fill('Test-pass-1234')
    await lab.locator('#login button').click()
    await lab.getByRole('heading',{ name:'数据目录' }).waitFor()
    const dataset = lab.getByText('测站降雨样例', {exact:true}).first()
    if (member === 'alice') {
      await dataset.waitFor()
      await page.screenshot({path:path.join(base,'alice.png')})
    } else {
      await lab.getByText('暂无可读取的数据',{exact:true}).waitFor()
      assert.equal(await dataset.count(),0)
    }
    await lab.getByRole('button',{name:'退出登录'}).click()
    await lab.locator('#login').waitFor()
  }
  console.log('PASS DSH Web sidebar, personal sessions, project catalog, logout. Blocked page hosts:', [...blocked])
} catch (error) {
  if (page) {
    await page.screenshot({path:path.join(base,'trouble.png')})
    console.log((await page.locator('body').innerText()).slice(-450))
  }
  throw error
} finally {
  if (browser) await browser.close()
  if (child.exitCode === null) {
    const ended = once(child,'exit')
    child.kill()
    await ended
  }
}
