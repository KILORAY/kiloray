'use strict'

const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const crypto = require('node:crypto')
const { spawnSync } = require('node:child_process')
const { signBundle, verifyBundle } = require('./signature.cjs')

const pair = () => crypto.generateKeyPairSync('ed25519', {
  privateKeyEncoding: { format: 'pem', type: 'pkcs8' },
  publicKeyEncoding: { format: 'pem', type: 'spki' },
})
const { privateKey, publicKey } = pair()
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
const example = (name, file) => fs.readFileSync(path.join(__dirname, 'examples', name, file), 'utf8')
const manifest = JSON.parse(example('battery-check', 'manifest.json'))
const source = example('battery-check', 'main.js')
const bundle = signBundle(manifest, source, privateKey)

function node(file, args, { cwd, input, fail = false } = {}) {
  const result = spawnSync(process.execPath, [path.resolve(__dirname, file), ...args], {
    cwd, input, encoding: 'utf8', timeout: 10000,
  })
  assert.ifError(result.error)
  assert.equal(result.status, fail ? 1 : 0, result.stderr)
  if (fail) assert.equal(result.stdout, '')
  return result
}

function workspace(t) {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-sdk-'))
  t.after(() => fs.rmSync(cwd, { recursive: true }))
  return {
    at: file => path.join(cwd, file),
    cli: (...args) => node('cli.cjs', args, { cwd }).stdout,
    fails: (...args) => node('cli.cjs', args, { cwd, fail: true }).stderr,
  }
}

test('CLI creates a private key pair and refuses all existing destinations', t => {
  const { at, cli, fails } = workspace(t)
  const message = cli('keygen', 'private.pem', 'public.pem')
  const secret = fs.readFileSync(at('private.pem'))
  const pub = fs.readFileSync(at('public.pem'))
  assert.ok(message.includes(sha(pub)))
  if (process.platform !== 'win32') {
    for (const file of ['private.pem', 'public.pem']) {
      assert.equal(fs.statSync(at(file)).mode & 0o777, 0o600)
    }
  }
  fails('keygen', 'private.pem', 'new-public.pem')
  fails('keygen', 'new-private.pem', 'public.pem')
  assert.equal(fs.existsSync(at('new-private.pem')), false)
  assert.equal(fs.existsSync(at('new-public.pem')), false)
  assert.deepEqual(fs.readFileSync(at('private.pem')), secret)
  assert.deepEqual(fs.readFileSync(at('public.pem')), pub)
  cli('init', 'project')
  fails('init', 'project')
  fs.writeFileSync(at('project/.env'), 'UNRELATED_FILE')
  fs.writeFileSync(at('project/ignored.pem'), secret)
  const packed = cli('pack', 'project', 'private.pem', 'release.kplug')
  const bytes = fs.readFileSync(at('release.kplug'))
  const checked = cli('check', 'release.kplug', 'public.pem')
  assert.ok(packed.includes(sha(bytes)) && checked.includes(sha(bytes)) && checked.includes(sha(pub)))
  assert.deepEqual(JSON.parse(verifyBundle(bytes, pub.toString())), { manifest, source })
  fails('pack', 'project', 'private.pem', 'release.kplug')
  assert.deepEqual(fs.readFileSync(at('release.kplug')), bytes)
  fails('check', 'release.kplug', 'private.pem')
})

test('CLI rejects invalid manifests before JS conversion and revalidates signed ones', t => {
  const { at, cli, fails } = workspace(t)
  cli('init', 'project')
  fs.writeFileSync(at('secret'), privateKey)
  fs.writeFileSync(at('public'), publicKey)
  const raw = JSON.stringify(manifest)
  for (const text of [
    raw.replace('"sdkVersion":1', '"sdkVersion":1.0'),
    raw.replace('"sdkVersion":1', '"sdkVersion":2,"sdkVersion":1'),
    raw.replace('battery.read', 'unknown.permission'),
  ]) {
    fs.writeFileSync(at('project/manifest.json'), text)
    fails('pack', 'project', 'secret', 'bad.kplug')
    assert.equal(fs.existsSync(at('bad.kplug')), false)
  }
  fs.writeFileSync(at('invalid.kplug'), signBundle({ ...manifest, sdkVersion: 2 }, source, privateKey))
  fails('check', 'invalid.kplug', 'public')
})

test('CLI rejects oversized, invalid UTF-8, private or linked source files', t => {
  const { at, cli, fails } = workspace(t)
  cli('init', 'project')
  fs.writeFileSync(at('secret'), privateKey)
  for (const bytes of [Buffer.alloc(32769, 65), Buffer.from([255]), privateKey]) {
    fs.writeFileSync(at('project/main.js'), bytes)
    fails('pack', 'project', 'secret', 'bad.kplug')
    assert.equal(fs.existsSync(at('bad.kplug')), false)
  }
  if (process.platform !== 'win32') {
    fs.renameSync(at('project/main.js'), at('moved.js'))
    fs.writeFileSync(at('other.js'), 'return true')
    fs.symlinkSync(at('other.js'), at('project/main.js'))
    fails('pack', 'project', 'secret', 'bad.kplug')
  }
})

test('signature covers the domain, actual NUL byte, manifest and UTF-8 source', () => {
  const data = JSON.parse(bundle)
  const bytes = Buffer.from(data.payload, 'base64')
  const sig = Buffer.from(data.signature, 'base64')
  assert.equal(data.format, 'kiloray.plugin/1')
  assert.equal(sig.length, 64)
  assert.ok(crypto.verify(null, Buffer.concat([Buffer.from('kiloray.plugin/1\0'), bytes]), publicKey, sig))
  assert.equal(crypto.verify(null, bytes, publicKey, sig), false)
  assert.throws(() => verifyBundle(bundle, pair().publicKey))
  assert.throws(() => verifyBundle(bundle, privateKey))
  for (const next of [
    { format: 'kiloray.plugin/2' }, { other: true },
    { payload: Buffer.from(bytes.toString().replace('电量巡检', '其他')).toString('base64') },
    { payload: Buffer.from(bytes.toString().replace('>=', '<=')).toString('base64') },
    { payload: data.payload + ' ' }, { signature: data.signature.slice(0, -2) },
    { signature: Buffer.alloc(64).toString('base64') },
  ]) {
    assert.throws(() => verifyBundle(Buffer.from(JSON.stringify({ ...data, ...next })), publicKey))
  }
  assert.throws(() => verifyBundle(Buffer.from('{"format":"x",' + bundle.toString().slice(1)), publicKey))
})

test('size limits are in bytes, including JSON escaping and Base64 overhead', () => {
  const text = '字'.repeat(10922) + 'ab'
  const signed = signBundle(manifest, text, privateKey)
  assert.equal(JSON.parse(verifyBundle(signed, publicKey)).source, text)
  assert.throws(() => signBundle(manifest, text + 'x', privateKey))
  assert.throws(() => signBundle(manifest, '"'.repeat(32768), privateKey))
  assert.throws(() => verifyBundle(Buffer.concat([signed, Buffer.alloc(65537 - signed.length, 32)]), publicKey))
})

test('stdin verifier returns original JSON bytes only and rejects malformed requests', () => {
  const expected = JSON.stringify({ source, manifest }, null, 2)
  const signed = crypto.sign(null, Buffer.from('kiloray.plugin/1\0' + expected), privateKey)
  const item = Buffer.from(JSON.stringify({
    format: 'kiloray.plugin/1',
    payload: Buffer.from(expected).toString('base64'),
    signature: signed.toString('base64'),
  }))
  const input = JSON.stringify({ bundle: item.toString('base64'), publicKey })
  const result = node('signature.cjs', [], { input })
  assert.equal(result.stdout, expected)
  assert.equal(result.stderr, '')
  for (const invalid of [
    input.replace('"bundle":"', '"bundle":" '), input.slice(0, -1), ' '.repeat(100000),
    JSON.stringify({ bundle: item.toString('base64'), publicKey: privateKey }),
    JSON.stringify({ bundle: bundle.toString('base64'), publicKey, extra: 1 }),
  ]) {
    const { stderr } = node('signature.cjs', [], { input: invalid, fail: true })
    assert.equal(stderr, '插件包校验失败\n')
  }
})

// Run real QuickJS/WASM with a deterministic, offline guest bridge transcript.
function quickJS(job, replies = []) {
  const input = [job, ...replies.map(value => ({ value }))].map(v => JSON.stringify(v)).join('\n') + '\n'
  return node('../server/automation-runner.cjs', [], { input }).stdout.trim().split('\n').map(s => JSON.parse(s))
}

test('QuickJS battery example reads once and recovers a completed step without a new read', () => {
  const payload = JSON.parse(verifyBundle(bundle, publicKey))
  const job = { source: payload.source, params: { min: 30 }, device: { os: 'android' } }
  assert.deepEqual(quickJS(job, [{ done: false }, { level: 30 }, null]), [
    { op: 'begin', args: ['读取电量'] },
    { op: 'battery', args: [] },
    { op: 'commit', args: ['读取电量', 30] },
    { op: 'result', args: [{ level: 30, ok: true }] },
  ])
  assert.deepEqual(quickJS(job, [{ done: true, value: 12 }]), [
    { op: 'begin', args: ['读取电量'] },
    { op: 'result', args: [{ level: 12, ok: false }] },
  ])
})

test('QuickJS permission-free node handles both platforms without device RPC', t => {
  const { at, cli } = workspace(t)
  fs.writeFileSync(at('secret'), privateKey)
  cli('pack', path.join(__dirname, 'examples/platform-check'), 'secret', 'platform.kplug')
  const payload = JSON.parse(verifyBundle(fs.readFileSync(at('platform.kplug')), publicKey))
  assert.deepEqual(payload.manifest.permissions, [])
  for (const os of ['android', 'ios']) {
    assert.deepEqual(quickJS({ source: payload.source, params: {}, device: { os } }), [
      { op: 'result', args: [{ os, isAndroid: os === 'android' }] },
    ])
  }
})

test('CLI test uses a disposable Automation queue, signed package and local sample battery', t => {
  const { at, cli, fails } = workspace(t)
  fs.writeFileSync(at('public'), publicKey)
  fs.writeFileSync(at('sample.kplug'), bundle)
  const run = (...options) => JSON.parse(cli('test', 'sample.kplug', 'public', ...options))
  assert.deepEqual(run(), { mode: '离线模拟', platform: 'android', result: { level: 82, ok: true } })
  assert.deepEqual(run('--params', '{"min":90}').result, { level: 82, ok: false })
  fails('test', 'sample.kplug', 'public', '--params', '{"min":"90"}')
  fails('test', 'sample.kplug', 'public', '--params', '{"min":101}')
  fails('test', 'sample.kplug', 'public', '--params', '{"other":1}')
  assert.deepEqual(fs.readdirSync(at('')).sort(), ['public', 'sample.kplug'])
})

test('CLI test supports no-permission iOS, blocks ungranted actions and refuses hardware plugins', t => {
  const { at, cli, fails } = workspace(t)
  fs.writeFileSync(at('public'), publicKey)
  const write = (changes, code) =>
    fs.writeFileSync(at('sample.kplug'), signBundle({ ...manifest, ...changes }, code, privateKey))
  write({ permissions: [], platforms: ['ios'] }, 'return device')
  assert.deepEqual(JSON.parse(cli('test', 'sample.kplug', 'public')).result, { os: 'ios' })
  write({ permissions: [] }, 'return battery().level')
  assert.match(fails('test', 'sample.kplug', 'public'), /battery\.read/)
  write({ permissions: ['input.touch'] }, 'return true')
  assert.match(fails('test', 'sample.kplug', 'public'), /实际主机/)
  write({ limits: { timeoutMs: 5000, maxCalls: 1 } }, 'log(1); log(2); return true')
  assert.match(fails('test', 'sample.kplug', 'public'), /动作限制/)
  fs.writeFileSync(at('untrusted'), pair().publicKey)
  fails('test', 'sample.kplug', 'untrusted')
})
