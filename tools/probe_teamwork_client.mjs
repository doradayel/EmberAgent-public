// Loaded only by probe_teamwork.py against its own disposable server and identities.
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const { origin, email, password, userId } = JSON.parse(readFileSync(0, 'utf8'))
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
assert.ok(email.endsWith('@example.test'))
const pkg = resolve(process.argv[2])
assert.equal(JSON.parse(readFileSync(join(pkg, 'package.json'))).version,'0.40.2')
const { TeamworkClient } = await import(pathToFileURL(join(pkg, 'lib/client.js')).href)
const contacts = new Set()
const request = (url, init) => {
  const address = new URL(url)
  assert.equal(address.origin, origin)
  contacts.add(address.origin)
  return fetch(url, {...init,redirect:'error'})
}

const cache = join(process.cwd(), 'client-cache.json')
const client = new TeamworkClient(origin, cache, request)
const auth = new URL(client.beginLogin())
const post = (path, data, cookie) => request(origin + '/api/auth/' + path, {
  method:'POST', headers:{ Origin:origin, 'Content-Type':'application/json', ...(cookie ? {cookie} : {}) },
  body:JSON.stringify(data),
})
const browser = await post('password/sign-in', { email, password })
assert.equal(browser.status,200)
const session = browser.headers.getSetCookie().map(line => line.split(';')[0]).join('; ')
const code = await post('plugin/code', {challenge:auth.searchParams.get('challenge')},session)
assert.equal(code.status,200)
await client.completeLogin((await code.json()).code)
await client.sync()
const teams = client.current().teams.length
const sameIdentity = (await client.profile()).id === userId
const credential = client.platformCredential()
const { TeamSkills, skillsDirectory } = await import(pathToFileURL(join(pkg, 'lib/team-skills.js')))
const { packSkill } = await import(pathToFileURL(join(pkg, 'lib/skill-archive.js')))
const { createHash } = await import('node:crypto')
const { mkdirSync, writeFileSync } = await import('node:fs')
const sample = join(process.cwd(), userId.replace(/[^a-zA-Z0-9_-]/g, '_') + '-sample')
mkdirSync(sample)
writeFileSync(join(sample, 'SKILL.md'), '---\nname: probe\ndescription: test only\n---\n# synthetic')
const archive = await packSkill(sample)
const sha256 = createHash('sha256').update(archive).digest('hex')
const skills = new TeamSkills(skillsDirectory(cache), async () => archive, () => { throw Error('install') })
const attached = new Set()
const attach = team => skills.attachTeam(team, { register(entry) {
  attached.add(team)
  assert.equal(entry.source, 'teamwork')
  return () => attached.delete(team)
} })
const first = attach('sample')
const other = attach('control')
await skills.apply({ teams: [{ teamId: 'sample', configs: [{ kind: 'skill', id: 'test', version: 1,
  data: { name: 'probe', archiveId: 'synthetic', description: 'test', sha256 } }] }] })
assert.deepEqual([...attached], ['sample'])
const copy = join(skillsDirectory(cache), 'sample', 'test@1', 'SKILL.md')
assert.ok(existsSync(copy))
first()
assert.equal(attached.size, 0)
assert.ok(existsSync(copy))
other()
await skills.apply(undefined)
assert.ok(!existsSync(copy))
await client.logout()
const old = await request(origin+'/api/configs',{headers:{Authorization:'Bearer '+credential}})
await post('sign-out', {}, session)
console.log(JSON.stringify({teams,sameIdentity, cacheRemoved:!existsSync(cache), tokenRemoved:!existsSync(client.tokenPath),
  afterLogout:old.status, origins:contacts.size, cacheInstall:true, keptOnDetach:true, removedOnEmptySync:true}))
