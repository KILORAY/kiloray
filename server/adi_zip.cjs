'use strict'
// WinZip AES members use a little-endian block counter, not OpenSSL CTR order.
// Credentials arrive on stdin and are never part of arguments or error output.
const crypto = require('node:crypto')
const zlib = require('node:zlib')
const fs = require('node:fs')

function decryptAesMember({ password, strength, payload, compression, expectedSize }) {
  if (typeof password !== 'string' || password.length > 1024 ||
      ![1, 2, 3].includes(strength) || ![0, 8].includes(compression) ||
      !Number.isInteger(expectedSize) || expectedSize < 0 || expectedSize > 1024 * 1024)
    throw Error('Invalid AES member')
  const bytes = Buffer.from(payload, 'base64')
  if (bytes.length > 1024 * 1024) throw Error('AES member exceeds limit')
  const saltSize = { 1: 8, 2: 12, 3: 16 }[strength]
  const keySize = { 1: 16, 2: 24, 3: 32 }[strength]
  if (bytes.length < saltSize + 12) throw Error('Truncated AES member')
  const salt = bytes.subarray(0, saltSize)
  const derived = crypto.pbkdf2Sync(Buffer.from(password, 'utf8'), salt, 1000, 2 * keySize + 2, 'sha1')
  const verifier = bytes.subarray(saltSize, saltSize + 2)
  if (!crypto.timingSafeEqual(verifier, derived.subarray(2 * keySize)))
    throw Error('AES authentication failed')
  const encrypted = bytes.subarray(saltSize + 2, -10)
  const authentication = crypto.createHmac('sha1', derived.subarray(keySize, 2 * keySize))
    .update(encrypted).digest().subarray(0, 10)
  if (!crypto.timingSafeEqual(authentication, bytes.subarray(-10)))
    throw Error('AES authentication failed')
  const blocks = Math.ceil(encrypted.length / 16)
  const counters = Buffer.alloc(blocks * 16)
  for (let block = 0; block < blocks; block++) counters.writeUInt32LE(block + 1, block * 16)
  const cipher = crypto.createCipheriv(`aes-${keySize * 8}-ecb`, derived.subarray(0, keySize), null)
  cipher.setAutoPadding(false)
  const stream = Buffer.concat([cipher.update(counters), cipher.final()])
  const compressed = Buffer.alloc(encrypted.length)
  for (let i = 0; i < encrypted.length; i++) compressed[i] = encrypted[i] ^ stream[i]
  const result = compression === 8 ? zlib.inflateRawSync(compressed, { maxOutputLength: 1024 * 1024 }) : compressed
  if (result.length !== expectedSize) throw Error('AES member size mismatch')
  return result
}

module.exports = { decryptAesMember }
if (require.main === module) {
  try {
    const bytes = fs.readFileSync(0)
    if (bytes.length > 2 * 1024 * 1024) throw Error('Input exceeds limit')
    process.stdout.write(decryptAesMember(JSON.parse(bytes)).toString('base64'))
  } catch {
    process.stderr.write('ADI AES member validation failed\n')
    process.exitCode = 1
  }
}
