'use strict'

// One small strip, no screen capture or per-frame IPC. Decode only the known
// test pattern. Reject uncertain colors, partial paints and a bad check field.
function readMarker(pixels, width) {
  if (width < 192 || pixels.length !== width * 3 * 4) return null
  let bits = ''
  for (let col = 0; col < 32; col++) {
    let white = 0, black = 0
    const x = Math.floor((col + .5) * width / 32)
    for (let y = 0; y < 3; y++) {
      for (let offset = -1; offset <= 1; offset++) {
        const p = 4 * (y * width + x + offset)
        if (pixels[p + 3] < 240) continue
        const low = Math.min(pixels[p], pixels[p+1], pixels[p+2])
        const high = Math.max(pixels[p], pixels[p+1], pixels[p+2])
        if (high - low > 40) continue
        if (low > 185) white++
        if (high < 70) black++
      }
    }
    if (Math.max(white, black) < 7) return null
    bits += white > black ? '1' : '0'
  }
  if (!bits.startsWith('110100101101') || !bits.endsWith('00101101')) return null
  const sequence = parseInt(bits.slice(12, 18), 2)
  return (sequence ^ parseInt(bits.slice(18, 24), 2)) === 63 ? sequence : null
}

// Only successful press -> expected marker pairs enter nearest-rank quantiles.
// Unsent attempts are not losses. An empty run has no meaningful loss rate.
function summarize({ samples, sent, timeouts }) {
  if (!Array.isArray(samples) || !samples.every(ms => Number.isFinite(ms) && ms >= 0) ||
      !Number.isInteger(sent) || !Number.isInteger(timeouts) || timeouts < 0 ||
      samples.length + timeouts > sent) throw Error('invalid_observations')
  const sorted = [...samples].sort((a, b) => a - b)
  const completed = sorted.length
  const rank = p => completed ? Number(sorted[Math.ceil(completed * p) - 1].toFixed(2)) : null
  return { sent, completed, lost: sent - completed, timeouts,
    lossRate: sent ? (sent - completed) / sent : null, p50Ms: rank(.5), p95Ms: rank(.95) }
}

function parseArgs(args) {
  const modes = ['--self-test', '--paired-live', '--local-live']
  const opts = { count: 30, timeoutMs: 2000 }
  const used = new Set()
  for (let i = 0; i < args.length; i++) {
    const key = args[i]
    if (used.has(key)) throw Error('duplicate_argument')
    used.add(key)
    if (modes.includes(key)) {
      if (opts.mode) throw Error('conflicting_modes')
      opts.mode = key.slice(2)
    } else if (key === '--device') opts.id = args[++i]
    else if (key === '--samples') opts.count = Number(args[++i])
    else if (key === '--timeout-ms') opts.timeoutMs = Number(args[++i])
    else if (key === '--drop-at') opts.dropAt = Number(args[++i])
    else throw Error('unknown_argument')
  }
  if (!opts.mode || (opts.mode === 'self-test' ? used.has('--device') : !/^KILO[A-F0-9]{20}$/.test(opts.id))) {
    throw Error('choose_self_test_or_explicit_device')
  }
  if (!Number.isInteger(opts.count) || opts.count < 1 || opts.count > 63 ||
      !Number.isInteger(opts.timeoutMs) || opts.timeoutMs < 100 || opts.timeoutMs > 10000) {
    throw Error('invalid_sample_or_timeout_range')
  }
  if (used.has('--drop-at') && (opts.mode !== 'self-test' || !Number.isInteger(opts.dropAt) ||
      opts.dropAt < 1 || opts.dropAt > opts.count)) throw Error('invalid_self_test_drop')
  return opts
}

function verifyTarget(data, identity) {
  const { db_id, created, state, stream_ready, relay_ready, tcp_port, tcp_audio_port, tcp_control_port } = data || {}
  if (db_id !== identity || !created || state !== 'running' || (stream_ready !== true && relay_ready !== true) ||
      !Number.isInteger(tcp_port) || tcp_port < 18200 || tcp_port > 49997 ||
      tcp_audio_port !== tcp_port + 1 || tcp_control_port !== tcp_port + 2) throw Error('invalid_device_or_relay')
  return { created, video: tcp_port, control: tcp_control_port }
}

module.exports = { readMarker, summarize, parseArgs, verifyTarget }
