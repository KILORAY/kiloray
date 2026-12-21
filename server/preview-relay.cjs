// One independent, on-demand encoder per visible guest. Never change the user's
// full-size stream or send audio/touch data to preview subscribers.
const path = require('node:path')
const { spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const net = require('node:net')
const { setTimeout: delay } = require('node:timers/promises')

const profile = Object.freeze({ maxSize: 384, fps: 8, bitrate: 256000 })
const previewHeader = 'kiloray-preview-v1'
function serverArgs(scid, jar) {
  return ['shell', 'CLASSPATH=' + jar, 'app_process', '/', 'com.genymobile.scrcpy.Server', '3.3.3', 'scid=' + scid,
    'tunnel_forward=true', 'audio=false', 'control=false', 'cleanup=false', 'power_on=false',
    'video_codec=h264', 'max_size=' + profile.maxSize, 'max_fps=' + profile.fps,
    'video_bit_rate=' + profile.bitrate, 'video_codec_options=i-frame-interval=2',
    'send_dummy_byte=true', 'send_device_meta=true', 'send_codec_meta=true', 'send_frame_meta=true']
}

function readVideo(port, signal, demux) {
  return new Promise((resolve, reject) => {
    let ready = false
    const socket = net.connect({ host: '127.0.0.1', port, signal })
    socket.setTimeout(3000, () => socket.destroy())
    socket.on('data', data => {
      if (!ready) {
        if (data[0] !== 0) return socket.destroy(new Error('Invalid preview handshake'))
        socket.setTimeout(0)
        ready = true
        data = data.subarray(1)
      }
      try { demux.push(data) } catch (err) { socket.destroy(err) }
    })
    socket.on('error', () => socket.destroy())
    socket.once('close', () => ready ? reject(new Error('Preview stopped')) : resolve())
  })
}

// Each session owns a different scrcpy ID and ADB forward. The main scrcpy
// server may have removed its jar after launch, so use a separate copy.
async function runPreview({ adb, adbArgs, adbRun, serial, resourceDir, env, checkOwner }, signal, demux) {
  const prefix = ['-s', serial]
  const jar = '/data/local/tmp/kiloray-preview-3.3.3.jar'
  const scid = (randomBytes(4).readUInt32BE() & 0x7fffffff).toString(16).padStart(8, '0')
  await checkOwner()
  signal.throwIfAborted()
  await adbRun([...prefix, 'push', path.join(resourceDir, 'scrcpy-server'), jar])
  signal.throwIfAborted()
  const port = Number(await adbRun([...prefix, 'forward', 'tcp:0', 'localabstract:scrcpy_' + scid]))
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid preview port')
  let child
  try {
    await checkOwner()
    signal.throwIfAborted()
    child = spawn(adb, [...adbArgs, ...prefix, ...serverArgs(scid, jar)], { env, stdio: 'ignore' })
    const abort = new AbortController()
    const stop = () => abort.abort()
    signal.addEventListener('abort', stop, { once: true })
    child.once('exit', stop)
    child.once('error', stop)
    for (let i = 0; i < 35; i++) {
      abort.signal.throwIfAborted()
      await readVideo(port, abort.signal, demux)
      await delay(100, null, { signal: abort.signal })
    }
    throw new Error('Preview unavailable')
  } finally {
    if (child && child.exitCode === null) child.kill()
    await adbRun([...prefix, 'forward', '--remove', 'tcp:' + port]).catch(() => {})
  }
}

function previewRelay({ Demux, send, launch, onState = () => {}, idleMs = 2000 }) {
  if (typeof send !== 'function') throw new TypeError('Preview needs a binary WebSocket sender')
  const viewers = new Set()
  let session, idle, stopped = false
  function start() {
    const controller = new AbortController()
    const state = session = { controller, gop: [], bytes: 0 }
    function broadcast(data, key, config) {
      if (controller.signal.aborted) return
      for (const ws of viewers) {
        if (key) ws.waitForKey = false
        if (config || !ws.waitForKey) send(ws, data)
      }
    }
    const stream = new Demux(76, meta => {
      if (meta.toString('ascii', 64, 68) !== 'h264' ||
          Math.max(meta.readUInt32BE(68), meta.readUInt32BE(72)) > profile.maxSize) throw new Error('Invalid preview')
      state.meta = meta
      broadcast(meta, false, true)
    }, (packet, config, key) => {
      if (config || key) { state.gop = []; state.bytes = 0 }
      if (config) state.config = packet
      else if (key || state.gop.length) {
        state.gop.push(packet)
        state.bytes += packet.length
        if (state.bytes > 512 * 1024) state.gop = []
      }
      broadcast(packet, key, config)
    })
    onState(true)
    Promise.resolve().then(() => launch(controller.signal, stream)).catch(() => {}).finally(() => {
      if (session !== state) return
      session = undefined
      onState(false)
      if (controller.signal.aborted && viewers.size && !stopped) return start()
      for (const ws of viewers) ws.close(1013, 'Preview unavailable')
      viewers.clear()
    })
  }
  return {
    subscribe(ws) {
      if (stopped) return ws.close(1013, 'Stopped')
      clearTimeout(idle)
      ws.on('error', () => ws.terminate())
      ws.once('close', () => {
        if (!viewers.delete(ws) || viewers.size || stopped) return
        idle = setTimeout(() => session?.controller.abort(), idleMs)
        idle.unref()
      })
      viewers.add(ws)
      ws.send(previewHeader)
      ws.waitForKey = true
      if (!session) return start()
      if (session.controller.signal.aborted) return
      if (session.meta) send(ws, session.meta)
      if (session.config) send(ws, session.config)
      ws.waitForKey = !session.gop.length
      for (const packet of session.gop) send(ws, packet)
    },
    stop() {
      stopped = true
      clearTimeout(idle)
      session?.controller.abort()
      for (const ws of viewers) ws.terminate()
      viewers.clear()
    }
  }
}
module.exports = { previewRelay, runPreview, profile, serverArgs, previewHeader }
