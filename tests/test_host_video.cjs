'use strict'

const {test} = require('node:test')
const assert = require('node:assert/strict')
const {EventEmitter, getEventListeners} = require('node:events')
const {readFileSync} = require('node:fs')
const {compileFunction} = require('node:vm')
const {createRequire} = require('node:module')
const path = require('node:path')
const {geometry, mapControl} = require('../server/host-video.cjs')

// Exercise the real relay and FLV parser. Supply local substitutes for device,
// process and socket I/O without patching Node globals or the module cache.
function load(name, overrides, globals = {}) {
  const file = require.resolve(name)
  const mod = {exports: {}}
  const localRequire = createRequire(file)
  const bindings = {module: mod, __dirname: path.dirname(file), require: id => overrides[id] ?? localRequire(id), ...globals}
  compileFunction(readFileSync(file, 'utf8'), Object.keys(bindings), {filename: file})(...Object.values(bindings))
  return mod.exports
}

test('host capture needs administrator opt-in, executable FFmpeg and an accessible render node', () => {
  const device = '/dev/dri/renderD129'
  const metadata = {isFile: () => true, mode: 0o644, uid: 0, size: 80}
  let config = {device, vpp: true}
  const fs = {
    constants: require('node:fs').constants,
    lstatSync: name => name === '/etc/kiloray/vaapi.json' ? metadata : {isCharacterDevice: () => name === device},
    readFileSync: () => JSON.stringify(config),
    accessSync: name => assert.ok(['/usr/bin/ffmpeg', device].includes(name))
  }
  const settings = platform => load('../server/host-video.cjs', {'node:fs': fs}, {process: {platform}}).hostVideoSettings()
  assert.equal(settings('darwin'), undefined)
  assert.deepEqual(settings('linux'), config)
  for (const field of [{uid: 1}, {mode: 0o664}, {size: 1025}, {isFile: () => false}]) {
    const original = {...metadata}
    Object.assign(metadata, field)
    assert.equal(settings('linux'), undefined)
    Object.assign(metadata, original)
  }
  for (config of [{device: '/dev/dri/renderD130'}, {device: device + '/..'}, {}, null])
    assert.equal(settings('linux'), undefined)
  config = {device, vpp: 'yes'}
  assert.deepEqual(settings('linux'), {device, vpp: false})
  for (const transport of ['local','adb']) {
    config = {device,vpp:false,transport}
    assert.deepEqual(settings('linux'), config)
  }
  for (const transport of ['LOCAL','/tmp/other.sock',null,[],true]) {
    config = {device,transport}
    assert.equal(settings('linux'), undefined)
  }
  config = {device}
  fs.accessSync = () => { throw Error('unavailable') }
  assert.equal(settings('linux'), undefined)
})

test('Android logical geometry stays distinct from even, capped stream dimensions', () => {
  assert.deepEqual(geometry('480 854 0\r\n', 0), {w:480,h:854,width:480,height:854})
  assert.deepEqual(geometry('854 480 1', 570), {w:854,h:480,width:570,height:320})
  assert.deepEqual(geometry('481 855 3', 1920), {w:481,h:855,width:480,height:854})
  for (const limit of [128, 383, 640, 720, 4096]) {
    const {w,h,width,height} = geometry('1080 2400 2', limit)
    assert.ok(width <= w && height <= h && Math.max(width,height) <= limit)
    assert.ok(!(width % 2 || height % 2))
    assert.ok(Math.abs(w*height - h*width) <= 2*Math.max(w,h))
  }
  for (const value of ['', '1 500 0', '1080 9000 0', '480 854 4', '480x854', 'stderr\n480 854 0'])
    assert.throws(() => geometry(value, 0), /geometry|size/)
})

function position(type = 2, x = 160, y = 285) {
  const at = type === 2 ? 10 : 1
  const message = Buffer.alloc(type === 2 ? 32 : 21, 0x23)
  message[0] = type
  message.writeInt32BE(x, at)
  message.writeInt32BE(y, at + 4)
  message.writeUInt16BE(320, at + 8)
  message.writeUInt16BE(570, at + 10)
  return message
}

test('touch and scroll scale only position fields and reject incomplete or zero-sized packets', () => {
  const screen = geometry('480 854 0', 570)
  for (const type of [2,3]) {
    const at = type === 2 ? 10 : 1
    const message = position(type)
    const copy = Buffer.from(message)
    const output = mapControl(message, screen)
    assert.deepEqual(message, copy)
    assert.deepEqual(output.subarray(0,at), copy.subarray(0,at))
    assert.deepEqual(output.subarray(at+12), copy.subarray(at+12))
    assert.deepEqual([output.readInt32BE(at), output.readInt32BE(at+4),
      output.readUInt16BE(at+8), output.readUInt16BE(at+10)], [240,427,480,854])
    const edge = mapControl(position(type,-100,2000), screen)
    assert.deepEqual([edge.readInt32BE(at), edge.readInt32BE(at+4)], [0,853])
    assert.equal(mapControl(message.subarray(0,-1), screen), null)
    message.writeUInt16BE(0, at+10)
    assert.equal(mapControl(message, screen), null)
  }
  for (const message of [Buffer.alloc(14), Buffer.from([1,0,0,0,1,65]), Buffer.from([11])])
    assert.deepEqual(mapControl(message, screen), message)
})

// Minimal FLV framing fixture; encoded payloads only exercise transport.
function tag(hex) {
  const bytes = Buffer.from(hex, 'hex')
  const packet = Buffer.alloc(11 + bytes.length + 4)
  packet[0] = 9
  packet.writeUIntBE(bytes.length, 1, 3)
  bytes.copy(packet, 11)
  packet.writeUInt32BE(11 + bytes.length, packet.length - 4)
  return packet
}
const config = Buffer.concat([Buffer.from('464c5601010000000900000000','hex'),
  tag('17000000000164001fffe10002676401000268ee')])
const key = tag('1701000000000000026588')
const delta = tag('270100000000000002419a')
const tick = () => new Promise(resolve => setImmediate(resolve))

function pipe() {
  return Object.assign(new EventEmitter(), {
    sent: [], writableLength: 0, write(data) { this.sent.push(data) },
    pause() { this.paused=true }, resume() { this.paused=false },
    destroy() { this.destroyed=true }, setTimeout() {}
  })
}

function fixture(t, audioEnabled = false, clock = {}, io = {}) {
  const children = [], sockets = [], requests = [], errors = []
  const childProcess = {...require('node:child_process'), spawn(file,args,options) {
    io.beforeSpawn?.(file,args,options)
    const stdout = options.stdio[1] === 'pipe' ? pipe() : null
    const stdin = options.stdio[0] === 'pipe' ? Object.assign(pipe(),{writable:true}) : null
    const child = Object.assign(new EventEmitter(), {file,args,options,exitCode:null,stdout,stdin,kills:0,
      kill() { this.kills++ }})
    children.push(child)
    return child
  }}
  const host = load('../server/host-video.cjs', {'node:child_process':childProcess,...io.modules}, clock)
  const network = {connect() {
    const sock = pipe()
    sockets.push(sock)
    queueMicrotask(() => {
      sock.emit('connect')
      if (sockets.length === 1 && !io.holdHandshake) sock.emit('data', Buffer.from(audioEnabled ? '\0opus' : '\0'))
    })
    return sock
  }}
  const relay = load('../server/stream-relay.cjs',
    {'node:child_process':childProcess,'./host-video.cjs':host,'node:net':network})
  const tools = {adb:'mock-adb', adbArgs:['-P','5038'], serial:'mock-serial', env:{}, resourceDir:path.resolve(__dirname, '..'),
    async adbRun(args) {
      requests.push(args)
      if (args.includes('--size')) return '480 854 0'
      if (args.includes('tcp:0')) return '18233'
      return ''
    },
    async checkOwner() {}
  }
  const settings = {hardware:{device:'/dev/dri/renderD129',vpp:false}, maxFps:30,bitRate:2097152,audioEnabled}
  const channel = () => ({clients:new Set(),gop:[],gopSize:0})
  const session = {controller:new AbortController(),maxSize:570,status:{video_packets:0,audio_packets:0},
    channels:{video:channel(),audio:channel(),touch:channel()},pending:[],save(){},fail:error=>errors.push(error)}
  t.after(() => session.controller.abort())
  return {tools, settings, session, children, sockets, requests, errors,
    capture: () => host.startCapture(tools,settings,session), full: () => relay.runFull(session,tools,settings)}
}

for (const audio of [false,true]) test('VAAPI relay keeps queued controls and first keyframe, audio=' + audio, async t => {
  const f = fixture(t,audio)
  const {session,children,sockets} = f
  const ws = {}
  session.channels.touch.clients.add(ws)
  session.pending.push({ws,data:position()})
  const ready = f.full()
  await tick()
  const [capture,encoder] = children
  assert.ok(capture.args.includes('-T'))
  assert.ok(capture.args.includes('app.kiloray.codec.Screen'))
  assert.equal(encoder.options.stdio[0],capture.stdout)
  assert.ok(encoder.args.includes('320x570'))
  encoder.stdout.emit('data',config)
  await tick()
  assert.equal(children.length,2)
  encoder.stdout.emit('data',Buffer.concat([key,delta]))
  assert.equal(encoder.stdout.paused,true)
  await ready
  assert.equal(encoder.stdout.paused,false)
  assert.equal(children.length,3)
  assert.ok(children[2].args.includes('video=false'))
  assert.ok(children[2].args.includes('send_device_meta=false'))
  assert.equal(sockets.length,audio ? 2 : 1)
  if (audio) assert.equal(session.channels.audio.metadata.toString(),'opus')
  assert.equal(session.status.encoder,'h264_vaapi')
  assert.equal(session.status.video_packets,2)
  assert.equal(session.channels.video.config[0],0x80)
  assert.equal(session.channels.video.gop[0][0],0x40)
  const touch = sockets.at(-1)
  assert.deepEqual(touch.sent,[mapControl(position(),{w:480,h:854})])
  encoder.stdout.emit('data',delta)
  assert.equal(session.status.video_packets,3)
  session.controller.abort()
  assert.deepEqual(children.map(child => child.kills),[1,1,1])
  assert.ok(sockets.every(socket => socket.destroyed))
  assert.equal(f.requests.filter(args => args.includes('--remove')).length,1)
  assert.equal(f.errors.length,0)
})

test('capture cancellation during startup removes both children and ignores late errors', async t => {
  const f = fixture(t)
  const started = f.capture()
  await tick()
  f.session.controller.abort()
  await assert.rejects(started,/cancel/i)
  for (const child of f.children) child.emit('error',Error('late'))
  assert.deepEqual(f.children.map(child => child.kills),[1,1])
  assert.equal(f.errors.length,0)
})

test('owner mismatch prevents process startup', async t => {
  const f = fixture(t)
  f.tools.checkOwner = async () => { throw Error('generation changed') }
  await assert.rejects(f.capture(),/generation changed/)
  assert.equal(f.children.length,0)
})

test('missing first keyframe times out, kills both processes and never attaches', async t => {
  const timers = new Set()
  const f = fixture(t, false, {
    setTimeout(fn) { timers.add(fn); return fn },
    clearTimeout(fn) { timers.delete(fn) }
  })
  const started = f.capture()
  await tick()
  f.children[1].stdout.emit('data', Buffer.concat([config, delta]))
  assert.equal(timers.size, 1)
  for (const fire of [...timers]) fire()
  await assert.rejects(started,/capture stopped/i)
  assert.deepEqual(f.children.map(child => child.kills),[1,1])
  assert.equal(timers.size, 0)
  assert.equal(f.errors.length,0)
})

test('loss between first frame and control handshake prevents stale frame replay', async t => {
  const f = fixture(t)
  const ready = f.capture()
  await tick()
  const [capture, encoder] = f.children
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  const stream = await ready
  capture.emit('error', Error('device disconnected'))
  const received = []
  assert.throws(() => stream.attach(received), /capture stopped/i)
  assert.equal(received.length,0)
  assert.equal(encoder.kills,1)
})

test('invalid FLV falls back to Android without exposing child errors', async t => {
  const f = fixture(t)
  const ready = f.full()
  await tick()
  f.children[1].stdout.emit('data',Buffer.alloc(9))
  await ready
  assert.equal(f.session.status.encoder,'android')
  assert.equal(f.session.status.encoder_fallback,'capture_unavailable')
  assert.deepEqual(f.children.map(child => child.kills),[1,1,0])
  assert.ok(!f.children[2].args.includes('video=false'))
  assert.equal(f.errors.length,0)
})

test('a streaming encoder exit stops capture once and reports one sanitized failure', async t => {
  const f = fixture(t)
  const ready = f.capture()
  await tick()
  const [capture,encoder] = f.children
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  const received = []
  const stream = await ready
  stream.attach(received)
  assert.equal(received.length,3)
  encoder.exitCode=1
  encoder.emit('exit',1)
  encoder.stdout.emit('error',Error('private details'))
  capture.emit('exit',0)
  assert.equal(f.errors.length,1)
  assert.equal(f.errors[0].message,'Host video capture stopped')
  assert.equal(capture.kills,1)
  assert.equal(encoder.kills,0)
})

test('elapsed presentation timestamps survive idle gaps and same-tick bursts', () => {
  let now = 1000000000n
  const stamp = require('../server/host-video.cjs').presentationClock(() => now)
  const packet = Buffer.alloc(28)
  packet[0]=0x80
  stamp(packet)
  assert.equal(packet[0],0x80)
  packet[0]=0x40
  stamp(packet)
  assert.equal(packet.readBigUInt64BE(),1n<<62n)
  now += 1500000000n
  packet.fill(0)
  stamp(packet)
  assert.equal(packet.readBigUInt64BE(),1500000n)
  stamp(packet)
  assert.equal(packet.readBigUInt64BE(),1500001n)
})

test('ownership change during capture cannot continue to forwarding', async t => {
  const f = fixture(t)
  let checks = 0
  f.tools.checkOwner = async () => { if (++checks > 1) throw Error('generation changed') }
  await assert.rejects(f.full(),/generation changed/)
  assert.equal(f.requests.some(args=>args.includes('forward')),false)
})

// No socket, file, process or clock from the real host is used here. Model the
// parent-owned peer separately from the descriptor inherited by the encoder.
const ipcRoot = '/var/lib/kiloray/stream-ipc'
const guestId = 'KILO' + 'B'.repeat(20)
const guestDir = ipcRoot + '/' + guestId
function directFixture(t, {audio = false, holdBind = false, fault} = {}) {
  const events = [], servers = [], peers = [], inherited = []
  const bound = new Set(), timers = new Set()
  const directory = (gid, mode) => ({isDirectory: () => true, uid:0, gid, mode:0o040000 | mode})
  const dirs = new Map([[ipcRoot,directory(0,0o700)], [guestDir,directory(2000,0o710)]])
  function record(op,...args) {
    events.push([op,...args])
    if (op === fault) throw Error('private details ' + guestDir)
  }
  const fs = {
    lstatSync(name) {
      record('stat',name)
      if (!dirs.has(name)) throw Error('Missing directory')
      return dirs.get(name)
    },
    chownSync(...args) { record('chown',...args) },
    chmodSync(...args) { record('chmod',...args) }
  }
  const net = {
    createServer(options, accept) {
      record('server',options)
      const server = Object.assign(new EventEmitter(), {
        closes:0,
        listen(file, callback) {
          record('listen',file)
          this.file = file
          this.ready = callback
          bound.add(file)
          if (!holdBind) queueMicrotask(callback)
        },
        close() {
          this.closes++
          bound.delete(this.file)
        },
        // Can also simulate a peer already queued when close() raced accept().
        connect() {
          const peer = Object.assign(pipe(), {
            paused:options.pauseOnConnect, fd:40+peers.length, releases:0,
            destroy() { this.releases++; this.fd = null; this.destroyed = true }
          })
          peers.push(peer)
          accept(peer)
          return peer
        }
      })
      servers.push(server)
      return server
    }
  }
  let now = 1000
  const clock = {
    performance:{now:() => now},
    setTimeout(fn) { timers.add(fn); return fn },
    clearTimeout(fn) { timers.delete(fn) }
  }
  const f = fixture(t,audio,clock,{
    modules:{'node:fs':fs, 'node:net':net},
    beforeSpawn(file,args,options) {
      if (file === '/usr/bin/ffmpeg') {
        const input = options.stdio[0]
        record('encoder')
        inherited.push({input,fd:input.fd,paused:input.paused,readers:input.listenerCount('data')})
      } else if (args.includes('app.kiloray.codec.Screen')) record('capture')
      else record('scrcpy')
    }
  })
  f.settings.hardware.transport = 'local'
  f.session.status.db_id = guestId
  const expire = () => {
    assert.equal(timers.size,1)
    for (const fire of [...timers]) fire()
  }
  const released = () => {
    assert.equal(getEventListeners(f.session.controller.signal,'abort').length,0)
    assert.equal(bound.size,0)
    assert.equal(timers.size,0)
    for (const server of servers) assert.equal(server.closes,1)
    for (const peer of peers) assert.equal(peer.releases,1)
    for (const child of f.children) assert.equal(child.kills,child.exitCode === null ? 1 : 0)
  }
  return {...f,events,servers,dirs,peers,inherited,bound,timers,expire,released,advance(ms) { now += ms }}
}

test('explicit ADB capture never inspects IPC or supplies a socket token', async t => {
  const f = directFixture(t)
  f.settings.hardware.transport = 'adb'
  const ready = f.capture()
  await tick()
  const [capture,encoder] = f.children
  assert.deepEqual(f.events,[['capture'],['encoder']])
  assert.equal(f.servers.length,0)
  assert.ok(!f.requests.flat().includes('/dev/kiloray-stream'))
  assert.equal(capture.options.stdio[1],'pipe')
  assert.equal(encoder.options.stdio[0],capture.stdout)
  assert.ok(!capture.args.some(v => /^[a-f0-9]{32}$/.test(v)))
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  assert.equal((await ready).transport,'adb')
  f.session.controller.abort()
  f.released()
})

for (const audio of [false,true]) test('private local path hands one paused FD to FFmpeg and keeps controls, audio=' + audio, async t => {
  const f = directFixture(t,{audio,holdBind:true})
  const {session,children,servers} = f
  const ws = {}
  session.channels.touch.clients.add(ws)
  session.pending.push({ws,data:position()})
  const ready = f.full()
  await tick()
  assert.equal(servers.length,1)
  const server = servers[0]
  assert.equal(children.length,0)
  assert.ok(f.requests.some(args => args.includes('--size') && args.includes('/dev/kiloray-stream')))
  assert.equal(server.connect().destroyed,true)
  server.ready()
  const [capture] = children
  const token = capture.args.at(-1)
  assert.match(token,/^[0-9a-f]{32}$/)
  assert.equal(server.file,guestDir + '/' + token + '.sock')
  assert.deepEqual(f.events,[
    ['stat',ipcRoot],['stat',guestDir],['server',{pauseOnConnect:true}],['listen',server.file],
    ['chown',server.file,0,2000],['chmod',server.file,0o620],['capture']
  ])
  assert.deepEqual(capture.options.stdio,['pipe','ignore','ignore'])
  assert.equal(capture.stdout,null)
  assert.equal(children.length,1)
  const peer = server.connect()
  const encoder = children[1]
  assert.equal(encoder.file,'/usr/bin/ffmpeg')
  assert.equal(encoder.options.stdio[0],peer)
  assert.deepEqual(f.inherited,[{input:peer,fd:41,paused:true,readers:0}])
  assert.equal(peer.fd,null)
  assert.equal(f.bound.size,0)
  assert.equal(server.connect().destroyed,true)
  assert.equal(children.length,2)
  encoder.stdout.emit('data',Buffer.concat([config,key,delta]))
  await ready
  assert.equal(children.length,3)
  assert.ok(children[2].args.includes('video=false'))
  assert.equal(session.status.encoder,'h264_vaapi')
  assert.equal(session.status.encoder_transport,'local')
  assert.equal(session.status.video_packets,2)
  assert.equal(session.status.encoder_fallback,undefined)
  assert.equal(JSON.stringify(session.status).includes(token),false)
  assert.equal(f.sockets.length,audio ? 2 : 1)
  if (audio) assert.equal(session.channels.audio.metadata.toString(),'opus')
  assert.deepEqual(f.sockets.at(-1).sent,[mapControl(position(),{w:480,h:854})])
  assert.deepEqual(capture.stdin.sent,['\x01'])
  assert.equal(f.timers.size,0)
  session.controller.abort()
  encoder.emit('error',Error('late child error'))
  assert.deepEqual(f.errors,[])
  assert.ok(f.sockets.every(socket => socket.destroyed))
  assert.equal(f.requests.filter(args => args.includes('--remove')).length,1)
  f.released()
})

test('local capture rejects invalid identities and unsafe or missing IPC directories before any guest command', async t => {
  const f = directFixture(t)
  for (const id of [undefined, '../'+guestId, guestId+'/other', 'IOS'+'B'.repeat(20), [guestId]]) {
    f.session.status.db_id = id
    await assert.rejects(f.capture(),/Direct capture unavailable/)
  }
  assert.deepEqual(f.events,[])
  f.session.status.db_id = guestId
  for (const [name,dir] of [...f.dirs]) {
    for (const bad of [{uid:1}, {gid:1}, {mode:dir.mode | 0o002}, {mode:dir.mode | 0o2000},
      {isDirectory:()=>false}, null]) {
      if (bad) f.dirs.set(name,{...dir,...bad})
      else f.dirs.delete(name)
      await assert.rejects(f.capture(),/Direct capture unavailable/)
      f.dirs.set(name,dir)
    }
  }
  assert.deepEqual(f.requests,[])
  assert.deepEqual(f.children,[])
  assert.deepEqual(f.servers,[])
  f.released()
})

for (const stage of ['binding','connection','first-frame']) {
  for (const abort of [true,false]) test('local ' + stage + (abort ? ' cancellation' : ' timeout') + ' releases resources once', async t => {
    const f = directFixture(t,{holdBind:stage==='binding'})
    const ready = f.capture()
    await tick()
    const server = f.servers[0]
    if (stage === 'first-frame') {
      server.connect()
      f.children[1].stdout.emit('data',Buffer.concat([config,delta]))
    }
    const expected = {binding:0,connection:1,'first-frame':2}[stage]
    assert.equal(f.children.length,expected)
    if (abort) f.session.controller.abort()
    else f.expire()
    await assert.rejects(ready,abort ? /cancel/i : /capture stopped/i)
    assert.equal(getEventListeners(f.session.controller.signal,'abort').length,0)
    if (stage === 'binding') server.ready()
    assert.equal(server.connect().destroyed,true)
    for (const child of f.children) child.emit('error',Error('late failure'))
    f.session.controller.abort()
    assert.equal(f.children.length,expected)
    assert.deepEqual(f.errors,[])
    f.released()
  })
}

test('touch wakes local capture with a bounded one-byte pulse, even during a continuous drag', async t => {
  const f = directFixture(t)
  const ready = f.full()
  await tick()
  f.servers[0].connect()
  const [capture,encoder] = f.children
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  await ready
  const {stdin} = capture
  const send = (message = position()) => f.session.touch.write(message)
  assert.deepEqual(stdin.sent,[])
  send(Buffer.from([11]))
  send(position().subarray(0,-1))
  assert.deepEqual(stdin.sent,[])
  send()
  for (let i=0; i<99; i++) {
    f.advance(1)
    send()
  }
  assert.deepEqual(stdin.sent,['\x01'])
  f.advance(1)
  send(position(3))
  assert.deepEqual(stdin.sent,['\x01','\x01'])
  f.advance(150)
  stdin.writableLength = 1
  send()
  stdin.writableLength = 0
  stdin.writable = false
  send()
  assert.equal(stdin.sent.length,2)
  assert.equal(f.sockets[0].sent.length,104)
  stdin.emit('error',Error('EPIPE'))
  assert.deepEqual(f.errors,[])
  assert.equal(encoder.kills,0)
  f.session.controller.abort()
  f.released()
})

for (const fault of ['directory','probe','server','listen','bind-error','chown','chmod','capture','encoder',
  'timeout','disconnect','bad-flv']) {
  test('local startup failure resumes Android screen and input without exposing IPC details: ' + fault, async t => {
    const f = directFixture(t,{fault,holdBind:fault === 'bind-error'})
    if (fault === 'directory') f.dirs.delete(guestDir)
    if (fault === 'probe') {
      const run = f.tools.adbRun
      f.tools.adbRun = async args => {
        if (args.includes('--size')) throw Error('private details ' + guestDir)
        return run(args)
      }
    }
    const {session,children,servers} = f
    const ws = {}, tap = position()
    session.channels.touch.clients.add(ws)
    session.pending.push({ws,data:tap})
    const ready = f.full()
    await tick()
    if (fault === 'bind-error') servers[0].emit('error',Error('private details ' + guestDir))
    if (fault === 'timeout') f.expire()
    if (['encoder','disconnect','bad-flv'].includes(fault)) {
      servers[0].connect()
      if (fault === 'disconnect') {
        children[0].exitCode = 1
        children[0].emit('exit',1)
      } else if (fault === 'bad-flv') children[1].stdout.emit('data',Buffer.alloc(9))
    }
    await ready
    assert.equal(session.status.encoder,'android')
    assert.equal(session.status.encoder_transport,'android')
    assert.equal(session.status.encoder_fallback,'capture_unavailable')
    assert.doesNotMatch(JSON.stringify(session.status),/private details|stream-ipc|[0-9a-f]{32}\.sock/)
    assert.deepEqual(f.errors,[])
    assert.equal(f.bound.size,0)
    assert.equal(f.timers.size,0)
    assert.equal(f.sockets.length,2)
    // The scrcpy relay still owns one abort listener. The failed capture
    // must release its own closure without waiting for this connection to end.
    assert.equal(getEventListeners(session.controller.signal,'abort').length,1)
    assert.deepEqual(f.sockets.at(-1).sent,[tap])
    const android = children.at(-1)
    assert.ok(android.args.includes('com.genymobile.scrcpy.Server'))
    assert.ok(!android.args.includes('video=false'))
    assert.equal(android.kills,0)
    for (const child of children.slice(0,-1)) {
      assert.equal(child.kills,child.exitCode === null ? 1 : 0)
      child.emit('error',Error('late exit'))
    }
    // Deliver a real scrcpy-shaped video message after the fallback. No
    // unconfirmed host frame or error may have polluted the decoder state.
    const meta = Buffer.alloc(76)
    meta.write('h264',64)
    meta.writeUInt32BE(320,68)
    meta.writeUInt32BE(570,72)
    const frame = Buffer.from('400000000000000000000006000000016588','hex')
    f.sockets[0].emit('data',Buffer.concat([meta,frame]))
    assert.equal(session.status.video_packets,1)
    assert.deepEqual(session.channels.video.gop,[frame])
    assert.deepEqual(f.errors,[])
    session.controller.abort()
    assert.ok(f.sockets.every(socket => socket.destroyed))
    assert.equal(f.requests.filter(args => args.includes('--remove')).length,1)
    f.released()
  })
}

test('a local mirror exit stops FFmpeg and suppresses late frames and wakeups', async t => {
  const f = directFixture(t)
  const ready = f.capture()
  await tick()
  const server = f.servers[0]
  server.connect()
  const [capture,encoder] = f.children
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  const stream = await ready
  const received = []
  stream.attach(received)
  assert.equal(stream.transport,'local')
  assert.equal(received.length,3)
  capture.exitCode = 1
  capture.emit('exit',1)
  encoder.stdout.emit('data',delta)
  encoder.stdout.emit('error',Error(server.file))
  capture.emit('error',Error('private details'))
  stream.wake()
  assert.deepEqual(capture.stdin.sent,[])
  assert.equal(received.length,3)
  assert.deepEqual(f.errors.map(e=>e.message),['Host video capture stopped'])
  f.session.controller.abort()
  f.released()
})

for (const reason of ['no_mount','pixel_budget','cooldown']) test('automatic mode chooses Android without failing: '+reason, async t => {
  const f=directFixture(t)
  f.settings.hardware.transport='auto'
  if (reason==='no_mount') f.dirs.delete(guestDir)
  if (reason==='pixel_budget') {
    f.session.maxSize=0
    const adb=f.tools.adbRun
    f.tools.adbRun=args => args.includes('--size') ? '2160 3840 0' : adb(args)
  }
  if (reason==='cooldown') f.tools.retryCaptureAfter=performance.now()+30000
  await f.full()
  assert.equal(f.session.status.encoder,'android')
  assert.equal(f.session.status.encoder_policy,reason)
  assert.equal(f.session.status.encoder_fallback,undefined)
  assert.equal(f.servers.length,0)
  assert.equal(f.children.length,1)
  assert.ok(f.children[0].args.includes('com.genymobile.scrcpy.Server'))
})

test('automatic capture setup failure backs off only for the affected relay', async t => {
  const f=directFixture(t,{fault:'listen'})
  f.settings.hardware.transport='auto'
  const started=performance.now()
  await f.full()
  assert.equal(f.session.status.encoder_fallback,'capture_unavailable')
  assert.equal(f.session.status.encoder_policy,undefined)
  assert.ok(f.tools.retryCaptureAfter>=started+30000)
  assert.ok(f.tools.retryCaptureAfter<=performance.now()+30000)
  assert.equal(directFixture(t).tools.retryCaptureAfter,undefined)
})

test('a cold control channel cannot back up video, and queued taps wait for the handshake', async t => {
  const f = fixture(t,false,{}, {holdHandshake:true})
  const ws = {}
  f.session.channels.touch.clients.add(ws)
  f.session.pending.push({ws,data:position()})
  const ready = f.full()
  await tick()
  const encoder = f.children[1]
  encoder.stdout.emit('data',Buffer.concat([config,key]))
  await tick()
  assert.equal(encoder.stdout.paused,false)
  for(let i=0;i<80;i++) encoder.stdout.emit('data',delta)
  assert.equal(f.session.status.video_packets,81)
  assert.equal(f.sockets[0].sent.length,0)
  f.sockets[0].emit('data', Buffer.alloc(1))
  await ready
  assert.equal(f.sockets[0].sent.length,1)
  assert.equal(f.session.pending.length,0)
  assert.deepEqual(f.errors,[])
})

for (const stuck of [false,true]) test('bounded shutdown of the owned encoder, stuck='+stuck, () => {
  let timeout
  const {stopEncoder} = load('../server/host-video.cjs', {}, {
    setTimeout(fn,ms) { assert.equal(ms,1500); timeout=fn;return {unref(){}} },
    clearTimeout() {timeout=null}
  })
  const signals=[]
  const child = Object.assign(new EventEmitter(),{
    pid:42,exitCode:null,signalCode:null,stdout:pipe(),kill(sig='SIGTERM'){signals.push(sig)}
  })
  child.stdout.pause()
  stopEncoder(child)
  assert.equal(child.stdout.paused,false)
  if (stuck) timeout()
  child.signalCode=signals.at(-1)
  child.emit('exit')
  assert.equal(timeout,null)
  assert.deepEqual(signals,stuck ? ['SIGTERM','SIGKILL'] : ['SIGTERM'])
})
