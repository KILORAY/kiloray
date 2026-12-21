const assert = require('node:assert/strict')
const test = require('node:test')
const ts = require('typescript')
const fs = require('node:fs')
const path = require('node:path')
function load(file) {
  const input = fs.readFileSync(path.join(__dirname, '../src', file), 'utf8')
  const out = ts.transpileModule(input, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
  const exports = {}
  new Function('exports', 'require', out.outputText)(exports, name => {
    if (name === './streamPolicy') return load('stream/streamPolicy.ts')
    assert.equal(name, '../api/client')
    return load('api/client.ts')
  })
  return exports
}
const { projectControl, encodeTouchEvent, encodeKeyEvent, encodeScrollEvent, encodeTextEvent } = load('stream/scrcpyStream.ts')
const { devKey } = load('deviceKey.ts')
test('host ports isolate selection without changing existing default keys', () => {
  const item = { host_ip: 'localhost', db_id: 'a' }
  assert.equal(devKey(item), 'localhost:a')
  assert.equal(devKey({...item, host_port:18182}), devKey(item))
  assert.notEqual(devKey({...item, host_port:18183}), devKey(item))
})
test('touch projects from the original to each follower independently', () => {
  const input = encodeTouchEvent(0, 240, 427, 480, 854)
  assert.deepEqual(projectControl(input, 1080, 1920), encodeTouchEvent(0, 540, 960, 1080, 1920))
  assert.deepEqual(projectControl(input, 1280, 720), encodeTouchEvent(0, 640, 360, 1280, 720))
  assert.deepEqual(input, encodeTouchEvent(0, 240, 427, 480, 854))
})
test('scroll retains deltas and clamps to the last pixel', () => {
  const packet = encodeScrollEvent(1600, 900, 1600, 900, -0.5, 1)
  assert.deepEqual(projectControl(packet, 320, 180), encodeScrollEvent(319, 179, 320, 180, -0.5, 1))
})
test('non-positional events and invalid packets', () => {
  for (const p of [encodeKeyEvent(1,4), encodeTextEvent('云机')]) {
    assert.deepEqual(projectControl(p, 500, 800), p)
    assert.equal(projectControl(p.slice(1), 500, 800), null)
  }
  const packet = encodeTouchEvent(1, 1, 2, 480, 854)
  assert.equal(projectControl(packet, 0, 800), null)
  new DataView(packet.buffer).setUint16(18,0)
  assert.equal(projectControl(packet, 300, 600), null)
})

const { windowMaxSize, containedSize, shouldResize, NextFrameLatency } = load('stream/streamPolicy.ts')
test('session caps use physical pixels, allow rotation and return to native after enlarging', () => {
  assert.equal(windowMaxSize(270, 480, 1, 1920), 512)
  assert.equal(containedSize(270, 900, 9 / 16, 2, 1920), 960)
  assert.equal(containedSize(1300, 270, 16 / 9, 1, 1920), 512)
  assert.equal(containedSize(270, 900, NaN, 2, 1920), undefined)
  assert.equal(windowMaxSize(480, 270, 2, 1920), 960)
  assert.equal(windowMaxSize(270, 480, 2, 854), 854)
  assert.equal(windowMaxSize(640, 1138, 2, 1920), 1920)
  assert.equal(windowMaxSize(2200, 1280, 2), 4096)
  assert.equal(windowMaxSize(31, 24, 1), 128)
  for (const invalid of [0, -4, NaN, Infinity]) assert.equal(windowMaxSize(200, invalid, 2), undefined)
  assert.equal(shouldResize(512, 576), false)
  assert.equal(shouldResize(512, 640), true)
  assert.equal(shouldResize(640, 512), true)
  assert.equal(shouldResize(640, undefined), false)
})
test('passive frame times exclude earlier submissions, duplicate downs, stale frames and reconnects', () => {
  const m = new NextFrameLatency()
  m.queued(1)
  m.down(10)
  m.down(15)
  m.drawn(1, 22)
  assert.equal(m.summary, undefined)
  m.queued(2)
  m.queued(3)
  m.drawn(3, 45)
  m.drawn(2, 66)
  m.down(88)
  m.queued(4)
  m.drawn(4, 2200)
  assert.deepEqual(m.summary, { count: 1, p50: 35, p95: 35 })
  m.down(2300)
  m.queued(5)
  m.reset()
  m.drawn(5, 2400)
  assert.equal(m.summary, undefined)
})
test('frame percentiles use nearest rank over the latest 100 successful samples', () => {
  const m = new NextFrameLatency()
  for (let i = 1; i <= 130; i++) {
    m.down(i * 200)
    m.queued(i)
    m.drawn(i, i * 200 + i)
  }
  assert.deepEqual(m.summary, { count: 100, p50: 80, p95: 125 })
})
