#!/usr/bin/env node
'use strict'

const fs = require('node:fs')
const path = require('node:path')
const { createHash, generateKeyPairSync } = require('node:crypto')
const { spawnSync } = require('node:child_process')
const { TextDecoder } = require('node:util')
const { signBundle, verifyBundle, MAX_BUNDLE, MAX_SOURCE, MAX_KEY } = require('./signature.cjs')

const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true })
const fingerprint = bytes => createHash('sha256').update(bytes).digest('hex')
const usage = [
  'node plugin-sdk/cli.cjs keygen <private.pem> <public.pem>',
  'node plugin-sdk/cli.cjs init <dir>',
  'node plugin-sdk/cli.cjs pack <dir> <private.pem> <output.kplug>',
  'node plugin-sdk/cli.cjs pack-flow <file.flow.json> <id> <version> <private.pem> <output.kplug>',
  'node plugin-sdk/cli.cjs check <file.kplug> <public.pem>',
  'node plugin-sdk/cli.cjs test <file.kplug> <public.pem> [--params <JSON>]',
].join('\n')

function read(file, limit) {
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants
  const fd = fs.openSync(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
  try {
    if (!fs.fstatSync(fd).isFile()) throw Error('只接受普通文件')
    const bytes = Buffer.alloc(limit + 1)
    let size = 0
    while (size <= limit) {
      const n = fs.readSync(fd, bytes, size, bytes.length - size)
      if (!n) return bytes.subarray(0, size)
      size += n
    }
    throw Error(path.basename(file) + ' 超过 ' + limit + ' 字节')
  } finally {
    fs.closeSync(fd)
  }
}

function keygen(privateFile, publicFile) {
  const keys = generateKeyPairSync('ed25519', {
    privateKeyEncoding: { format: 'pem', type: 'pkcs8' },
    publicKeyEncoding: { format: 'pem', type: 'spki' },
  })
  // Reserve both paths before writing either key. Never truncate an existing file.
  const outputs = []
  try {
    for (const file of [privateFile, publicFile]) {
      outputs.push({ file, fd: fs.openSync(file, 'wx', 0o600) })
    }
    fs.writeFileSync(outputs[0].fd, keys.privateKey)
    fs.writeFileSync(outputs[1].fd, keys.publicKey)
  } catch (err) {
    for (const { file } of outputs) fs.unlinkSync(file)
    throw err
  } finally {
    for (const { fd } of outputs) fs.closeSync(fd)
  }
  console.log('已生成 Ed25519 密钥对。请单独保管私钥，仅分发公钥。')
  console.log('publisher', fingerprint(keys.publicKey))
}

function init(dir) {
  fs.mkdirSync(dir, { mode: 0o700 })
  for (const name of ['manifest.json', 'main.js']) {
    const from = path.join(__dirname, 'examples', 'battery-check', name)
    fs.copyFileSync(from, path.join(dir, name), fs.constants.COPYFILE_EXCL)
  }
  console.log('已创建电量巡检示例。发布前请更改清单中的 id 和 name。')
}

function python(args, input, timeout = 5000) {
  const result = spawnSync('python3', ['-I', '-B', ...args], {
    cwd: path.join(__dirname, '..'), input, encoding: 'utf8', timeout,
  })
  if (result.error) throw result.error
  if (result.status !== 0) throw Error(result.stderr.trim().split('\n').pop() || 'SDK 校验失败')
  return result.stdout
}

// Validate the original JSON before JS can coerce a float, round an integer or hide duplicate keys.
function validate(text, kind) {
  const validator = `
import os, sys, json
sys.path.insert(0, os.path.join(os.getcwd(), 'server'))
from plugin_format import validate_manifest

def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段")
    return obj

try:
    obj = json.loads(sys.stdin.buffer.read().decode("utf-8"), object_pairs_hook=unique)
    validate_manifest(obj["manifest"] if sys.argv[1] == "payload" else obj)
except ValueError as exc:
    sys.exit(str(exc))
`
  python(['-c', validator, kind], text)
  const parsed = JSON.parse(text)
  return kind === 'payload' ? parsed.manifest : parsed
}

function pack(dir, privateFile, output) {
  const manifest = validate(utf8.decode(read(path.join(dir, 'manifest.json'), MAX_BUNDLE)), 'manifest')
  const source = utf8.decode(read(path.join(dir, 'main.js'), MAX_SOURCE))
  writePackage(manifest, source, privateFile, output)
}

function packFlow(file, id, version, privateFile, output) {
  const runtime = path.join(__dirname, '..', 'desktop', 'dist', 'workflow-runtime.cjs')
  if (!fs.existsSync(runtime)) throw Error('请先运行 npm --prefix desktop run build')
  const flow = utf8.decode(read(file, 128 * 1024))
  const { manifest, source } = require(runtime).flowPlugin({ flow, id, version, name: JSON.parse(flow)?.title })
  validate(JSON.stringify(manifest), 'manifest')
  writePackage(manifest, source, privateFile, output)
}

function writePackage(manifest, source, privateFile, output) {
  if (/-----BEGIN [A-Z ]*PRIVATE KEY-----/.test(JSON.stringify({ manifest, source }))) {
    throw Error('清单或入口疑似包含私钥，已取消打包')
  }
  const bundle = signBundle(manifest, source, utf8.decode(read(privateFile, MAX_KEY)))
  fs.writeFileSync(output, bundle, { flag: 'wx', mode: 0o600 })
  console.log('已签名', manifest.id, manifest.version, bundle.length + ' 字节')
  console.log('digest', fingerprint(bundle))
}

function check(file, publicFile) {
  const bundle = read(file, MAX_BUNDLE)
  const pem = read(publicFile, MAX_KEY)
  const text = verifyBundle(bundle, utf8.decode(pem))
  const manifest = validate(text, 'payload')
  console.log('签名与清单校验通过', manifest.id, manifest.version)
  console.log('publisher', fingerprint(pem))
  console.log('digest', fingerprint(bundle))
}

function test(file, publicFile, params = '{}') {
  const bundle = read(file, MAX_BUNDLE)
  const publicKey = utf8.decode(read(publicFile, MAX_KEY))
  verifyBundle(bundle, publicKey)
  const request = JSON.stringify({ bundle: bundle.toString('base64'), publicKey, params })
  process.stdout.write(python([path.join(__dirname, 'offline.py')], request, 135000))
}

const [command, ...args] = process.argv.slice(2)
const commands = new Map([['keygen', keygen], ['init', init], ['pack', pack], ['pack-flow', packFlow], ['check', check], ['test', test]])
try {
  const run = commands.get(command)
  if (run === test && args.length === 4 && args[2] === '--params') args.splice(2, 1)
  else if (!run || args.length !== run.length) throw Error(usage)
  run(...args)
} catch (err) {
  console.error(err instanceof SyntaxError ? 'JSON 解析失败' : err.message)
  process.exitCode = 1
}
