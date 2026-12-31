/**
 * Re-encode a recorded clip as 16 kHz mono 16-bit PCM WAV, in the browser.
 *
 * A browser's recorder produces WebM/Opus, and the Tekyerema language service
 * reads audio with libsndfile, which cannot open WebM. WAV is what every speech
 * service accepts, and 16 kHz mono is what the recognisers resample to anyway,
 * so a 20 second answer stays well under 1 MB.
 *
 * Returns `converted: false` and the original blob if the browser cannot
 * decode the recording.
 */
const TARGET_RATE = 16000

export function encodeWav(samples, sampleRate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const writeText = (offset, text) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i))
  }
  writeText(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  writeText(8, 'WAVE')
  writeText(12, 'fmt ')
  view.setUint32(16, 16, true) // size of the format block
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true) // bytes per second
  view.setUint16(32, 2, true) // bytes per sample frame
  view.setUint16(34, 16, true) // bits per sample
  writeText(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i += 1) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true)
  }
  return new Blob([buffer], { type: 'audio/wav' })
}

export async function blobToWav(blob) {
  try {
    const Ctor = window.AudioContext || window.webkitAudioContext
    if (!Ctor) return { blob, converted: false }
    const ctx = new Ctor()
    const decoded = await ctx.decodeAudioData(await blob.arrayBuffer())
    ctx.close().catch(() => {})

    // Rendering through an offline context at the target rate resamples and
    // mixes every channel down to mono in one step.
    const frames = Math.max(1, Math.ceil(decoded.duration * TARGET_RATE))
    const offline = new OfflineAudioContext(1, frames, TARGET_RATE)
    const source = offline.createBufferSource()
    source.buffer = decoded
    source.connect(offline.destination)
    source.start()
    const rendered = await offline.startRendering()
    return { blob: encodeWav(rendered.getChannelData(0), TARGET_RATE), converted: true }
  } catch {
    return { blob, converted: false }
  }
}
