const test = require('node:test')
const assert = require('node:assert/strict')
const { readMarker, summarize, parseArgs, verifyTarget } = require('./touch-latency.cjs')

test('nearest rank percentiles exclude missing acknowledgements but count all issued touches', () => {
  const samples = Array.from({ length: 20 }, (_, i) => 50 - i)
  assert.deepEqual(summarize({ samples, sent: 25, timeouts: 4 }),
    { sent: 25, completed: 20, lost: 5, timeouts: 4, lossRate: .2, p50Ms: 40, p95Ms: 49 })
  assert.equal(summarize({ samples: [], sent: 0, timeouts: 0 }).lossRate, null)
  assert.equal(summarize({ samples: [], sent: 1, timeouts: 1 }).p95Ms, null)
  assert.throws(() => summarize({ samples: [NaN], sent: 1, timeouts: 0 }))
})

test('marker excludes unrelated frames, a flipped counter bit and a wrong page', () => {
  function strip(bits) {
    const pixels = new Uint8ClampedArray(384 * 3 * 4).fill(255)
    for (let i = 0; i < pixels.length; i += 4) {
      const value = bits[Math.floor((i / 4 % 384) / 12)] === '1' ? 225 : 21
      pixels.fill(value, i, i + 3)
    }
    return readMarker(pixels, 384)
  }
  assert.equal(strip('110100101101' + '000111' + '111000' + '00101101'), 7)
  assert.equal(strip('110100101101' + '010111' + '111000' + '00101101'), null)
  assert.equal(strip('100100101101' + '000111' + '111000' + '00101101'), null)
  assert.equal(strip('1'.repeat(32)), null)
})

test('active runs require an explicit device plus a valid, running control port pair', () => {
  const id = 'KILO' + 'F'.repeat(20)
  for (const args of [[], ['--paired-live'], ['--local-live', '--device', 'anything'],
    ['--self-test', '--device', id], ['--self-test', '--samples', '64'], ['--self-test', '--local-live']]) {
    assert.throws(() => parseArgs(args))
  }
  assert.equal(parseArgs(['--paired-live', '--device', id]).id, id)
  assert.equal(parseArgs(['--self-test', '--drop-at', '2']).dropAt, 2)
  assert.throws(() => parseArgs(['--self-test', '--drop-at', '31']))
  assert.throws(() => parseArgs(['--local-live', '--device', id, '--drop-at', '2']))
  const host = { db_id: id, created: 'test', state: 'running', relay_ready: true,
    tcp_port: 18200, tcp_audio_port: 18201, tcp_control_port: 18202 }
  assert.equal(verifyTarget(host, id).control, 18202)
  for (const invalid of [{ db_id: 'different' }, { state: 'stopped' }, { created: null },
    { relay_ready: false }, { tcp_audio_port: 18203 }, { tcp_control_port: 18201 }]) {
    assert.throws(() => verifyTarget({ ...host, ...invalid }, id))
  }
})
