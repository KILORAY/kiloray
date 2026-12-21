'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { once } = require('node:events')
const path = require('node:path')
const net = require('node:net')
const { spawn } = require('node:child_process')
const { setTimeout: delay } = require('node:timers/promises')
const { PanelReader, VideoFanout, matchesTarget, parseArgs } = require('../server/ios-stream-relay.cjs')

const ID = 'IOS' + 'C'.repeat(20)
const OTHER = 'IOS' + 'A'.repeat(20)

function packet(width, height, value = 123) {
  const frame = Buffer.alloc(16 + width * height * 4, value)
  frame.writeUInt32LE(0x42464449, 0)
  frame.writeUInt32LE(width, 4)
  frame.writeUInt32LE(height, 8)
  return frame
}

test('panel reads complete frames only, including fragmented headers and adjacent status messages', () => {
  const a = packet(24, 36, 100), b = packet(36, 24, 200)
  const payload = Buffer.concat([Buffer.alloc(16), a, Buffer.alloc(16), b])
  for (const size of [1, 13, 17, 256, 65536]) {
    const frames = []
    const reader = new PanelReader((rgba, w, h) => frames.push([rgba, w, h]))
    for (let i = 0; i < payload.length - 1; i += size) {
      reader.push(payload.subarray(i, Math.min(i + size, payload.length - 1)))
    }
    assert.equal(frames.length, 1)
    reader.push(payload.subarray(-1))
    assert.deepEqual(frames, [[a.subarray(16), 24, 36], [b.subarray(16), 36, 24]])
  }
})

test('invalid frame dimensions are rejected before allocation', () => {
  for (const w of [0, 1, 8193, 0xffffffff]) {
    const header = packet(2, 2)
    header.writeUInt32LE(w, 4)
    assert.throws(() => new PanelReader(() => assert.fail()).push(header), /dimensions/)
  }
})

test('780x1688 panel split at 64 KiB copies each byte only once', t => {
  const raw = packet(780, 1688)
  const received = []
  const reader = new PanelReader(frame => received.push(frame))
  let bytes = 0, oldBytes = raw.length - 16
  for (let i = 0; i < raw.length; i += 65536) {
    const chunk = raw.subarray(i, i + 65536)
    oldBytes += i + chunk.length // historical rx = Buffer.concat([rx, chunk])
    chunk.copy = function (...args) {
      const n = Buffer.prototype.copy.apply(this, args)
      bytes += n
      return n
    }
    reader.push(chunk)
  }
  assert.deepEqual(received, [raw.subarray(16)])
  assert.equal(bytes, raw.length)
  t.diagnostic('Frame copies in bytes: ' + oldBytes + ' -> ' + bytes)
})

test('HTTP and WebSocket targets are tied to the instance when both sides support it', () => {
  assert.equal(parseArgs(['node', 'relay', '--instance-id', ID]).instanceId, ID)
  assert.throws(() => parseArgs(['node', 'relay', '--instance-id', 'bad']), /instance-id/)
  assert.equal(matchesTarget('/?id=' + ID, ID), true)
  assert.equal(matchesTarget('/snapshot.jpg?t=123&id=' + OTHER, ID), false)
  assert.equal(matchesTarget('/?id=' + ID + '&id=' + OTHER, ID), false)
  assert.equal(matchesTarget('/?id=' + OTHER), true)
  assert.equal(matchesTarget('/snapshot.jpg', ID), true)
})

function viewer() {
  return { readyState: 1, bufferedAmount: 0, received: [], send(b) { this.received.push([...b]) } }
}
test('a slow viewer drops deltas until the next keyframe without stalling a fast viewer', () => {
  const fanout = new VideoFanout(), slow = viewer(), fast = viewer(), late = viewer()
  fanout.join(slow)
  fanout.join(fast)
  fanout.send(true, Buffer.of(1))
  slow.bufferedAmount = 300000
  fanout.send(false, Buffer.of(2))
  slow.bufferedAmount = 0
  fanout.send(false, Buffer.of(3))
  fanout.join(late)
  assert.deepEqual(late.received, [[1, 1], [0, 2], [0, 3]])
  fanout.send(true, Buffer.of(4))
  assert.deepEqual(fast.received, late.received)
  assert.deepEqual(slow.received, [[1, 1], [1, 4]])
  fanout.reset()
  fanout.send(false, Buffer.of(5))
  assert.equal(slow.received.length, 2)
})

test('a drained viewer on a static panel recovers from the last complete keyframe group', async () => {
  const fanout = new VideoFanout(), slow = viewer()
  fanout.join(slow)
  fanout.send(true, Buffer.of(1))
  slow.bufferedAmount = 300000
  fanout.send(false, Buffer.of(2))
  slow.bufferedAmount = 0
  await delay(360)
  assert.deepEqual(slow.received, [[1, 1], [1, 1], [0, 2]])
})

test('late join after oversized group requests a fresh keyframe rather than replaying partial history', () => {
  let resets = 0
  const fanout = new VideoFanout(() => { resets++ })
  fanout.send(true, Buffer.of(1))
  fanout.send(false, Buffer.alloc(384 * 1024))
  const joining = viewer()
  fanout.join(joining)
  assert.equal(resets, 1)
  assert.equal(fanout.bytes, 0)
  assert.equal(joining.received.length, 0)
})

let wsModule
try {
  wsModule = require.resolve('ws')
} catch { /* Pure unit tests can run without the deployed ws module. */ }

// Use real local sockets and the deployed ws API. Replace ffmpeg only, making
// each encoder input observable without depending on the host's installed codecs.
const launch = String.raw`
  const { EventEmitter } = require('node:events')
  const { PassThrough, Writable } = require('node:stream')
  let encoders = 0
  require('node:child_process').spawn = (_, args) => {
    const jpeg = args.includes('mjpeg')
    const proc = new EventEmitter()
    proc.stdout = new PassThrough()
    let first = true
    proc.stdin = new Writable({
      write(frame, _, done) {
        console.log(jpeg ? 'jpeg' : 'video')
        if (jpeg) proc.stdout.write(Buffer.from([255, 216, frame[0], 255, 217]))
        else if (encoders === 5) return done() // accepts frames, never emits an IDR
        else proc.stdout.write(Buffer.from(first ? [0,0,1,103,1,0,0,1,104,1,0,0,1,101,1] : [0,0,1,65,1]))
        first = false
        setTimeout(done, 15)
      }
    })
    proc.stdin.on('finish', () => proc.emit('close', 0))
    proc.kill = () => {}
    if (!jpeg) {
      ++encoders
      if (encoders === 3) process.nextTick(() => proc.emit('error', Error('ENOENT')))
      if (encoders === 4) process.nextTick(() => proc.emit('exit', 1))
    }
    return proc
  }
  require('node:module').runMain()
`

test('probe, sleep, coalesced snapshots, static video and cleanup over local TCP', {
  skip: !wsModule && 'requires the ws runtime', timeout: 13000
}, async t => {
  const WebSocket = require(wsModule)
  const sockets = new Set()
  let connections = 0, input = Buffer.alloc(0)
  const panel = net.createServer(sock => {
    sockets.add(sock)
    sock.on('error', () => {})
    sock.on('close', () => sockets.delete(sock))
    sock.on('data', b => { input = Buffer.concat([input, b]) })
    sock.write(packet(128, 256, ++connections))
  })
  panel.listen(0, '127.0.0.1')
  await once(panel, 'listening')
  t.after(() => { for (const sock of sockets) sock.destroy(); panel.close() })
  const proc = spawn(process.execPath, [
    '-e', launch, require.resolve('../server/ios-stream-relay.cjs'),
    '--instance-id', ID, '--panel-port', String(panel.address().port), '--ws-port', '0'
  ], {
    env: { ...process.env, NODE_PATH: path.dirname(path.dirname(wsModule)) },
    stdio: ['ignore', 'pipe', 'inherit']
  })
  t.after(() => proc.kill())
  let output = ''
  proc.stdout.on('data', chunk => { output += chunk })
  async function waitFor(fn) {
    for (let i = 0; i < 100; ++i) {
      if (await fn()) return
      if (proc.exitCode != null) assert.fail('Relay exited: ' + proc.exitCode)
      await delay(15)
    }
    assert.fail('Timed out, relay output: ' + output)
  }
  await waitFor(() => /ws:\/\/127\.0\.0\.1:\d+/.test(output))
  const url = output.match(/ws:\/\/127\.0\.0\.1:\d+/)[0]
  const base = url.replace(/^ws/, 'http')
  const status = async () => (await fetch(base + '/status')).json()
  await waitFor(async () => (await status()).ready && sockets.size === 0)
  assert.equal(connections, 1)
  assert.equal((await status()).instance_id, ID)
  assert.equal((await status()).connected, false)
  assert.equal((await fetch(base + '/snapshot.jpg?id=' + OTHER)).status, 409)
  const wrong = new WebSocket(url + '/?id=' + OTHER)
  await once(wrong, 'error')
  assert.equal(connections, 1)
  const snapshots = await Promise.all(Array.from({ length: 6 }, async () => {
    const res = await fetch(base + '/snapshot.jpg?id=' + ID)
    return [...new Uint8Array(await res.arrayBuffer())]
  }))
  for (const jpg of snapshots) assert.deepEqual(jpg, [255, 216, 2, 255, 217])
  assert.equal(connections, 2)
  assert.equal(output.match(/jpeg/g).length, 1)
  const viewer = new WebSocket(url + '/?id=' + ID)
  const packets = []
  viewer.on('message', (msg, binary) => { if (binary) packets.push(msg) })
  t.after(() => viewer.terminate())
  await waitFor(() => packets.length > 0)
  assert.equal(packets[0][0], 1)
  assert.equal(connections, 3)
  viewer.send(JSON.stringify({ t: 'touch', p: 0, x: 0.5, y: 0.5 }))
  await waitFor(() => input.length >= 20)
  assert.equal(input.readUInt32LE(), 0x43544449)
  await delay(420)
  assert.equal(output.match(/video/g).length, 2)
  const disconnected = once(viewer, 'close')
  for (const sock of sockets) sock.destroy()
  assert.equal((await disconnected)[0], 1012)
  await waitFor(async () => !(await status()).ready)
  assert.equal((await status()).width, 0)
  const fresh = await fetch(base + '/snapshot.jpg?id=' + ID)
  assert.deepEqual([...new Uint8Array(await fresh.arrayBuffer())], [255, 216, 4, 255, 217])
  assert.equal(packets.length, 1)
  const routed = new WebSocket(url + '/?id=' + ID)
  const replay = []
  routed.on('message', (msg, binary) => { if (binary) replay.push(msg) })
  t.after(() => routed.terminate())
  await waitFor(() => replay.length > 0)
  assert.equal(replay[0][0], 1)
  routed.close()
  await waitFor(async () => !(await status()).encoding && !sockets.size)
  assert.equal((await status()).ready, true)
  // Simulate missing ffmpeg followed by an encoder without libx264.
  for (const [failure, deadline] of [['spawn error', 1300], ['exited at startup', 1300], ['missing IDR', 5500]]) {
    const unavailable = new WebSocket(url + '/?id=' + ID)
    const [code] = await once(unavailable, 'close', { signal: AbortSignal.timeout(deadline) })
    assert.equal(code, 1011, failure)
    await waitFor(async () => !(await status()).encoding && !sockets.size)
    const idle = await status()
    assert.equal(idle.ready, true)
    assert.equal(idle.viewers, 0)
  }
  assert.equal((await fetch(base + '/snapshot.jpg?id=' + ID)).status, 200)
})
