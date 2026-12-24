const { test } = require('node:test');
const assert = require('node:assert/strict');
const scrcpyDir = require('node:path').resolve(__dirname, '../resources/scrcpy');
const { ScrcpyDemux, runtimePaths } = require('../server/stream-relay.cjs');
test('Linux resolves the local release scrcpy server and the distro adb', () => {
  assert.deepEqual(runtimePaths('linux'), { adb: 'adb', resourceDir: scrcpyDir });
  assert.equal(runtimePaths('darwin').resourceDir, scrcpyDir);
  assert.equal(require('node:path').basename(runtimePaths('darwin').adb), 'adb');
});
function packet(payload, flags = 0) {
  const p = Buffer.alloc(12 + payload.length);
  p[0] = flags; p.writeUInt32BE(payload.length, 8); payload.copy(p, 12);
  return p;
}
test('fragmented TCP preserves scrcpy metadata and packet flags', () => {
  const metadata = Buffer.alloc(76);
  metadata.write('Android', 0); metadata.write('h264', 64);
  metadata.writeUInt32BE(480, 68); metadata.writeUInt32BE(854, 72);
  const config = packet(Buffer.from([0, 0, 0, 1, 0x67]), 0x80);
  const frame = packet(Buffer.from([0, 0, 0, 1, 0x65]), 0x40);
  const stream = Buffer.concat([metadata, config, frame]);
  const received = [];
  const d = new ScrcpyDemux(76, m => received.push(m), (p, c, k) => received.push({ p, c, k }));
  for (let i = 0; i < stream.length; i += 7) d.push(stream.subarray(i, i + 7));
  assert.deepEqual(received, [metadata, { p: config, c: true, k: false }, { p: frame, c: false, k: true }]);
});
test('audio disabled metadata is preserved without inventing audio packets', () => {
  const received = [];
  const d = new ScrcpyDemux(4, m => received.push(m), () => assert.fail('No audio packet expected'));
  d.push(Buffer.alloc(4)); d.push(Buffer.alloc(12));
  assert.deepEqual(received, [Buffer.alloc(4)]);
});
test('oversized encoded packet is rejected before buffering its payload', () => {
  const header = Buffer.alloc(12); header.writeUInt32BE(8 * 1024 * 1024, 8);
  const d = new ScrcpyDemux(76, () => {}, () => assert.fail());
  assert.throws(() => d.push(Buffer.concat([Buffer.alloc(76), header])), /Invalid scrcpy/);
});
const { EventEmitter } = require('node:events')
const { previewRelay, serverArgs, previewHeader } = require('../server/preview-relay.cjs')
const { setTimeout: sleep } = require('node:timers/promises')
test('a missing binary sender is reported at startup, before any previews connect', () => {
  assert.throws(() => previewRelay({ Demux: ScrcpyDemux }), /binary WebSocket sender/)
})

function viewer() {
  const client = new EventEmitter()
  client.packets = []
  client.send = item => client.packets.push(item)
  client.close = code => { client.code = code; client.emit('close') }
  client.terminate = () => client.close(1000)
  return client
}
test('Preview has its own capped, non-interactive video settings', () => {
  const args = serverArgs('4abc9876', 'preview.jar')
  for (const arg of ['audio=false', 'control=false', 'power_on=false', 'max_size=384', 'max_fps=8', 'video_bit_rate=256000']) {
    assert.ok(args.includes(arg))
  }
})
test('Preview uses one encoder for all viewers and stops when no longer visible', async () => {
  let demux, count = 0, stops = 0
  const relay = previewRelay({
    Demux: ScrcpyDemux, idleMs: 8, send: (ws, data) => ws.send(data),
    launch: (signal, d) => new Promise(resolve => {
      count++
      demux = d
      signal.addEventListener('abort', () => { stops++; resolve() })
    })
  })
  const a = viewer()
  relay.subscribe(a)
  await sleep(1)
  assert.equal(count, 1)
  const meta = Buffer.alloc(76)
  meta.write('h264', 64); meta.writeUInt32BE(216, 68); meta.writeUInt32BE(384, 72)
  const config = packet(Buffer.from([0x67]), 0x80)
  const key = packet(Buffer.from([0x65]), 0x40)
  const delta = packet(Buffer.from([0x41]))
  demux.push(Buffer.concat([meta, config, delta, key, delta]))
  assert.deepEqual(a.packets, [previewHeader, meta, config, key, delta])
  const b = viewer()
  relay.subscribe(b)
  assert.deepEqual(b.packets, a.packets)
  a.close()
  await sleep(12)
  assert.equal(count, 1)
  assert.equal(stops, 0)
  b.close()
  await sleep(20)
  assert.equal(stops, 1)
  relay.stop()
})
test('Preview encoder failure disconnects preview viewers for snapshot fallback', async () => {
  const relay = previewRelay({ Demux: ScrcpyDemux, send: () => {}, launch: async () => { throw new Error('encoder unavailable') } })
  const a = viewer()
  relay.subscribe(a)
  await sleep(5)
  assert.equal(a.code, 1013)
  relay.stop()
})

const { demandRelay, runFull } = require('../server/stream-relay.cjs')
function client() {
  const ws = viewer()
  ws.readyState = 1
  ws.bufferedAmount = 0
  return ws
}

test('32 idle relays start zero encoders; three roles coalesce, warm reopen reuses, failures recover', async () => {
  const sessions = []
  const relays = Array.from({ length: 32 }, () => demandRelay({
    idleMs: 30, status: { audio_enabled: true }, save() {},
    launch: s => { sessions.push(s) }
  }))
  await sleep(1)
  assert.equal(sessions.length, 0)
  const v = client(), a = client(), t = client()
  const r = relays[6]
  r.subscribe('video', v)
  r.subscribe('audio', a)
  r.subscribe('touch', t)
  await sleep(1)
  assert.equal(sessions.length, 1)
  const first = sessions[0]
  assert.equal(first.status.control_active, true)
  t.close()
  assert.equal(first.status.control_active, false)
  a.close()
  v.close()
  const reopened = client()
  r.subscribe('video', reopened)
  await sleep(50)
  assert.equal(sessions.length, 1)
  assert.equal(first.controller.signal.aborted, false)
  reopened.close()
  await sleep(50)
  assert.equal(first.controller.signal.aborted, true)
  assert.equal(first.status.main_active, false)
  // Simulate a late close from the former child process.
  const b = client()
  r.subscribe('video', b)
  first.fail(new Error('late close'))
  await sleep(1)
  assert.equal(sessions.length, 2)
  assert.equal(sessions[1].status.main_active, true)
  sessions[1].fail(new Error('handshake failed'))
  assert.equal(b.code, 1013)
  const c = client()
  r.subscribe('video', c)
  await sleep(1)
  assert.deepEqual(c.packets, [])
  assert.equal(sessions.length, 3)
  for (const relay of relays) relay.stop()
  assert.ok(sessions.every(s => s.controller.signal.aborted))
})

test('audio disabled does not start anything for an audio-only subscriber', () => {
  const r = demandRelay({ status: { audio_enabled: false }, save() {}, launch: () => assert.fail() })
  const ws = client()
  r.subscribe('audio', ws)
  assert.equal(ws.code, 1000)
  r.stop()
})

for (const audioEnabled of [false, true]) {
  test('real loopback scrcpy handshake, first frame, queued input, teardown; audio=' + audioEnabled,
    { timeout: 5000 }, async t => {
    const net = require('node:net')
    const meta = Buffer.alloc(76)
    meta.write('h264',64)
    meta.writeUInt32BE(480,68)
    meta.writeUInt32BE(854,72)
    const frame = packet(Buffer.from([0x65]), 0x40)
    const control = []
    let connects = 0, removed = 0, ownerChecks = 0
    const srv = net.createServer(socket => {
      socket.on('error', () => {})
      if (++connects === 1) socket.write(Buffer.concat([Buffer.alloc(1), meta, frame]))
      else if (audioEnabled && connects === 2) socket.write(Buffer.from('opus'))
      else socket.on('data', b => { control.push(...b); socket.write(Buffer.from([0, 1, 2])) })
    })
    await new Promise(resolve => srv.listen(0, '127.0.0.1', resolve))
    t.after(() => srv.close())
    const fs = require('node:fs')
    const dir = fs.mkdtempSync(require('node:path').join(require('node:os').tmpdir(), 'kiloray-scrcpy-'))
    t.after(() => fs.rmSync(dir, { recursive: true, force: true }))
    const argsFile = dir + '/args'
    const adbStub = `
      const fs = require('node:fs')
      fs.writeFileSync(process.argv[1] + '.tmp', JSON.stringify(process.argv.slice(2)))
      fs.renameSync(process.argv[1] + '.tmp', process.argv[1])
      setInterval(() => {}, 2000)`
    const tools = {
      adb: process.execPath, adbArgs: ['-e', adbStub, '--', argsFile], resourceDir: '.', serial: 'fixture',
      checkOwner: async () => { ownerChecks++ },
      adbRun: async args => {
        if (args.includes('--remove')) removed++
        return String(srv.address().port)
      }
    }
    const status = { video_packets: 0, audio_enabled: audioEnabled }
    const r = demandRelay({ status, maxSize: audioEnabled ? 720 : 0, save() {}, launch: session =>
      runFull(session, tools, { maxFps: 20, bitRate: 500000, audioEnabled }) })
    t.after(() => r.stop())
    const v = client(), t1 = client(), t2 = client()
    r.subscribe('video', v, audioEnabled ? 960 : 0)
    r.subscribe('touch', t1)
    t1.emit('message', Buffer.from([1]), true)
    t1.close()
    r.subscribe('touch', t2)
    t2.emit('message', Buffer.from([2]), true)
    for (let i = 0; i < 150 && (!t2.packets.length || !fs.existsSync(argsFile)); i++) await sleep(10)
    const args = JSON.parse(fs.readFileSync(argsFile, 'utf8'))
    assert.ok(args.includes('max_fps=20'))
    assert.deepEqual(args.filter(a => a.startsWith('max_size=')), audioEnabled ? ['max_size=720'] : [])
    assert.equal(connects, audioEnabled ? 3 : 2)
    assert.equal(ownerChecks, 2)
    assert.deepEqual(control, [2])
    assert.deepEqual(Buffer.concat(t2.packets), Buffer.from([0, 1, 2]))
    assert.deepEqual(v.packets, [meta, frame])
    assert.equal(status.video_packets, 1)
    r.stop()
    assert.equal(removed, 1)
    assert.equal(status.video_packets, 0)
  })
}

test('large fragmented frame keeps its own storage and preserves the following empty packet', () => {
  const received = []
  const demux = new ScrcpyDemux(76, () => {}, p => received.push(p))
  const frame = packet(Buffer.alloc(1024 * 1024, 5), 0x40)
  demux.push(Buffer.concat([Buffer.alloc(76), frame.subarray(0, 12)]))
  const buffer = demux.block
  for (let i = 12; i < frame.length; i += 4096) {
    assert.equal(demux.block, buffer)
    demux.push(frame.subarray(i, i + 4096))
  }
  const blank = packet(Buffer.alloc(0))
  demux.push(Buffer.concat([blank, blank]))
  assert.equal(received[0], buffer)
  assert.deepEqual(received, [frame, blank, blank])
})

test('Android video hints use the same strict 128–4096 range directly and through the bridge', () => {
  const { androidStream, streamPath } = require('../desktop/electron/secure-transport.cjs')
  const path = '/_kiloray/ws/18200'
  for (let i = 0; i < 5000; i++) {
    const query = '?max_size=' + i
    const valid = i >= 128 && i <= 4096
    assert.equal(androidStream('video', '/' + query), valid ? i : null)
    assert.equal(streamPath.test(path + query), valid)
  }
  for (const role of ['audio', 'touch', 'video']) {
    assert.equal(androidStream(role, '/'), 0)
    assert.equal(androidStream(role, '/preview'), role === 'video' ? 'preview' : null)
    assert.equal(androidStream(role, '/?max_size=640'), role === 'video' ? 640 : null)
  }
  for (const tail of ['?max_size=', '?max_size=+640', '?max_size=0640', '?max_size=640.5', '?max_size=%36%34%30',
                      '?max_size=640&x=1', '?max_size=640&max_size=128', '?id=IOS' + 'A'.repeat(20), 'preview?max_size=640']) {
    assert.equal(androidStream('video', '/' + tail), null)
  }
})

test('audio and input arriving first coalesce with the video hint and survive a resize', async t => {
  const sessions = [], status = { audio_enabled: true }
  const relay = demandRelay({ status, maxSize: 960, save() {}, launch: session => sessions.push(session) })
  t.after(() => relay.stop())
  const v = client(), a = client(), input = client()
  relay.subscribe('audio', a)
  relay.subscribe('touch', input)
  input.emit('message', Buffer.from([1]), true)
  await sleep(1)
  assert.equal(sessions.length, 0)
  relay.subscribe('video', v, 640)
  await sleep(1)
  assert.equal(sessions.length, 1)
  const first = sessions[0]
  assert.equal(first.maxSize, 640)
  assert.equal(first.pendingBytes, 1)
  first.channels.video.metadata = Buffer.from('old metadata')
  first.channels.video.gop = [Buffer.from('old frame')]
  first.status.video_packets = 1
  v.close()
  const resized = client()
  relay.subscribe('video', resized, 1200)
  await sleep(1)
  assert.equal(sessions.length, 2)
  assert.equal(first.controller.signal.aborted, true)
  assert.deepEqual(resized.packets, [])
  assert.equal(status.video_packets, 0)
  assert.equal(status.session_max_size, 960)
  first.fail(new Error('late close'))
  assert.equal(a.code, undefined)
  assert.equal(input.code, undefined)
  input.emit('message', Buffer.from([2]), true)
  assert.equal(sessions[1].pendingBytes, 2)
  assert.deepEqual(sessions[1].pending.map(item => item.data[0]), [1, 2])
  input.close()
  assert.equal(status.control_active, false)
})

test('warm sessions honor a changed cap even when replacement upgrade overtakes close', async t => {
  const sessions = []
  const relay = demandRelay({ status: {}, maxSize: 1024, joinMs: 10, save() {}, launch: s => sessions.push(s) })
  t.after(() => relay.stop())
  const original = client(), next = client(), third = client()
  relay.subscribe('video', original, 640)
  await sleep(1)
  sessions[0].channels.video.metadata = Buffer.from('old')
  relay.subscribe('video', next, 800)
  original.close()
  await sleep(25)
  assert.deepEqual(next.packets, [])
  assert.deepEqual(sessions.map(s => s.maxSize), [640, 800])
  next.close()
  relay.subscribe('video', third)
  await sleep(1)
  assert.deepEqual(sessions.map(s => s.maxSize), [640, 800, 1024])
  third.close()
  relay.subscribe('video', client(), 4096)
  await sleep(1)
  assert.equal(sessions.length, 3)
})

test('concurrent viewers with different limits share the first encoder until last video leaves', async t => {
  const sessions = []
  const relay = demandRelay({ status: {}, joinMs: 10, save() {}, launch: s => sessions.push(s) })
  t.after(() => relay.stop())
  const first = client(), second = client(), cancelled = client()
  relay.subscribe('video', first, 640)
  await sleep(1)
  const meta = Buffer.from('metadata')
  sessions[0].channels.video.metadata = meta
  relay.subscribe('video', second, 960)
  relay.subscribe('video', cancelled, 720)
  cancelled.close()
  await sleep(25)
  assert.equal(sessions.length, 1)
  assert.equal(sessions[0].controller.signal.aborted, false)
  assert.deepEqual(second.packets, [meta])
  assert.deepEqual(cancelled.packets, [])
  first.close()
  assert.equal(sessions[0].channels.video.clients.size, 1)
  second.close()
  relay.subscribe('video', client())
  await sleep(1)
  assert.deepEqual(sessions.map(s => s.maxSize), [640, 0])
})

test('control works without any video and later accepts a smaller video session', async t => {
  const sessions = []
  const relay = demandRelay({ status: {}, joinMs: 10, save() {}, launch: s => sessions.push(s) })
  t.after(() => relay.stop())
  const input = client()
  relay.subscribe('touch', input)
  await sleep(25)
  assert.equal(sessions[0].maxSize, 0)
  relay.subscribe('video', client(), 512)
  await sleep(1)
  assert.deepEqual(sessions.map(s => s.maxSize), [0, 512])
  assert.equal(input.code, undefined)
  const messages = []
  sessions[1].touch = { writableLength: 0, write: data => messages.push(data) }
  input.emit('message', Buffer.from([42]), true)
  assert.deepEqual(messages, [Buffer.from([42])])
})

test('automatic host capture budgets memory after scaling and bounds RGBA traffic', () => {
  const {capturePolicy, geometry} = require('../server/host-video.cjs')
  const info = n => 'MemTotal: 7890000 kB\nMemAvailable:     ' + (n * 1024) + ' kB\n'
  const big = geometry('1080 1920 0', 0)
  const small = geometry('1080 1920 0', 640)
  assert.equal(capturePolicy(big, 30, info(660)), 'low_memory')
  assert.equal(capturePolicy(big, 30, info(700)), 'local')
  assert.equal(capturePolicy(big, 60, info(4096)), 'pixel_budget')
  assert.equal(capturePolicy(small, 60, info(660)), 'local')
  assert.equal(capturePolicy(small, 60, ''), 'local')
  assert.deepEqual(geometry('480 854 0', 480), {w:480, h:854, width:268, height:480})
})

test('cancelling a delayed stream start skips ADB, preserving other relays', async () => {
  const controller = new AbortController()
  const calls = []
  const tools = { async checkOwner(active, stagger) {
    calls.push([active, stagger])
    return {start_delay_ms:3000}
  }, adbRun() { assert.fail('cancelled start must not launch ADB') } }
  const ready = runFull({controller,status:{},channels:{},fail:assert.fail}, tools, {hardware:{transport:'auto'}})
  await sleep(5)
  controller.abort()
  await assert.rejects(ready, {name:'AbortError'})
  assert.deepEqual(calls, [[true,true]])
})

test('touch-only subscriber starts controlOnly session without video/audio and upgrades when video joins', async () => {
  const sessions = []
  const status = {}
  const relay = demandRelay({ status, save() {}, launch(s) { sessions.push(s) }, idleMs: 20, joinMs: 5 })
  const input = client()
  relay.subscribe('touch', input)
  await sleep(20)
  assert.equal(sessions.length, 1)
  assert.equal(sessions[0].controlOnly, true)
  assert.equal(status.main_active, false)
  assert.equal(status.control_active, true)
  const viewer = client()
  relay.subscribe('video', viewer, 720)
  await sleep(5)
  assert.equal(sessions.length, 2)
  assert.equal(sessions[1].controlOnly, false)
  assert.equal(sessions[1].maxSize, 720)
  assert.equal(status.main_active, true)
  assert.equal(input.code, undefined)
})
