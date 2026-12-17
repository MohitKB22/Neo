import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { VoiceAgentStatus } from '@/lib/types';

// -- fakes -------------------------------------------------------------------------

class FakeSocket {
  static OPEN = 1;
  static CLOSED = 3;
  readyState = 0;
  sent: (string | ArrayBuffer)[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string | ArrayBuffer }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }
  send(data: string | ArrayBuffer) {
    this.sent.push(data);
  }
  close() {
    this.closed = true;
    this.readyState = FakeSocket.CLOSED;
  }
  emit(event: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(event) });
  }
  json() {
    return this.sent.filter((m): m is string => typeof m === 'string').map((m) => JSON.parse(m));
  }
  audio() {
    return this.sent.filter((m) => typeof m !== 'string');
  }
}

const mic = {
  onFrame: null as null | ((pcm: ArrayBuffer, level: number) => void),
  stop: vi.fn(),
  setMuted: vi.fn(),
  fail: null as null | Error,
};
const player = {
  play: vi.fn(),
  flush: vi.fn(),
  close: vi.fn(),
  level: () => 0,
  sampleRate: 24000,
};
let socket: FakeSocket;
let sockets = 0;

vi.mock('@/lib/voiceAudio', () => {
  class MicUnavailableError extends Error {
    constructor(
      message: string,
      readonly denied: boolean,
    ) {
      super(message);
    }
  }
  return {
    MicUnavailableError,
    // Plain functions, not vi.fn: the shared setup restores mocks after each test.
    startMicCapture: async (onFrame: (pcm: ArrayBuffer, level: number) => void) => {
      if (mic.fail) throw mic.fail;
      mic.onFrame = onFrame;
      return {
        stop: (...a: unknown[]) => mic.stop(...a),
        setMuted: (m: boolean) => mic.setMuted(m),
      };
    },
    PcmPlayer: class {
      constructor() {
        return player;
      }
    },
  };
});

vi.mock('@/lib/connection', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/lib/connection')>();
  return {
    ...original,
    openVoiceSocket: async () => {
      sockets += 1;
      socket = new FakeSocket();
      return socket as unknown as WebSocket;
    },
  };
});

function status(
  patch: Partial<VoiceAgentStatus['gemini']> = {},
  mode: 'local' | 'gemini' = 'local',
) {
  return {
    preferences: {
      mode,
      live_model: 'gemini-3.1-flash-live-preview',
      live_voice: null,
      live_tools: false,
      live_web: true,
    },
    local: { available: true, detail: null, speech_output: true, speech_output_detail: null },
    gemini: {
      key_configured: false,
      cloud_processing: false,
      cloud_inference: false,
      allowed: false,
      reason: 'Add a Gemini API key in AI Model Hub to use Gemini Live.',
      default_model: 'gemini-3.1-flash-live-preview',
      free_tier_models: [
        'gemini-3.1-flash-live-preview',
        'gemini-2.5-flash-native-audio-preview-12-2025',
      ],
      voices: ['Puck', 'Kore'],
      notice: 'Gemini Live sends your voice to Google.',
      never_offered_tools: ['system.privacy'],
      ...patch,
    },
    active: false,
  } satisfies VoiceAgentStatus;
}

function serve(body: VoiceAgentStatus) {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockImplementation(() =>
        Promise.resolve(new Response(JSON.stringify(body), { status: 200 })),
      ),
  );
}

async function startLocal() {
  const { Voice } = await import('./Voice');
  const view = render(<Voice />);
  fireEvent.click(await screen.findByRole('button', { name: /start talking/i }));
  await waitFor(() => expect(socket).toBeDefined());
  act(() => socket.open());
  return view;
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('requestAnimationFrame', () => 1);
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
  mic.stop.mockReset();
  mic.setMuted.mockReset();
  mic.fail = null;
  mic.onFrame = null;
  player.play.mockReset();
  player.flush.mockReset();
  player.close.mockReset();
});

describe('Voice', () => {
  it('lists what Gemini Live needs before it can start', async () => {
    serve(status({}, 'gemini'));
    const { Voice } = await import('./Voice');
    render(<Voice />);
    expect(
      await screen.findByText(/Gemini key saved, Gemini chosen as cloud model/),
    ).toBeInTheDocument();
    expect(screen.getByText('Cloud processing turned on')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /start talking/i })).toBeDisabled();
    expect(screen.getByText(/aistudio\.google\.com\/apikey/)).toBeInTheDocument();
    expect(screen.getByText(/never in a chat/)).toBeInTheDocument();
  });

  it('streams audio only after the session is ready, and shows the conversation', async () => {
    serve(status());
    await startLocal();
    expect(socket.json()[0]).toEqual({ type: 'start', mode: 'local' });

    act(() => mic.onFrame?.(new ArrayBuffer(640), 0.2));
    expect(socket.audio()).toHaveLength(0);

    act(() => {
      socket.emit({
        type: 'ready',
        mode: 'local',
        session_id: 'ses_1',
        processing: 'on this device',
        speech_output: true,
      });
      socket.emit({ type: 'state', state: 'listening' });
    });
    expect(await screen.findByText('Listening')).toBeInTheDocument();
    act(() => mic.onFrame?.(new ArrayBuffer(640), 0.2));
    expect(socket.audio()).toHaveLength(1);

    act(() => {
      socket.emit({ type: 'transcript', role: 'user', text: 'What is on today?', final: true });
      socket.emit({ type: 'transcript', role: 'assistant', text: 'Two meetings.', final: true });
      socket.onmessage?.({ data: new ArrayBuffer(48) });
    });
    expect(screen.getByText('What is on today?')).toBeInTheDocument();
    expect(screen.getByText('Two meetings.')).toBeInTheDocument();
    expect(player.play).toHaveBeenCalledTimes(1);

    // Barge-in: the person talks over PRIVIA and the speaker goes quiet.
    act(() => socket.emit({ type: 'speech_started' }));
    expect(player.flush).toHaveBeenCalled();
  });

  it('joins Gemini’s partial transcripts into one line per turn', async () => {
    serve(status());
    await startLocal();
    act(() => {
      socket.emit({
        type: 'ready',
        mode: 'gemini',
        session_id: 's',
        processing: 'Google',
        speech_output: true,
      });
      socket.emit({ type: 'transcript', role: 'assistant', text: 'Good ', final: false });
      socket.emit({ type: 'transcript', role: 'assistant', text: 'morning.', final: false });
      socket.emit({ type: 'turn_complete' });
    });
    expect(screen.getByText('Good morning.')).toBeInTheDocument();
  });

  it('asks before acting and sends only the person’s decision', async () => {
    serve(status());
    await startLocal();
    act(() => {
      socket.emit({
        type: 'ready',
        mode: 'local',
        session_id: 's',
        processing: 'x',
        speech_output: true,
      });
      socket.emit({
        type: 'confirmation',
        confirmation: {
          id: 'cfm_1',
          run_id: 'run_1',
          tool_name: 'files.delete',
          title: 'Delete a file',
          summary: 'Delete old.txt',
          risk_level: 'critical',
          details: { Path: '/tmp/old.txt' },
          target: '/tmp/old.txt',
          destructive: false,
        },
      });
    });
    expect(await screen.findByText('Delete a file')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /don.t do it/i }));
    expect(socket.json().at(-1)).toEqual({
      type: 'confirm',
      confirmation_id: 'cfm_1',
      approve: false,
    });
  });

  it('releases the microphone when the session ends', async () => {
    serve(status());
    await startLocal();
    act(() =>
      socket.emit({
        type: 'ready',
        mode: 'local',
        session_id: 's',
        processing: 'x',
        speech_output: true,
      }),
    );
    fireEvent.click(await screen.findByRole('button', { name: /^end$/i }));
    expect(mic.stop).toHaveBeenCalled();
    expect(socket.closed).toBe(true);
    expect(socket.json().at(-1)).toEqual({ type: 'end' });
    expect(await screen.findByRole('button', { name: /start again/i })).toBeInTheDocument();
  });

  it('releases the microphone when the screen closes mid-conversation', async () => {
    serve(status());
    const view = await startLocal();
    act(() =>
      socket.emit({
        type: 'ready',
        mode: 'local',
        session_id: 's',
        processing: 'x',
        speech_output: true,
      }),
    );
    view.unmount();
    expect(mic.stop).toHaveBeenCalled();
    expect(socket.closed).toBe(true);
  });

  it('stops everything on a fatal error and says why', async () => {
    serve(status());
    await startLocal();
    act(() =>
      socket.emit({
        type: 'error',
        code: 'LIVE_QUOTA',
        message: 'Gemini Live’s limit for this key is reached.',
        recoverable: false,
      }),
    );
    expect(await screen.findByText('Gemini Live’s limit is reached')).toBeInTheDocument();
    expect(mic.stop).toHaveBeenCalled();
  });

  it('muting stops sending audio and tells the engine the turn ended', async () => {
    serve(status());
    await startLocal();
    act(() =>
      socket.emit({
        type: 'ready',
        mode: 'local',
        session_id: 's',
        processing: 'x',
        speech_output: true,
      }),
    );
    fireEvent.click(await screen.findByRole('button', { name: /mute/i }));
    expect(mic.setMuted).toHaveBeenCalledWith(true);
    expect(socket.json().at(-1)).toEqual({ type: 'audio_end' });
    act(() => mic.onFrame?.(new ArrayBuffer(640), 0.5));
    expect(socket.audio()).toHaveLength(0);
  });

  it('explains a denied microphone and opens no connection', async () => {
    serve(status());
    const { MicUnavailableError } = await import('@/lib/voiceAudio');
    mic.fail = new MicUnavailableError('Microphone access was denied.', true);
    const before = sockets;
    const { Voice } = await import('./Voice');
    render(<Voice />);
    fireEvent.click(await screen.findByRole('button', { name: /start talking/i }));
    expect(await screen.findByText('The microphone is not available')).toBeInTheDocument();
    expect(sockets).toBe(before);
  });
});
