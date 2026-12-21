'use strict'
const fs = require('node:fs')
const path = require('node:path')
const projectRoot = require('./project-root.cjs')
const net = require('node:net')
const {randomBytes} = require('node:crypto')
const {spawn} = require('node:child_process')
const {VaapiMux, ffmpegArgs} = require('./vaapi-stream.cjs')

// Only an administrator can opt the host into capture. Never take paths,
// process arguments or hardware settings from WebSocket clients.
function hostVideoSettings() {
  if (process.platform !== 'linux') return
  try {
    const file = '/etc/kiloray/vaapi.json'
    const s = fs.lstatSync(file)
    if (!s.isFile() || s.uid !== 0 || (s.mode & 0o022) || s.size > 1024) return
    const {device,vpp,transport} = JSON.parse(fs.readFileSync(file,'utf8'))
    if (typeof device !== 'string' || !/^\/dev\/dri\/renderD(?:12[89]|1[3-8]\d|19[01])$/.test(device) ||
        !fs.lstatSync(device).isCharacterDevice()) return
    fs.accessSync('/usr/bin/ffmpeg',fs.constants.X_OK)
    fs.accessSync(device,fs.constants.R_OK | fs.constants.W_OK)
    if (transport !== undefined && !['adb','local','auto'].includes(transport)) return
    return {device, vpp:vpp === true, ...(transport && {transport})}
  } catch { return }
}

function geometry(display, maxSize) {
  const match = /^(\d{1,5}) (\d{1,5}) [0-3]$/.exec(display.trim())
  if (!match) throw Error('Invalid Android display geometry')
  const w=Number(match[1]), h=Number(match[2])
  if (Math.min(w,h)<2 || Math.max(w,h)>8192) throw Error('Unsupported screen size')
  const longest = Math.max(w,h)
  const limit = Math.min(maxSize || 4096, longest)
  const cap = size => Math.max(2, Math.floor(size*limit/(2*longest))*2)
  return {w,h,width:cap(w),height:cap(h)}
}

// With scrcpy video disabled the control server accepts logical display pixels.
function mapControl(data, screen) {
  const pos = data[0] === 2 ? 10 : data[0] === 3 ? 1 : 0
  if (!pos) return data
  if (data.length !== (pos===10 ? 32 : 21)) return null
  const out=Buffer.from(data)
  for (let axis=0; axis<2; axis++) {
    const from = data.readUInt16BE(pos+8+axis*2)
    const to = axis ? screen.h : screen.w
    if (!from) return null
    const x = Math.round(data.readInt32BE(pos+axis*4)*to/from)
    out.writeInt32BE(Math.max(0, Math.min(to-1,x)),pos+axis*4)
    out.writeUInt16BE(to,pos+8+axis*2)
  }
  return out
}

// FLV timestamps assume fixed-rate raw input. The mirror intentionally
// skips static frames, so use elapsed monotonic time for display/MP4 PTS.
function presentationClock(now = process.hrtime.bigint) {
  let origin, previous = -1n
  return packet => {
    if (packet[0] & 0x80) return
    const stamp = now()
    if (origin === undefined) origin = stamp
    const elapsed = (stamp - origin) / 1000n
    previous = elapsed > previous ? elapsed : previous + 1n
    const key = packet.readBigUInt64BE(0) & (1n << 62n)
    packet.writeBigUInt64BE(key | previous, 0)
  }
}

// The controller mounts just this guest's directory read-only. No user-
// supplied socket names, abstract sockets, host TCP ports or shared listeners.
function localEndpoint(identity) {
  if (typeof identity !== 'string' || !/^KILO[A-F0-9]{20}$/.test(identity)) return
  const root = '/var/lib/kiloray/stream-ipc'
  const dir = path.join(root,identity)
  try {
    for (const [name,gid,mode] of [[root,0,0o700],[dir,2000,0o710]]) {
      const stat=fs.lstatSync(name)
      if (!stat.isDirectory() || stat.uid !== 0 || stat.gid !== gid || (stat.mode & 0o7777) !== mode) return
    }
    const token = randomBytes(16).toString('hex')
    return {token, file:path.join(dir,token+'.sock')}
  } catch { return }
}

// Decide only at session boundaries. Native MediaCodec keeps uncompressed
// frames inside Android. Reserve host headroom for six RGBA buffers on top
// of the 640 MiB boot scheduler reserve, and cap each raw link at 1080p30.
function capturePolicy(screen, fps, meminfo) {
  const pixels = screen.width * screen.height
  if (pixels * fps > 1920 * 1080 * 30) return 'pixel_budget'
  const free = /^MemAvailable:\s+(\d+) kB$/m.exec(meminfo)
  if (free && Number(free[1]) * 1024 < 640 * 1024 * 1024 + 6 * pixels * 4) return 'low_memory'
  return 'local'
}

function hostMemory() {
  try { return fs.readFileSync('/proc/meminfo','utf8') } catch { return '' }
}

// FFmpeg handles SIGTERM itself and can remain blocked in a driver or
// output write. Resume the paused pipe, then bound the lifetime of our own
// child. Node clears the child handle when it exits, even if the PID is reused.
function stopEncoder(child) {
  if (!child || child.exitCode !== null || child.signalCode != null) return
  child.stdout?.resume()
  child.kill()
  if (!child.pid) return
  const forced = setTimeout(() => {
    if (child.exitCode === null && child.signalCode == null) child.kill('SIGKILL')
  }, 1500)
  forced.unref()
  child.once('exit', () => clearTimeout(forced))
}

async function startCapture(tools, settings, session) {
  const {signal} = session.controller
  const {adb,adbArgs,adbRun,serial,env,checkOwner} = tools
  const {maxFps, bitRate, hardware} = settings
  const direct = hardware.transport === 'local' || hardware.transport === 'auto'
  const endpoint = direct && localEndpoint(session.status.db_id)
  if (direct && !endpoint) {
    if (hardware.transport === 'auto') {
      session.status.encoder_policy = 'no_mount'
      return
    }
    throw Error('Direct capture unavailable')
  }
  const prefix = ['-s', serial]
  const jar = '/data/local/tmp/kiloray-screen-v1.jar'
  const command = ['shell','-T','CLASSPATH='+jar,'exec','app_process','/','app.kiloray.codec.Screen']
  await adbRun([...prefix,'push',path.join(projectRoot,'resources/screen-capture/screen.jar'),jar])
  signal.throwIfAborted()
  const probe = endpoint ? ['shell','-T','test','-x','/dev/kiloray-stream','&&',...command.slice(2)] : command
  const screen = geometry(await adbRun([...prefix,...probe,'--size']),session.maxSize)
  if (hardware.transport === 'auto') {
    const decision = capturePolicy(screen,maxFps,hostMemory())
    session.status.encoder_policy = decision
    if (decision !== 'local') return
  }
  const {width, height} = screen
  const args = ffmpegArgs({...hardware,width,height,maxFps,bitRate})
  const mux = new VaapiMux(width,height)
  await checkOwner()
  signal.throwIfAborted()
  let capture, listener, encoder, timer, stopped=false, consumer, problem, lastWake=0
  const first=[]
  const timestamp = presentationClock()
  let metadata = true
  let onAbort
  function close() {
    if (stopped) return
    stopped=true
    clearTimeout(timer)
    signal.removeEventListener('abort',onAbort)
    listener?.close()
    capture?.stdout?.destroy()
    if (capture && capture.exitCode===null) capture.kill()
    stopEncoder(encoder)
  }
  // A single byte wakes the mirror from its idle sampling interval. A drag
  // needs at most ten pulses per second and never queues behind a slow ADB.
  function wake() {
    const stdin = capture?.stdin
    if (!endpoint || stopped || !stdin?.writable || stdin.writableLength) return
    const now = performance.now()
    if (lastWake && now - lastWake < 100) return
    lastWake = now
    stdin.write('\x01')
  }
  return new Promise((resolve,reject) => {
    const failed=()=>{
      if (stopped) return
      problem=Error('Host video capture stopped')
      close()
      if (consumer) session.fail(problem)
      else reject(problem)
    }
    onAbort = () => { close(); reject(Error('Capture cancelled')) }
    signal.addEventListener('abort',onAbort,{once:true})
    timer=setTimeout(failed,11000)
    function launch() {
      if (stopped) return
      try {
        const options = [String(width),String(height),String(maxFps),'0','500']
        if (endpoint) options.push(endpoint.token)
        capture = spawn(adb,[...adbArgs,...prefix,...command,...options],
          {env,stdio:endpoint ? ['pipe','ignore','ignore'] : ['ignore','pipe','ignore']})
        capture.stdin?.on('error', () => {}) // Optional wake channel. Exit events own teardown.
        capture.on('error',failed)
        capture.on('exit',failed)
        if (!endpoint) encode(capture.stdout)
      } catch { failed() }
    }
    if (!endpoint) return launch()
    // Listen before app_process connects. Stop accepting as soon as FFmpeg
    // inherits the single paused socket. No RGBA bytes pass through V8.
    try {
      listener = net.createServer({pauseOnConnect:true}, peer => {
        if (stopped || !capture || encoder) return peer.destroy()
        listener.close()
        listener=undefined
        encode(peer)
      })
      listener.on('error',failed)
      listener.listen(endpoint.file, () => {
        if (stopped) return
        try {
          fs.chownSync(endpoint.file,0,2000)
          fs.chmodSync(endpoint.file,0o620)
          launch()
        } catch { failed() }
      })
    } catch { failed() }
    function encode(input) {
      input.on('error',failed)
      try {
        encoder=spawn('/usr/bin/ffmpeg',args,{env,stdio:[input,'pipe','ignore']})
      } catch { return failed() }
      finally { input.destroy() }
      encoder.on('error',failed)
      encoder.on('exit',failed)
      encoder.stdout.on('error',failed)
      encoder.stdout.on('data',chunk=>{
        if (stopped) return
        try {
          for (const packet of mux.push(chunk)) {
            if (metadata) metadata = false
            else timestamp(packet)
            if (consumer) {consumer.push(packet);continue}
            first.push(packet)
            if (first.length>24) return failed()
            if (first.length>2 && (packet[0]&0x40)) {
              clearTimeout(timer)
              encoder.stdout.pause()
              resolve({screen, wake, transport:endpoint ? 'local' : 'adb', attach(demux) {
                if (problem || stopped) throw problem || Error('Capture stopped')
                consumer=demux
                for (const p of first) consumer.push(p)
                first.length=0
                encoder.stdout.resume()
              }})
            }
          }
        } catch { failed() }
      })
    }
  })
}
module.exports = {startCapture, hostVideoSettings, mapControl, geometry, presentationClock, capturePolicy, stopEncoder}
