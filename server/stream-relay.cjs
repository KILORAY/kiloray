#!/usr/bin/env node
'use strict';
// Independent scrcpy 3.3.3 transport for KILORAY desktop.
// No renderer changes, screenshots, synthetic frames, or vendor SCD binaries.
const fs = require('node:fs');
const path = require('node:path');
const projectRoot = require('./project-root.cjs');
const net = require('node:net');
const crypto = require('node:crypto');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const run = promisify(execFile);
const { setTimeout: waitForSlot } = require('node:timers/promises');
const { previewRelay, runPreview } = require('./preview-relay.cjs');
const { androidStream } = require(path.join(projectRoot, 'desktop/electron/secure-transport.cjs'));
const {startCapture, hostVideoSettings, mapControl} = require('./host-video.cjs');
const MAX_PACKET = 4 * 1024 * 1024;

class ScrcpyDemux {
  constructor(metadataSize, onMetadata, onPacket) {
    this.metadataSize = metadataSize;
    this.onMetadata = onMetadata;
    this.onPacket = onPacket;
    this.block = Buffer.allocUnsafe(metadataSize);
    this.header = Buffer.allocUnsafe(12);
    this.offset = 0;
    this.metadata = null;
    this.disabled = false;
  }
  push(chunk) {
    if (this.disabled) return;
    if (chunk.length + this.offset > MAX_PACKET * 2) throw new Error('Scrcpy input exceeded limit');
    // A TCP fragment is copied directly into its final frame, including when
    // an IDR spans many reads. Only the 12-byte header is copied twice.
    let start = 0;
    while (start < chunk.length) {
      const copied = chunk.copy(this.block, this.offset, start);
      this.offset += copied;
      start += copied;
      if (this.offset < this.block.length) return;
      if (!this.metadata) {
        this.metadata = this.block;
        this.onMetadata(this.metadata);
        if (this.metadataSize === 4 && this.metadata.readUInt32BE() <= 1) {
          this.disabled = true;
          return;
        }
      } else {
        if (this.block === this.header) {
          const size = this.header.readUInt32BE(8);
          if (size > MAX_PACKET) throw new Error('Invalid scrcpy packet length');
          this.block = Buffer.allocUnsafe(size + 12);
          this.header.copy(this.block);
          if (size) continue;
        }
        const packet = this.block;
        this.onPacket(packet, !!(packet[0] & 0x80), !!(packet[0] & 0x40));
      }
      this.block = this.header;
      this.offset = 0;
    }
  }
}

function ipv4Number(ip) {
  if (net.isIP(ip) !== 4) throw new Error('IPv4 required');
  return ip.split('.').reduce((n, s) => (n * 256 + Number(s)) >>> 0, 0);
}

function send(ws, data) {
  if (ws.readyState !== 1) return;
  if (ws.bufferedAmount > 2 * 1024 * 1024) return ws.close(1013, 'Viewer too slow');
  ws.send(data, { binary: true });
}

function runtimePaths(platform = process.platform) {
  if (platform === 'darwin') {
    const sdk = process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT || path.join(require('node:os').homedir(), 'Library/Android/sdk');
    const adb = path.join(sdk, 'platform-tools/adb');
    return { resourceDir: path.join(projectRoot, 'resources/scrcpy'), adb: fs.existsSync(adb) ? adb : 'adb' };
  }
  // spawn and execFile use the service's own PATH, matching Python's shutil.which.
  return { resourceDir: path.join(projectRoot, 'resources/scrcpy'), adb: 'adb' };
}

async function main() {
  const { WebSocketServer } = require('ws');
  const options = {};
  for (let i = 2; i < process.argv.length; i += 2) {
    if (!process.argv[i].startsWith('--') || !process.argv[i + 1]) throw new Error('Expected --key value');
    options[process.argv[i].slice(2)] = process.argv[i + 1];
  }
  const id = options.instance;
  if (!/^KILO[A-F0-9]{20}$/.test(id || '')) throw new Error('--instance requires an owned instance ID');
  const base = options.url || 'http://127.0.0.1:18194';
  const apiUrl = new URL(base);
  if (apiUrl.protocol !== 'http:' || apiUrl.hostname !== '127.0.0.1') throw new Error('Independent loopback API required');
  async function api(endpoint, body) {
    const r = await fetch(base + endpoint, { method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(40000) });
    const result = await r.json();
    if (result.code !== 200) throw new Error(result.msg);
    return result.data;
  }
  const detail = await api('/container_api/v1/get_android_detail/' + id);
  if (detail.state !== 'running') throw new Error('Original Android instance is not running');
  const boot = await api('/android_api/v1/shell/' + id, { cmd: 'getprop sys.boot_completed' });
  if (boot.exit_code !== 0 || boot.stdout.trim() !== '1') throw new Error('Android has not completed boot');
  if (!Number.isInteger(detail.adb_port) || detail.adb_port < 31000 || detail.adb_port > 39999) throw new Error('Invalid instance ADB port');
  const { resourceDir, adb } = runtimePaths();
  if (path.isAbsolute(adb)) fs.accessSync(adb, fs.constants.X_OK);
  fs.accessSync(path.join(resourceDir, 'scrcpy-server'), fs.constants.R_OK);
  const stateDir = path.join(projectRoot, 'state');
  let scd = { config: { audio: 'true', max_fps: '30', video_bit_rate: '2097152' }, revision: 0 };
  const scdFile = path.join(stateDir, 'scd', id + '.json');
  if (fs.existsSync(scdFile)) {
    const record = JSON.parse(fs.readFileSync(scdFile, 'utf8'));
    if (record.db_id === id && record.created === detail.created) scd = record;
  }
  const audioEnabled = scd.config.audio !== 'false';
  const maxFps = Number(scd.config.max_fps), bitRate = Number(scd.config.video_bit_rate);
  if (!Number.isInteger(maxFps) || maxFps < 1 || maxFps > 120 ||
      !Number.isInteger(bitRate) || bitRate < 64000 || bitRate > 50000000) throw new Error('Invalid stored SCD configuration');
  const adbHome = path.join(stateDir, 'adb');
  fs.mkdirSync(adbHome, { recursive: true, mode: 0o700 });
  const serial = '127.0.0.1:' + detail.adb_port;
  const adbArgs = ['-P', '5038']; // separate from the user's ordinary ADB server
  const env = { ...process.env, ANDROID_USER_HOME: adbHome };
  if (process.platform === 'linux') env.HOME = adbHome;
  for (const key of ['ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_ADDRESS', 'ANDROID_ADB_SERVER_PORT']) delete env[key];
  async function adbRun(args) {
    return (await run(adb, adbArgs.concat(args), { env, timeout: 15000, maxBuffer: 1024 * 1024 })).stdout.trim();
  }
  async function checkOwner(interactive = false, stagger = false) {
    const current = interactive
      ? await api('/api/stream/activate/' + id, { created: detail.created, adb_port: detail.adb_port, stagger })
      : await api('/container_api/v1/get_android_detail/' + id);
    if (current.state !== 'running' || current.created !== detail.created || current.adb_port !== detail.adb_port)
      throw new Error('Stream owner changed');
    return current;
  }
  const listeners = [];
  const streamDir = path.join(stateDir, 'streams');
  fs.mkdirSync(streamDir, { recursive: true, mode: 0o700 });
  const stateFile = path.join(streamDir, id + '.json');
  const status = { db_id: id, created: detail.created, pid: process.pid, listening: false,
    android_boot_verified: true, video_packets: 0, audio_packets: 0, main_active: false,
    control_active: false, on_demand: true, adaptive_stream: true, preview_active: false,
    video_verified: false, touch_verified: false, implementation: 'independent-scrcpy-relay',
    config_revision: scd.revision, audio_enabled: audioEnabled };
  function save() {
    status.updated_at = Date.now();
    const temp = stateFile + '.' + process.pid + '.tmp';
    fs.writeFileSync(temp, JSON.stringify(status), { mode: 0o600 });
    fs.renameSync(temp, stateFile);
  }
  const tools = { adb, adbArgs, adbRun, serial, resourceDir, env, checkOwner };
  const preview = previewRelay({
    Demux: ScrcpyDemux, send,
    launch: async (signal, demux) => {
      await api('/api/stream/activate/' + id, {
        created: detail.created, adb_port: detail.adb_port, preview: true
      });
      signal.throwIfAborted();
      await adbRun(['connect', serial]);
      return runPreview(tools, signal, demux);
    },
    onState: active => { status.preview_active = active; }
  });
  const full = demandRelay({ status, save, maxSize: Number(scd.config.max_size ?? 0), launch: session =>
    runFull(session, tools, { maxFps, bitRate, audioEnabled, hardware: hostVideoSettings() }) });
  let ended = false, timer;
  function fail(error) {
    if (ended) return;
    ended = true;
    clearInterval(timer);
    status.listening = false;
    preview.stop();
    full.stop();
    status.error = String(error.message || error).slice(0, 800);
    save();
    for (const s of listeners) s.close();
    console.error(status.error);
    process.exitCode = 1;
  }
  process.once('SIGINT', () => fail(new Error('Relay stopped')));
  process.once('SIGTERM', () => fail(new Error('Relay stopped')));
  const binds = [{ ip: '127.0.0.1', allow: peer => peer === '127.0.0.1' }];
  if (options['lan-cidr']) {
    const [ip, bits] = options['lan-cidr'].split('/');
    if (!/^\d+$/.test(bits || '') || Number(bits) < 8 || Number(bits) > 30) throw new Error('Invalid LAN prefix');
    const mask = (0xffffffff << (32 - Number(bits))) >>> 0;
    const subnet = (ipv4Number(ip) & mask) >>> 0;
    binds.push({ ip, allow: peer => net.isIP(peer) === 4 && ((ipv4Number(peer) & mask) >>> 0) === subnet });
  }
  async function listen(name, defaultPort) {
    const port = Number(options[name + '-port'] || defaultPort);
    if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Invalid WebSocket port');
    for (const bind of binds) {
      if (ended) return;
      const wss = new WebSocketServer({ host: bind.ip, port, maxPayload: 65536, perMessageDeflate: false,
        verifyClient: ({ req, origin }) => bind.allow(req.socket.remoteAddress) && androidStream(name, req.url) !== null &&
          [bind.ip, bind.ip === '127.0.0.1' ? 'localhost' : bind.ip].includes((req.headers.host || '').split(':')[0]) &&
          (!origin || origin === 'null' || origin === 'file://' || origin === 'http://' + req.headers.host) });
      listeners.push(wss);
      await new Promise((resolve, reject) => { wss.once('listening', resolve); wss.once('error', reject); });
      wss.on('error', fail);
      wss.on('connection', (ws, req) => {
        if (ended) return ws.terminate();
        const requested = androidStream(name, req.url);
        if (requested === 'preview') return preview.subscribe(ws);
        full.subscribe(name, ws, requested);
      });
    }
    status[name + '_port'] = port;
  }
  try {
    await listen('video', 18200);
    await listen('audio', 18201);
    await listen('touch', 18202);
    if (ended) return;
    status.listening = true;
    save();
    timer = setInterval(save, 3000);
    timer.unref();
  } catch (e) { fail(e); }
}

// A relay can listen without capturing anything. Video, audio and control share
// one on-demand scrcpy session. A preview never subscribes to these channels.
function demandRelay({ status, save, launch, maxSize = 0, idleMs = 4000, joinMs = 100 }) {
  if (maxSize !== 0 && (!Number.isInteger(maxSize) || maxSize < 128 || maxSize > 4096))
    throw new Error('Invalid stored SCD max_size');
  const channels = Object.fromEntries(['video', 'audio', 'touch'].map(name =>
    [name, { clients: new Set(), metadata: null, config: null, gop: [], gopSize: 0 }]));
  const joining = new Map();
  let current, idle, stopped = false;
  const count = () => Object.values(channels).reduce((n, c) => n + c.clients.size, 0);
  function release(session) {
    current = null;
    clearTimeout(idle);
    clearTimeout(session.delay);
    session.controller.abort();
    for (const c of Object.values(channels)) {
      c.metadata = c.config = null;
      c.gop = [];
      c.gopSize = 0;
    }
    delete status.width;
    delete status.height;
    delete status.codec;
    delete status.session_max_size;
    delete status.encoder;
    delete status.encoder_device;
    delete status.encoder_transport;
    delete status.encoder_policy;
    delete status.encoder_fallback;
    Object.assign(status, { main_active: false, control_active: false, video_packets: 0, audio_packets: 0 });
  }
  function finish(session, error) {
    if (current !== session) return;
    release(session);
    for (const c of Object.values(channels)) {
      for (const ws of [...c.clients]) {
        c.clients.delete(ws);
        if (stopped) ws.terminate();
        else ws.close(1013, 'Screen disconnected');
      }
    }
    if (error) status.session_error = 'disconnected';
    save();
  }
  function begin(session) {
    clearTimeout(session.delay);
    session.delay = null;
    Promise.resolve().then(() => { if (current === session) return launch(session); }).catch(session.fail);
  }
  function start(limit, video, controlOnly = false) {
    // Never restart while another video viewer is watching. Audio/control
    // sockets and input queued during a handshake survive a size change.
    const previous = current;
    if (previous) release(previous);
    const session = current = {
      controller: new AbortController(), channels, status, save, maxSize: limit,
      controlOnly: Boolean(controlOnly),
      pending: previous?.pending ?? [], pendingBytes: previous?.pendingBytes ?? 0,
      fail: error => finish(session, error)
    };
    status.main_active = !session.controlOnly;
    status.session_max_size = limit;
    delete status.session_error;
    delete status.audio_stream_ended;
    // Audio/control sometimes reach the relay first over the paired tunnel.
    if (video) begin(session);
    else session.delay = setTimeout(() => begin(session), joinMs);
  }
  function attach(name, ws, limit) {
    clearTimeout(idle);
    const video = name === 'video';
    const needsMedia = video || name === 'audio';
    const controlOnly = name === 'touch' && !channels.video.clients.size && !channels.audio.clients.size;
    if (!current) start(limit, video, controlOnly);
    else if (needsMedia && current.controlOnly) start(limit, video, false);
    else if (video && !channels.video.clients.size && current.maxSize !== limit) start(limit, true, false);
    else if (video && current.delay) begin(current);
    const c = channels[name];
    c.clients.add(ws);
    status.control_active = channels.touch.clients.size > 0;
    save();
    ws.once('close', () => {
      if (!c.clients.delete(ws) || !current) return;
      status.control_active = channels.touch.clients.size > 0;
      save();
      if (!count()) {
        const session = current;
        if (session.delay) return finish(session);
        idle = setTimeout(() => finish(session), idleMs);
        idle.unref();
      }
    });
    if (c.metadata) send(ws, c.metadata);
    if (c.config) send(ws, c.config);
    ws.waitForKey = video && c.gop.length === 0;
    for (const packet of c.gop) send(ws, packet);
    if (name === 'touch') ws.on('message', (data, binary) => {
      const session = current;
      if (!session || !c.clients.has(ws) || !binary || data.length > 65536) return;
      if (!session.touch) {
        if (session.pendingBytes + data.length > 65536 || session.pending.length >= 256)
          return ws.close(1013, 'Control queue full');
        session.pending.push({ ws, data });
        session.pendingBytes += data.length;
      } else if (session.touch.writableLength > 65536) ws.close(1013, 'Control queue full');
      else session.touch.write(data);
    });
  }
  return {
    subscribe(name, ws, requested = 0) {
      if (stopped) return ws.terminate();
      ws.on('error', () => ws.terminate());
      if (name === 'audio' && !status.audio_enabled) return ws.close(1000, 'Audio disabled');
      const limit = requested && maxSize ? Math.min(requested, maxSize) : requested || maxSize;
      if (name === 'video' && channels.video.clients.size && current.maxSize !== limit) {
        // The replacement upgrade can overtake the old socket's close. Hold
        // its first frame briefly so it never sees the previous decoder config.
        const timer = setTimeout(() => {
          joining.delete(ws);
          if (ws.readyState === 1) attach(name, ws, limit);
        }, joinMs);
        joining.set(ws, timer);
        ws.once('close', () => { clearTimeout(timer); joining.delete(ws); });
      } else attach(name, ws, limit);
    },
    stop() {
      stopped = true;
      for (const [ws, timer] of joining) {
        clearTimeout(timer);
        ws.terminate();
      }
      joining.clear();
      if (current) finish(current);
    }
  };
}

async function runFull(session, tools, settings) {
  const { controller, channels, status, save, fail } = session;
  const { signal } = controller;
  const { adb, adbArgs, adbRun, serial, resourceDir, env, checkOwner } = tools;
  const { maxFps, bitRate, audioEnabled } = settings;
  const { maxSize } = session;
  const sockets = new Set();
  const prefix = ['-s', serial];
  const remoteJar = '/data/local/tmp/kiloray-scrcpy-3.3.3.jar';
  const scid = (crypto.randomBytes(4).readUInt32BE() & 0x7fffffff).toString(16).padStart(8, '0');
  const deadline = setTimeout(() => fail(new Error('Frame timeout')), settings.hardware ? 32000 : 15000);
  let child, port;
  const remove = value => adbRun([...prefix, 'forward', '--remove', 'tcp:' + value]).catch(() => {});
  signal.addEventListener('abort', () => {
    clearTimeout(deadline);
    for (const socket of sockets) socket.destroy();
    if (child && child.exitCode === null) child.kill();
    if (port) remove(port);
  }, { once: true });
  signal.throwIfAborted();
  const activation = await checkOwner(true, settings.hardware?.transport === 'auto');
  signal.throwIfAborted();
  if (Number.isInteger(activation?.start_delay_ms) && activation.start_delay_ms > 0) {
    await waitForSlot(Math.min(activation.start_delay_ms, 3000), undefined, {signal});
    await checkOwner();
    signal.throwIfAborted();
  }
  await adbRun(['connect', serial]);
  signal.throwIfAborted();
  await adbRun([...prefix, 'push', path.join(resourceDir, 'scrcpy-server'), remoteJar]);
  signal.throwIfAborted();
  let capture;
  const controlOnly = Boolean(session.controlOnly);
  const automatic = settings.hardware?.transport === 'auto';
  if (!controlOnly) {
    if (automatic && tools.retryCaptureAfter > performance.now()) {
      status.encoder_policy = 'cooldown';
    } else if (settings.hardware) {
      try { capture = await startCapture(tools, settings, session); }
      catch {
        signal.throwIfAborted();
        await checkOwner();
        signal.throwIfAborted();
        status.encoder_fallback = 'capture_unavailable';
        delete status.encoder_policy;
        if (automatic) tools.retryCaptureAfter = performance.now() + 30000;
      }
      signal.throwIfAborted();
    }
  }
  port = Number(await adbRun([...prefix, 'forward', 'tcp:0', 'localabstract:scrcpy_' + scid]));
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    port = undefined;
    throw new Error('Invalid ADB forward');
  }
  if (signal.aborted) return remove(port);
  await checkOwner();
  signal.throwIfAborted();
  // Drain the independent video path immediately after owner validation.
  // Waiting here for a cold control JVM can fill FFmpeg's output pipe and
  // stall the mirror. Inputs stay queued and the handshake deadline stays
  // armed until touch is attached.
  const { video: vc, audio: ac, touch: tc } = channels;
  function metadata(c, data) { c.metadata = data; for (const ws of c.clients) send(ws, data); }
  const vd = new ScrcpyDemux(76, m => {
    status.codec = m.toString('ascii', 64, 68);
    status.width = m.readUInt32BE(68); status.height = m.readUInt32BE(72);
    metadata(vc, m);
  }, (packet, config, key) => {
    if (config || key) { vc.gop = []; vc.gopSize = 0; }
    if (config) vc.config = packet;
    else {
      if (++status.video_packets === 1) {
        if (session.touch) clearTimeout(deadline);
        save();
      }
      if (key || vc.gop.length) {
        vc.gop.push(packet); vc.gopSize += packet.length;
        if (vc.gopSize > 2 * 1024 * 1024) { vc.gop = []; vc.gopSize = 0; }
      }
    }
    for (const ws of vc.clients) {
      if (key) ws.waitForKey = false;
      if (config || !ws.waitForKey) send(ws, packet);
    }
  });
  if (capture) {
    status.encoder = 'h264_vaapi';
    status.encoder_device = settings.hardware.device;
    status.encoder_transport = capture.transport;
    capture.attach(vd);
  }
  child = spawn(adb, adbArgs.concat(prefix, ['shell', 'CLASSPATH=' + remoteJar,
    'app_process', '/', 'com.genymobile.scrcpy.Server', '3.3.3', 'scid=' + scid,
    'tunnel_forward=true',
    ...(controlOnly
      ? ['video=false', 'audio=false', 'control=true', 'send_device_meta=false',
         'send_dummy_byte=true', 'send_codec_meta=false', 'send_frame_meta=false']
      : ['audio=' + audioEnabled, 'audio_codec=opus', 'video_codec=h264',
         'max_fps=' + maxFps, 'video_bit_rate=' + bitRate, 'video_codec_options=i-frame-interval=2',
         ...(maxSize ? ['max_size=' + maxSize] : []),
         ...(capture ? ['video=false','send_device_meta=false'] : ['send_device_meta=true']),
         'send_dummy_byte=true', 'send_codec_meta=true', 'send_frame_meta=true'])]),
    { env, stdio: 'ignore' });
  child.once('error', fail);
  child.once('exit', () => fail(new Error('Scrcpy exited')));
  function connect(video = false) {
    return new Promise((resolve, reject) => {
      const s = net.connect({ host: '127.0.0.1', port });
      sockets.add(s);
      s.setTimeout(3000, () => s.destroy(new Error('Scrcpy handshake timed out')));
      s.once('error', reject);
      s.once('close', () => { sockets.delete(s); reject(new Error('Channel closed')); });
      s.once('connect', () => {
        s.pause();
        if (!video) return resolve(s);
        s.once('data', b => {
          s.pause();
          if (b[0] !== 0) return s.destroy(new Error('Unexpected scrcpy dummy byte'));
          s.initial = b.subarray(1);
          resolve(s);
        });
        s.resume();
      });
    });
  }
  if (controlOnly) {
    let touch;
    for (let attempt = 0; attempt < 60; attempt++) {
      signal.throwIfAborted();
      try {
        touch = await connect(true);
        break;
      } catch (e) {
        if (attempt === 59) throw e;
        await new Promise(r => setTimeout(r, 100));
      }
    }
    signal.throwIfAborted();
    if (touch.destroyed) throw new Error('Scrcpy closed during handshake');
    touch.on('close', () => fail(new Error('Control closed')));
    touch.setTimeout(0);
    touch.on('data', b => { if (!signal.aborted) for (const ws of tc.clients) send(ws, b); });
    touch.resume();
    session.touch = touch;
    for (const { ws, data } of session.pending) if (tc.clients.has(ws)) session.touch.write(data);
    session.pending = [];
    session.pendingBytes = 0;
    status.encoder = 'control_only';
    status.encoder_transport = 'control_only';
    clearTimeout(deadline);
    save();
    return;
  }
  let video;
  const attempts = settings.hardware ? 90 : 60;
  for (let attempt = 0; attempt < attempts; attempt++) {
    signal.throwIfAborted();
    try {
      video = await connect(true);
      break;
    } catch (e) {
      if (attempt === attempts - 1) throw e;
      await new Promise(r => setTimeout(r, 100));
    }
  }
  signal.throwIfAborted();
  const audio = audioEnabled ? (capture ? video : await connect()) : null;
  signal.throwIfAborted();
  const touch = capture && !audio ? video : await connect();
  signal.throwIfAborted();
  if (video.destroyed || touch.destroyed) throw new Error('Scrcpy closed during handshake');
  const ad = new ScrcpyDemux(4, m => metadata(ac, m), (packet, config) => {
    if (config) ac.config = packet; else status.audio_packets++;
    for (const ws of ac.clients) send(ws, packet);
  });
  function startReader(socket, demux) {
    socket.setTimeout(0);
    socket.on('data', b => {
      if (signal.aborted) return;
      try { demux.push(b); } catch (error) { fail(error); }
    });
    socket.resume();
  }
  if (!capture) video.on('close', () => fail(new Error('Video closed')));
  touch.on('close', () => fail(new Error('Control closed')));
  touch.setTimeout(0);
  touch.on('data', b => { if (!signal.aborted) for (const ws of tc.clients) send(ws, b); });
  touch.resume();
  session.touch = !capture ? touch : {
    get writableLength() { return touch.writableLength; },
    write(data) {
      const projected = mapControl(data, capture.screen);
      if (projected) {
        touch.write(projected);
        if (data[0] <= 4) capture.wake();
      }
    }
  };
  for (const { ws, data } of session.pending) if (tc.clients.has(ws)) session.touch.write(data);
  session.pending = [];
  session.pendingBytes = 0;
  if (audio) {
    audio.on('close', () => {
      if (signal.aborted) return;
      status.audio_stream_ended = true;
      for (const ws of ac.clients) ws.close(1000, 'Android audio unavailable');
      save();
    });
    if (audio.initial?.length) ad.push(audio.initial);
    startReader(audio, ad);
  }
  if (capture) {
    clearTimeout(deadline);
  } else {
    status.encoder = 'android';
    status.encoder_transport = 'android';
    if (video.initial.length) vd.push(video.initial);
    startReader(video, vd);
  }
}

module.exports = { ScrcpyDemux, runtimePaths, demandRelay, runFull };
if (require.main === module) main().catch(e => { console.error(e); process.exitCode = 1; });
