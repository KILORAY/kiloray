'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { Readable } = require('node:stream')
const { enroll } = require('../electron/pair-input.cjs')

test('multiple hosts use the same catalog, without duplicating or recording the pairing code', async () => {
  const original = { id: 'local', name: 'Mac', ip: '127.0.0.1', port: 18182 }
  let store = { hosts: [original], deviceGroups: { id: 'test' }, groups: [{ id: 'test' }] }
  const registry = { pair: async (code, commit) => {
    const nodeId = code.endsWith('one') ? 'a'.repeat(32) : 'b'.repeat(32)
    commit({ nodeId, ip: nodeId + '.kiloray.invalid', name: 'fixture.invalid', port: 17443 })
  } }
  const input = () => Readable.from(['kiloray1.one\tGMS\n', 'kiloray1.two\tAndroid\n'])
  const apply = () => enroll(input(), registry, () => structuredClone(store), s => { store = s })
  assert.equal(await apply(), 2)
  assert.equal(await apply(), 0)
  assert.deepEqual(store.hosts.map(h => h.name), ['Mac', 'GMS', 'Android'])
  assert.deepEqual(store.hosts[0], original)
  assert.deepEqual(store.deviceGroups, { id: 'test' })
  assert.equal(JSON.stringify(store).includes('kiloray1.'), false)
  const host = store.hosts[1]
  store.deviceGroups[host.ip + ':17443:KILO1'] = 'test'
  const renew = { pair: async (_, commit) => commit({ ip: host.ip, nodeId: host.nodeId, name: 'next.invalid', port: 17543 }) }
  assert.equal(await enroll(Readable.from(['kiloray1.one']), renew, () => structuredClone(store), s => { store = s }), 0)
  assert.equal(store.hosts[1].name, 'GMS')
  assert.equal(store.hosts[1].pairedAddress, 'next.invalid')
  assert.deepEqual(store.deviceGroups, { id: 'test', [host.ip + ':17543:KILO1']: 'test' })
})

test('pairing refuses interactive, oversized or malformed secrets and labels', async () => {
  for (const input of [{ isTTY: true }, Readable.from(['kiloray1.' + 'a'.repeat(65537)]),
    Readable.from(['kiloray1.pair\tkiloray1.credential']), Readable.from(['invalid'])]) {
    await assert.rejects(enroll(input, {}, () => assert.fail(), () => assert.fail()), /标准输入|输入过长|配对输入无效/)
  }
})
