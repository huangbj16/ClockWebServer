/**
 * wav-encoder.js
 * Client-side PCM → WAV encoder + resampler.  No dependencies, no build step.
 *
 * ── Change this to match your ESP32 audiomixer.Mixer(sample_rate=...) ────────
 *    Common CircuitPython values: 8000 | 11025 | 16000 | 22050 | 44100
 */
const TARGET_SAMPLE_RATE = 22050;

/**
 * resample(samples, fromRate, toRate)
 *   Linear-interpolation resampler.  Good enough for voice/audio on MCUs.
 *   samples  – Float32Array  source PCM
 *   fromRate – number        original sample rate
 *   toRate   – number        desired sample rate
 *   returns    Float32Array  resampled PCM
 */
function resample(samples, fromRate, toRate) {
  if (fromRate === toRate) return samples;
  const ratio  = fromRate / toRate;
  const length = Math.round(samples.length / ratio);
  const out    = new Float32Array(length);
  for (let i = 0; i < length; i++) {
    const pos  = i * ratio;
    const idx  = Math.floor(pos);
    const frac = pos - idx;
    const a    = idx     < samples.length ? samples[idx]     : 0;
    const b    = idx + 1 < samples.length ? samples[idx + 1] : 0;
    out[i]     = a + frac * (b - a);
  }
  return out;
}

/**
 * encodeWAV(samples, sampleRate)
 *   samples    – Float32Array  mono PCM, values in [-1, 1]
 *   sampleRate – number        e.g. 22050  (should equal TARGET_SAMPLE_RATE)
 *   returns      Blob          MIME type audio/wav
 */
function encodeWAV(samples, sampleRate) {
  const numChannels  = 1;
  const bitsPerSample = 16;
  const byteRate     = sampleRate * numChannels * bitsPerSample / 8;
  const blockAlign   = numChannels * bitsPerSample / 8;
  const dataSize     = samples.length * 2; // Int16 = 2 bytes
  const buffer       = new ArrayBuffer(44 + dataSize);
  const v            = new DataView(buffer);

  // ── RIFF chunk ────────────────────────────────────────────────────────────
  _str(v, 0,  'RIFF');
  v.setUint32(4,  36 + dataSize, true);   // file size − 8
  _str(v, 8,  'WAVE');

  // ── fmt  chunk ────────────────────────────────────────────────────────────
  _str(v, 12, 'fmt ');
  v.setUint32(16, 16, true);              // sub-chunk size (PCM = 16)
  v.setUint16(20,  1, true);              // audio format  (1 = PCM)
  v.setUint16(22, numChannels,   true);
  v.setUint32(24, sampleRate,    true);
  v.setUint32(28, byteRate,      true);
  v.setUint16(32, blockAlign,    true);
  v.setUint16(34, bitsPerSample, true);

  // ── data chunk ────────────────────────────────────────────────────────────
  _str(v, 36, 'data');
  v.setUint32(40, dataSize, true);

  // Float32 → Int16 PCM
  let offset = 44;
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(offset, s < 0 ? s * 32768 : s * 32767, true);
    offset += 2;
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

function _str(view, offset, str) {
  for (let i = 0; i < str.length; i++) {
    view.setUint8(offset + i, str.charCodeAt(i));
  }
}
