// The host installs this file alone. No package imports or execution of plugin source.
'use strict'

const crypto = require('node:crypto')
const { TextDecoder } = require('node:util')

const FORMAT = 'kiloray.plugin/1'
const PREFIX = Buffer.from(FORMAT + '\0')
const MAX_BUNDLE = 65536
const MAX_SOURCE = 32768
const MAX_KEY = 2048
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true })

function requireValid(ok, message = '插件格式无效') {
  if (!ok) throw Error(message)
}

function exactKeys(value, keys) {
  requireValid(value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === keys.length &&
    keys.every(k => Object.prototype.hasOwnProperty.call(value, k)))
}

function flatRecord(bytes, keys) {
  const text = utf8.decode(bytes)
  const record = JSON.parse(text)
  exactKeys(record, keys)
  // The two outer records only contain a version, Base64 and PEM strings.
  // None contain colons, so an extra separator also catches duplicate keys.
  requireValid(text.split(':').length === keys.length + 1)
  return record
}

function decode64(text) {
  requireValid(typeof text === 'string' && text.length > 0)
  const bytes = Buffer.from(text, 'base64')
  requireValid(bytes.toString('base64') === text, 'Base64 编码无效')
  return bytes
}

function keyFromPem(pem, type) {
  requireValid(typeof pem === 'string' && Buffer.byteLength(pem) <= MAX_KEY)
  const text = pem.trim().replace(/\r\n/g, '\n')
  // createPublicKey() also accepts private keys. Accept exactly one SPKI public key instead.
  requireValid(text.startsWith('-----BEGIN ' + type.toUpperCase() + ' KEY-----\n'), '密钥格式无效')
  const key = type === 'public' ? crypto.createPublicKey(text) : crypto.createPrivateKey(text)
  const canonical = key.export({ format: 'pem', type: type === 'public' ? 'spki' : 'pkcs8' })
  requireValid(key.asymmetricKeyType === 'ed25519' && canonical.trim() === text, '需要 Ed25519 密钥')
  return key
}

function validatePayload(text) {
  const payload = JSON.parse(text)
  exactKeys(payload, ['manifest', 'source'])
  const { source, manifest } = payload
  requireValid(manifest && typeof manifest === 'object' && !Array.isArray(manifest))
  requireValid(typeof source === 'string' && source.trim() && Buffer.byteLength(source) <= MAX_SOURCE &&
    Buffer.from(source).toString() === source, '入口必须是非空的 UTF-8 脚本，最多 32768 字节')
}

function signBundle(manifest, source, privatePem) {
  const text = JSON.stringify({ manifest, source })
  validatePayload(text)
  const payload = Buffer.from(text)
  const key = keyFromPem(privatePem, 'private')
  const signature = crypto.sign(null, Buffer.concat([PREFIX, payload]), key)
  const bundle = Buffer.from(JSON.stringify({
    format: FORMAT, payload: payload.toString('base64'), signature: signature.toString('base64'),
  }))
  requireValid(bundle.length <= MAX_BUNDLE, '签名包超过 65536 字节')
  return bundle
}

// The caller must validate the manifest against the host schema before using any content.
function verifyBundle(bundle, publicPem) {
  requireValid(Buffer.isBuffer(bundle) && bundle.length <= MAX_BUNDLE)
  const envelope = flatRecord(bundle, ['format', 'payload', 'signature'])
  requireValid(envelope.format === FORMAT, '未知插件格式')
  const payload = decode64(envelope.payload)
  const signature = decode64(envelope.signature)
  const key = keyFromPem(publicPem, 'public')
  requireValid(signature.length === 64 &&
    crypto.verify(null, Buffer.concat([PREFIX, payload]), key, signature), '签名验证失败')
  const text = utf8.decode(payload)
  validatePayload(text)
  return text
}

async function main() {
  const chunks = []
  let size = 0
  for await (const chunk of process.stdin) {
    size += chunk.length
    requireValid(size <= 96 * 1024)
    chunks.push(chunk)
  }
  const request = flatRecord(Buffer.concat(chunks), ['bundle', 'publicKey'])
  process.stdout.write(verifyBundle(decode64(request.bundle), request.publicKey))
}

if (require.main === module) {
  main().catch(() => {
    // Never expose source, key material or arbitrary parser errors to host logs.
    process.stderr.write('插件包校验失败\n')
    process.exitCode = 1
  })
}

module.exports = { signBundle, verifyBundle, MAX_BUNDLE, MAX_SOURCE, MAX_KEY }
