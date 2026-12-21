import { BufferTarget, EncodedPacket, EncodedVideoPacketSource, Mp4OutputFormat, Output } from 'mediabunny'
import type { VideoSample } from './scrcpyStream'

// Repackage the encoded H.264 NAL units, including the keyframe's SPS/PPS.
// The desktop never decodes or recompresses recording frames.
export async function exportRecording(samples: VideoSample[], width: number, height: number, holdSeconds: number) {
  if (samples[0]?.key !== true) throw new Error('未收到可录制的关键帧')
  const target = new BufferTarget()
  const output = new Output({ format: new Mp4OutputFormat({ fastStart: false }), target })
  const video = new EncodedVideoPacketSource('avc')
  output.addVideoTrack(video)
  await output.start()
  const times: number[] = []
  for (const sample of samples) {
    const seconds = (sample.timestamp - samples[0].timestamp) / 1000000
    times.push(times.length ? Math.max(seconds, times[times.length - 1] + .001) : 0)
  }
  for (const [index, frame] of samples.entries()) {
    const duration = index + 1 < samples.length ? times[index + 1] - times[index] : Math.max(.033, holdSeconds)
    const packet = new EncodedPacket(frame.data, frame.key ? 'key' : 'delta', times[index], duration)
    const meta = index ? undefined : {
      decoderConfig: { codec: frame.codec, codedWidth: width, codedHeight: height }
    }
    await video.add(packet, meta)
  }
  video.close()
  await output.finalize()
  if (!target.buffer) throw new Error('未生成 MP4')
  const bytes = new Uint8Array(target.buffer)
  const parts: string[] = []
  for (let i = 0; i < bytes.length; i += 24576) {
    parts.push(btoa(String.fromCharCode(...bytes.subarray(i, i + 24576))))
  }
  return parts.join('')
}
