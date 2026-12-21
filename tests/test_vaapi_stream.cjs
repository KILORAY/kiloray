'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { VaapiMux, ffmpegArgs } = require('../server/vaapi-stream.cjs')
const { ScrcpyDemux } = require('../server/stream-relay.cjs')

const header = Buffer.from('464c5601010000000900000000', 'hex')
const sps = Buffer.from('6764001facd940780227e5c044000003000400000300f03c60c658', 'hex')
const pps = Buffer.from('68ebe3cb22c0', 'hex')
const key = Buffer.from('6588840017', 'hex')
const delta = Buffer.from('419a20', 'hex')
const sei = Buffer.from('0601010280', 'hex')
const start = Buffer.from([0, 0, 0, 1])
const concat = (...parts) => Buffer.concat(parts)
function tag(kind, body, dts = 0) {
  const tag = Buffer.alloc(11 + body.length + 4)
  tag[0] = kind
  tag.writeUIntBE(body.length, 1, 3)
  tag.writeUIntBE(dts & 0xffffff, 4, 3)
  tag[7] = dts >>> 24
  body.copy(tag, 11)
  tag.writeUInt32BE(body.length + 11, tag.length - 4)
  return tag
}
function prefixed(size, data) {
  const prefix = Buffer.alloc(size)
  prefix.writeUIntBE(data.length, 0, size)
  return concat(prefix, data)
}
function config(n = 4, extension = Buffer.alloc(0)) {
  const record = Buffer.from([0x17, 0, 0, 0, 0, 1, 100, 0, 31, 0xfc | (n - 1), 0xe1])
  return tag(9, concat(record, prefixed(2, sps), Buffer.from([1]), prefixed(2, pps), extension))
}
function frame(type, dts, cts, size, ...nals) {
  const envelope = Buffer.from([type, 1, 0, 0, 0])
  envelope.writeIntBE(cts, 2, 3)
  return tag(9, concat(envelope, ...nals.map(n => prefixed(size, n))), dts)
}
function mux() { return new VaapiMux(480, 854) }
function checkPacket(packet, expected, flags = 0, pts = 0) {
  assert.equal(packet[0] & 0xc0, flags)
  assert.equal(packet.readBigUInt64BE() & ((1n << 62n) - 1n), BigInt(pts))
  assert.equal(packet.readUInt32BE(8), expected.length)
  assert.deepEqual(packet.subarray(12), expected)
}

for (const n of [1, 2, 4]) {
  test('FLV to ScrcpyDemux preserves fragmented metadata, SPS, PPS, multi-NAL frames and signed CTS, length=' + n, () => {
    const data = concat(header, tag(18, Buffer.from('onMetaData')), config(n, Buffer.from([253, 248, 248, 0])),
      frame(0x17, 40, -7, n, sei, key), frame(0x27, 65, 2, n, delta), tag(9, Buffer.from([0x17, 2, 0, 0, 0])))
    const expected = mux().push(data)
    assert.equal(expected.length, 4)
    const [meta, cfg, first, second] = expected
    assert.equal(meta.length, 76)
    assert.equal(meta.toString('ascii', 64, 68), 'h264')
    assert.equal(meta.readUInt32BE(68), 480)
    assert.equal(meta.readUInt32BE(72), 854)
    checkPacket(cfg, concat(start, sps, start, pps), 0x80)
    checkPacket(first, concat(start, sei, start, key), 0x40, 33000)
    checkPacket(second, concat(start, delta), 0, 67000)
    for (const stride of [1, 3, 7, 11, 17, 71, 129]) {
      const m = mux()
      const seen = [], flags = []
      const demux = new ScrcpyDemux(76, b => seen.push(b), (b, config, key) => {
        flags.push([config, key])
        seen.push(b)
      })
      assert.deepEqual(m.push(Buffer.alloc(0)), [])
      for (let i = 0; i < data.length; i += stride) {
        for (const packet of m.push(data.subarray(i, i + stride))) demux.push(packet)
      }
      assert.deepEqual(seen, expected)
      assert.deepEqual(flags, [[true, false], [false, true], [false, false]])
    }
  })
}

test('repeated configuration updates NAL length without repeating metadata; FLV milliseconds wrap', () => {
  const m = mux()
  assert.deepEqual(m.push(header), [])
  assert.equal(m.push(config(4)).length, 2)
  const [first] = m.push(frame(0x17, 0xfffffff0, 0, 4, key))
  checkPacket(first, concat(start, key), 0x40, 0xfffffff0 * 1000)
  const [cfg, second] = m.push(concat(config(2), frame(0x27, 10, 0, 2, delta)))
  checkPacket(cfg, concat(start, sps, start, pps), 0x80)
  checkPacket(second, concat(start, delta), 0, 0x10000000a * 1000)
})

test('large fragmented FLV frame is converted in place with one bounded allocation', () => {
  const m = mux()
  const big = Buffer.alloc(1024 * 1024, 0x11)
  big[0] = 0x65
  const data = frame(0x17, 0, 0, 4, big)
  m.push(concat(header, config()))
  assert.deepEqual(m.push(data.subarray(0, 11)), [])
  const buffer = m.storage.buffer
  let output = []
  for (let i = 11; i < data.length; i += 257) output = m.push(data.subarray(i, i + 257))
  assert.equal(output.length, 1)
  assert.equal(output[0].buffer, buffer)
  assert.equal(m.storage, null)
  data.fill(0)
  m.push(frame(0x27, 33, 0, 4, delta))
  checkPacket(output[0], concat(start, big), 0x40)
})

test('rejects oversized, corrupt, unsupported or incomplete AVC records without yielding corrupt packets', () => {
  const oversized = Buffer.alloc(11)
  oversized[0] = 9
  oversized.writeUIntBE(4 * 1024 * 1024 + 6, 1, 3)
  const badTrailer = config()
  badTrailer.writeUInt32BE(0, badTrailer.length - 4)
  const badSps = config()
  badSps.writeUInt16BE(65535, 22)
  const emptyPps = tag(9, concat(Buffer.from([0x17, 0, 0, 0, 0, 1, 100, 0, 31, 255, 225]), prefixed(2, sps), Buffer.from([0])))
  const badNal = frame(0x17, 0, 0, 4, key)
  badNal.writeUInt32BE(0xffffffff, 16)
  for (const bytes of [
    Buffer.alloc(9), concat(header, oversized), concat(header, badTrailer),
    concat(header, badSps), concat(header, emptyPps), concat(header, config(3)),
    concat(header, config(4, Buffer.from([1]))), concat(header, tag(9, Buffer.alloc(5))),
    concat(header, frame(0x17, 0, 0, 4, key)), concat(header, config(), badNal),
    concat(header, config(), frame(0x17, 10, -20, 4, key)),
    concat(header, config(), frame(0x17, 0, 0, 4, Buffer.alloc(0))),
    concat(header, config(), frame(0x17, 0, 0, 4, ...Array(4097).fill(delta)))
  ]) assert.throws(() => mux().push(bytes), /FLV|AVC/)
  assert.throws(() => mux().push(Buffer.alloc(8 * 1024 * 1024 + 1)), /chunk/)
})

const settings = { device: '/dev/dri/renderD129', width: 480, height: 854, maxFps: 30, bitRate: 2097152 }
test('FFmpeg stdin and stdout, VAAPI conversion, latency and thread budget are explicit', () => {
  for (const vpp of [false, true]) {
    const args = ffmpegArgs({ ...settings, vpp })
    const value = key => args[args.indexOf(key) + 1]
    assert.equal(value('-vaapi_device'), settings.device)
    assert.equal(value('-pixel_format'), 'rgba')
    assert.equal(value('-video_size'), '480x854')
    assert.equal(value('-framerate'), '30')
    assert.equal(value('-i'), 'pipe:0')
    assert.equal(value('-c:v'), 'h264_vaapi')
    assert.equal(value('-bf'), '0')
    assert.equal(value('-g'), '60')
    assert.equal(value('-b:v'), '2097152')
    assert.ok(args.includes('-an'))
    assert.equal(value('-filter_threads'), '1')
    assert.deepEqual(args.flatMap((s, i) => s === '-threads' ? [args[i+1]] : []), ['1', '1'])
    assert.equal(value('-flush_packets'), '1')
    assert.equal(value('-vf'), vpp ? 'hwupload,scale_vaapi=format=nv12' : 'format=nv12,hwupload')
    assert.deepEqual(args.slice(-3), ['-f', 'flv', 'pipe:1'])
  }
})

test('only trusted render node names and bounded encoder settings become arguments', () => {
  for (const device of ['/dev/dri/renderD128', '/dev/dri/renderD191'])
    assert.ok(ffmpegArgs({ ...settings, device }).includes(device))
  for (const device of ['/dev/dri/card0', '/dev/dri/renderD127', '/dev/dri/renderD192', '../dev/dri/renderD128',
    '/dev/dri/renderD128/../x', '/dev/dri/renderD128\n', 'renderD128', 'http://host', null, [settings.device]])
    assert.throws(() => ffmpegArgs({ ...settings, device }), /render node/)
  for (const patch of [{width:0},{height:855},{width:'480'},{width:4098},{maxFps:0},{maxFps:121},
    {bitRate:NaN},{bitRate:63999},{bitRate:50000001},{vpp:'false'}])
    assert.throws(() => ffmpegArgs({ ...settings, ...patch }), /VAAPI/)
})
