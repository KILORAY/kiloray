'use strict'

// One desktop scrcpy packet is a complete access unit. FLV preserves access
// unit boundaries and timestamps across arbitrary FFmpeg stdout fragments.
const MAX_PACKET = 4 * 1024 * 1024
const MAX_NALS = 4096
const CONFIG = 0x80000000
const KEY = 0x40000000
const WRAP = 0x100000000

function dimensions(width, height) {
  if (![width, height].every(n => Number.isInteger(n) && n >= 2 && n <= 4096 && n % 2 === 0))
    throw Error('VAAPI requires even dimensions between 2 and 4096')
}

// Pass these arguments to spawn('ffmpeg', args) with shell disabled. Never
// accept a caller-supplied filter, codec, URL or arbitrary filesystem path.
function ffmpegArgs({ device, width, height, maxFps, bitRate, vpp = false }) {
  dimensions(width, height)
  if (typeof device !== 'string' || !/^\/dev\/dri\/renderD(?:12[89]|1[3-8]\d|19[01])$/.test(device))
    throw Error('Invalid VAAPI render node')
  if (!Number.isInteger(maxFps) || maxFps < 1 || maxFps > 120 ||
      !Number.isInteger(bitRate) || bitRate < 64000 || bitRate > 50000000 || typeof vpp !== 'boolean')
    throw Error('Invalid VAAPI encoding parameters')
  // Older drivers do not all accept RGBA upload. Only opt into hardware
  // color conversion after testing the requested render node.
  return [
    '-nostdin', '-hide_banner', '-loglevel', 'error', '-vaapi_device', device,
    '-filter_threads', '1', '-filter_complex_threads', '1',
    '-f', 'rawvideo', '-threads', '1', '-pixel_format', 'rgba', '-video_size', width + 'x' + height,
    '-framerate', String(maxFps), '-i', 'pipe:0', '-map', '0:v:0', '-an', '-sn', '-dn',
    '-vf', vpp ? 'hwupload,scale_vaapi=format=nv12' : 'format=nv12,hwupload',
    '-c:v', 'h264_vaapi', '-threads', '1', '-async_depth', '1', '-flags', '+low_delay',
    '-bf', '0', '-g', String(2 * maxFps), '-b:v', String(bitRate),
    '-flush_packets', '1', '-flvflags', 'no_duration_filesize', '-f', 'flv', 'pipe:1'
  ]
}

function packetHeader(buffer, flags, pts = 0) {
  if (!Number.isSafeInteger(pts) || pts < 0) throw Error('Invalid AVC timestamp')
  buffer.writeUInt32BE(flags + Math.floor(pts / WRAP), 0)
  buffer.writeUInt32BE(pts % WRAP, 4)
  buffer.writeUInt32BE(buffer.length - 12, 8)
  return buffer
}

function parameterSets(avcc) {
  if (avcc.length < 7 || avcc[0] !== 1) throw Error('Invalid AVC configuration')
  const lengthSize = (avcc[4] & 3) + 1
  if (lengthSize === 3) throw Error('Invalid AVC length size')
  let pos = 6, bytes = 0
  const sets = []
  function read(count, kind) {
    if (!count && kind !== 13) throw Error('Missing AVC parameter sets')
    for (let i = 0; i < count; i++) {
      if (pos + 2 > avcc.length) throw Error('Truncated AVC parameter set')
      const length = avcc.readUInt16BE(pos)
      pos += 2
      if (!length || pos + length > avcc.length || (avcc[pos] & 0x9f) !== kind)
        throw Error('Invalid AVC parameter set')
      bytes += 4 + length
      if (bytes > MAX_PACKET) throw Error('Oversized AVC configuration')
      sets.push(avcc.subarray(pos, pos + length))
      pos += length
    }
  }
  read(avcc[5] & 31, 7)
  read(avcc[pos++], 8)
  // AVC high profile records may also carry chroma format, bit depths
  // and a further list of sequence parameter set extensions.
  if (pos < avcc.length) {
    if (pos + 4 > avcc.length) throw Error('Truncated AVC configuration extension')
    pos += 3
    read(avcc[pos++], 13)
  }
  if (pos !== avcc.length) throw Error('Trailing AVC configuration data')
  const packet = Buffer.allocUnsafe(12 + bytes)
  let offset = 12
  for (const set of sets) {
    packet.writeUInt32BE(1, offset)
    set.copy(packet, offset + 4)
    offset += 4 + set.length
  }
  return { lengthSize, config: packetHeader(packet, CONFIG) }
}

// The usual FFmpeg path uses 4-byte NAL lengths. Replace them in the already
// assembled packet. Only short length fields require an additional allocation.
function annexB(packet, lengthSize) {
  let count = 0, pos = 12, idr = false
  while (pos < packet.length) {
    if (pos + lengthSize > packet.length || ++count > MAX_NALS) throw Error('Invalid AVC NAL list')
    const size = packet.readUIntBE(pos, lengthSize)
    const begin = pos + lengthSize
    if (!size || begin + size > packet.length || (packet[begin] & 0x80)) throw Error('Invalid AVC NAL size')
    if ((packet[begin] & 31) === 5) idr = true
    if (lengthSize === 4) packet.writeUInt32BE(1, pos)
    pos = begin + size
  }
  if (!count) throw Error('Empty AVC frame')
  if (lengthSize === 4) return { packet, idr }
  const bytes = packet.length - 12 + count * (4 - lengthSize)
  if (bytes > MAX_PACKET) throw Error('Oversized Annex B frame')
  const result = Buffer.allocUnsafe(12 + bytes)
  for (let src = 12, dst = 12; src < packet.length;) {
    const size = packet.readUIntBE(src, lengthSize)
    src += lengthSize
    result.writeUInt32BE(1, dst)
    packet.copy(result, dst + 4, src, src + size)
    dst += size + 4
    src += size
  }
  return { packet: result, idr }
}

class VaapiMux {
  constructor(width, height) {
    dimensions(width, height)
    this.width = width
    this.height = height
    this.lengthSize = 0
    this.offset = 0
    this.lastDts = 0
    this.epoch = 0
    this.block = Buffer.allocUnsafe(9)
    this.tag = Buffer.allocUnsafe(11)
    this.stage = 'header'
  }

  push(chunk) {
    if (!Buffer.isBuffer(chunk) || chunk.length > 2 * MAX_PACKET) throw Error('Invalid FFmpeg chunk')
    const output = []
    for (let start = 0; start < chunk.length;) {
      const copied = chunk.copy(this.block, this.offset, start)
      start += copied
      this.offset += copied
      if (this.offset !== this.block.length) break
      this.offset = 0
      if (output.length >= 4096) throw Error('Excessive FLV packet count')
      this.consume(output)
    }
    return output
  }

  consume(output) {
    const b = this.block
    if (this.stage === 'header') {
      const size = b.readUInt32BE(5)
      if (b.readUInt32BE(0) !== 0x464c5601 || ![1, 5].includes(b[4]) || size < 9 || size > 4096)
        throw Error('Invalid FLV video header')
      this.block = Buffer.allocUnsafe(size - 9 + 4)
      this.stage = 'previous'
    } else if (this.stage === 'previous') {
      if (b.readUInt32BE(b.length - 4)) throw Error('Invalid initial FLV tag size')
      this.block = this.tag
      this.stage = 'tag'
    } else if (this.stage === 'tag') {
      const size = b.readUIntBE(1, 3)
      if (![8, 9, 18].includes(b[0]) || b.readUIntBE(8, 3) || size > MAX_PACKET + 5)
        throw Error('Invalid FLV tag')
      // 7 bytes of headroom + the 5 AVC prefix bytes become the scrcpy
      // header. The trailing PreviousTagSize never enters a video packet.
      this.storage = Buffer.allocUnsafe(7 + size + 4)
      this.block = this.storage.subarray(7)
      this.stage = 'data'
    } else {
      const size = b.length - 4
      if (b.readUInt32BE(size) !== 11 + size) throw Error('FLV tag size mismatch')
      if (this.tag[0] === 9) this.video(b.subarray(0, size), output)
      this.storage = null
      this.block = this.tag
      this.stage = 'tag'
    }
  }

  video(data, output) {
    if (data.length < 5 || (data[0] & 15) !== 7) throw Error('Expected FLV AVC video')
    if (data[1] === 2 && data.length === 5) return // AVC end of sequence
    if (data[1] === 0) {
      const { lengthSize, config } = parameterSets(data.subarray(5))
      if (!this.lengthSize) {
        const meta = Buffer.alloc(76)
        meta.write('KILORAY')
        meta.write('h264', 64)
        meta.writeUInt32BE(this.width, 68)
        meta.writeUInt32BE(this.height, 72)
        output.push(meta)
      }
      this.lengthSize = lengthSize
      output.push(config)
      return
    }
    if (data[1] !== 1 || !this.lengthSize) throw Error('Expected AVC configuration before frames')
    const dts = this.tag[7] * 0x1000000 + this.tag.readUIntBE(4, 3)
    if (this.lastDts - dts > WRAP / 2) this.epoch += WRAP
    this.lastDts = dts
    const pts = (this.epoch + dts + data.readIntBE(2, 3)) * 1000
    const frameType = data[0] >> 4
    if (frameType !== 1 && frameType !== 2) throw Error('Invalid FLV frame type')
    const { packet, idr } = annexB(this.storage.subarray(0, -4), this.lengthSize)
    output.push(packetHeader(packet, idr || frameType === 1 ? KEY : 0, pts))
  }
}

module.exports = { VaapiMux, ffmpegArgs }
