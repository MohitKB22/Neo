/*
 * Neo microphone capture, run on the audio thread.
 *
 * Takes the microphone at whatever rate the system runs (usually 44.1 or 48 kHz),
 * averages it down to 16 kHz mono, converts to 16-bit PCM and posts 20 ms frames
 * (640 bytes) to the page, with the peak level of each frame for the meter.
 * Averaging is a crude low-pass filter, which is enough for speech.
 *
 * Served from the app's own origin, so the strict content security policy
 * (script-src 'self') still applies to it.
 */

const TARGET_RATE = 16000;
const FRAME_SAMPLES = 320;

class PriviaMicCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = Math.max(1, sampleRate / TARGET_RATE);
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.peak = 0;
    this.frame = new Int16Array(FRAME_SAMPLES);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i += 1) {
      const sample = channel[i];
      this.sum += sample;
      this.count += 1;
      const magnitude = sample < 0 ? -sample : sample;
      if (magnitude > this.peak) this.peak = magnitude;
      this.phase += 1;
      if (this.phase < this.ratio) continue;
      this.phase -= this.ratio;
      const value = Math.max(-1, Math.min(1, this.sum / this.count));
      this.sum = 0;
      this.count = 0;
      this.frame[this.filled] = value < 0 ? value * 0x8000 : value * 0x7fff;
      this.filled += 1;
      if (this.filled === FRAME_SAMPLES) {
        const buffer = this.frame.buffer;
        this.port.postMessage({ pcm: buffer, level: this.peak }, [buffer]);
        this.frame = new Int16Array(FRAME_SAMPLES);
        this.filled = 0;
        this.peak = 0;
      }
    }
    return true;
  }
}

registerProcessor('privia-mic', PriviaMicCapture);
