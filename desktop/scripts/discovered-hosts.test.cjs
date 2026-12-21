const test = require('node:test')
const assert = require('node:assert/strict')
const { recordHost } = require('../electron/discovered-hosts.cjs')

test('one physical host replying to multiple discovery targets is returned once', () => {
  for (const order of [['192.0.2.1','127.0.0.1'], ['127.0.0.1','192.0.2.1']]) {
    const found = new Map()
    for (const address of order) recordHost(found, Buffer.from('CBS:one:KILORAY'), address)
    assert.deepEqual([...found.values()], [{ ip: '127.0.0.1', port: 18182, nodeId: 'one', name: 'KILORAY' }])
    recordHost(found, Buffer.from('CBS:two:KILORAY'), '192.0.2.3')
    for (const ip of ['192.0.2.4','192.0.2.4','192.0.2.5']) recordHost(found, Buffer.from('CBS::KILORAY'), ip)
    assert.equal(found.size, 4)
  }
})

const { recordSecureHost, broadcasts } = require('../electron/discovered-hosts.cjs')
test('broadcasts use each interface netmask and ignore point-to-point links', () => {
  assert.deepEqual([...broadcasts({ en0: [
    { address: '198.51.100.3', netmask: '255.255.254.0' },
    { address: '10.20.1.45', netmask: '255.255.255.192' },
    { address: '10.20.1.19', netmask: '255.255.255.255' },
    { address: '127.0.0.1', netmask: '255.0.0.0', internal: true }
  ] })], ['255.255.255.255', '198.51.101.255', '10.20.1.63'])
})
test('secure discovery binds to sender and scan nonce, validates fields, and deduplicates', () => {
  const found = new Map(), nonce = 'a'.repeat(32), digest = 'f'.repeat(64)
  const reply = Buffer.from('KILORAY/1! ' + nonce + ' 17443 ' + digest)
  const peer = { address: '10.20.1.42', port: 7678 }
  recordSecureHost(found, reply, peer, 'b'.repeat(32))
  recordSecureHost(found, reply, { ...peer, port: 33 }, nonce)
  recordSecureHost(found, reply, { ...peer, address: '203.0.113.1' }, nonce)
  recordSecureHost(found, Buffer.from(reply.toString().replace('17443', '65536')), peer, nonce)
  recordSecureHost(found, Buffer.concat([reply, Buffer.from(' extra')]), peer, nonce)
  assert.equal(found.size, 0)
  for (let i=0;i<3;i++) recordSecureHost(found, reply, peer, nonce)
  assert.deepEqual([...found.values()], [{ ip: peer.address, port: 17443, secure: true, fingerprint: digest }])
})
