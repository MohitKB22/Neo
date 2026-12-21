/**
 * Microphone capture and speech playback for the voice agent.
 *
 * Capture: the microphone stays open only while a voice session runs. Stopping
 * a session stops every track and closes the audio context, so the operating
 * system's microphone indicator goes out with it.
 *
 * Playback: 16-bit PCM chunks from the backend are queued back to back. `flush`
 * drops everything queued at once, which is what barge-in needs: the moment the
 * person talks over Neo, Neo goes quiet.
 */

export interface MicCapture {
  /** Turn the microphone tracks off or on without closing them. */
  setMuted: (muted: boolean) => void;
  stop: () => void;
}

export class MicUnavailableError extends Error {
  constructor(
    message: string,
    readonly denied: boolean,
  ) {
    super(message);
  }
}

export async function startMicCapture(
  onFrame: (pcm: ArrayBuffer, level: number) => void,
): Promise<MicCapture> {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    throw new MicUnavailableError('This window cannot use a microphone.', false);
  }
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
  } catch (caught) {
    const denied = (caught as DOMException)?.name === 'NotAllowedError';
    throw new MicUnavailableError(
      denied
        ? 'Microphone access was denied. Allow it for Neo in your system settings.'
        : 'No microphone is available.',
      denied,
    );
  }

  const context = new AudioContext();
  const stopTracks = () => stream.getTracks().forEach((track) => track.stop());
  try {
    await context.audioWorklet.addModule('/audio/mic-worklet.js');
  } catch {
    stopTracks();
    void context.close().catch(() => undefined);
    throw new MicUnavailableError('The audio engine could not start.', false);
  }
  const source = context.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(context, 'privia-mic');
  // Some engines only run a node that ends at the speakers; a muted gain keeps
  // it running without playing the microphone back.
  const sink = context.createGain();
  sink.gain.value = 0;
  source.connect(node);
  node.connect(sink);
  sink.connect(context.destination);
  node.port.onmessage = (event: MessageEvent<{ pcm: ArrayBuffer; level: number }>) => {
    onFrame(event.data.pcm, event.data.level);
  };

  let stopped = false;
  return {
    setMuted(muted) {
      stream.getAudioTracks().forEach((track) => {
        track.enabled = !muted;
      });
    },
    stop() {
      if (stopped) return;
      stopped = true;
      node.port.onmessage = null;
      try {
        source.disconnect();
        node.disconnect();
        sink.disconnect();
      } catch {
        // already disconnected
      }
      stopTracks();
      void context.close().catch(() => undefined);
    },
  };
}

/** Queues 16-bit PCM for gap-free playback. */
export class PcmPlayer {
  private context: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private next = 0;
  private readonly sources = new Set<AudioBufferSourceNode>();
  private levels: Uint8Array<ArrayBuffer> | null = null;
  sampleRate = 24000;

  constructor(private readonly onIdle: () => void = () => undefined) {}

  private ensure(): AudioContext {
    if (!this.context) {
      this.context = new AudioContext();
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 256;
      this.analyser.connect(this.context.destination);
      this.levels = new Uint8Array(this.analyser.frequencyBinCount);
    }
    return this.context;
  }

  get playing(): boolean {
    return this.sources.size > 0;
  }

  play(chunk: ArrayBuffer): void {
    if (chunk.byteLength < 2) return;
    const context = this.ensure();
    if (context.state === 'suspended') void context.resume().catch(() => undefined);
    const samples = new Int16Array(chunk, 0, Math.floor(chunk.byteLength / 2));
    const buffer = context.createBuffer(1, samples.length, this.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i += 1) data[i] = samples[i]! / 32768;
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.analyser ?? context.destination);
    const start = Math.max(context.currentTime + 0.04, this.next);
    source.start(start);
    this.next = start + buffer.duration;
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      if (this.sources.size === 0) this.onIdle();
    };
  }

  /** Stop talking now: drop everything queued. */
  flush(): void {
    for (const source of this.sources) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // not started yet
      }
    }
    const had = this.sources.size > 0;
    this.sources.clear();
    this.next = 0;
    if (had) this.onIdle();
  }

  /** 0..1, how loud the speech playing right now is. */
  level(): number {
    if (!this.analyser || !this.levels || !this.playing) return 0;
    this.analyser.getByteTimeDomainData(this.levels);
    let peak = 0;
    for (const value of this.levels) peak = Math.max(peak, Math.abs(value - 128) / 128);
    return peak;
  }

  close(): void {
    this.flush();
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.analyser = null;
  }
}
