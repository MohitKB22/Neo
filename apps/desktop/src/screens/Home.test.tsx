import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { appStore } from '@/lib/store';
import { DEFAULT_PREFERENCES, preferencesStore } from '@/lib/preferences';
import type { VoiceAgentStatus } from '@/lib/types';

class FakeSocket {
  static OPEN = 1;
  static CLOSED = 3;
  readyState = 0;
  sent: (string | ArrayBuffer)[] = [];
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
    this.readyState = FakeSocket.CLOSED;
  }
  emit(event: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(event) });
  }
  json() {
    return this.sent.filter((m): m is string => typeof m === 'string').map((m) => JSON.parse(m));
  }
}

let socket: FakeSocket | undefined;

vi.mock('@/lib/voiceAudio', () => ({
  MicUnavailableError: class extends Error {},
  startMicCapture: async () => ({ stop: () => undefined, setMuted: () => undefined }),
  PcmPlayer: class {
    sampleRate = 24000;
    play() {}
    flush() {}
    close() {}
    level() {
      return 0;
    }
  },
}));

vi.mock('@/lib/connection', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/lib/connection')>();
  return {
    ...original,
    openVoiceSocket: async () => {
      socket = new FakeSocket();
      return socket as unknown as WebSocket;
    },
  };
});

const AGENT: VoiceAgentStatus = {
  preferences: {
    mode: 'gemini',
    live_model: 'gemini-3.1-flash-live-preview',
    live_voice: null,
    live_tools: false,
    live_web: true,
  },
  local: { available: false, detail: null, speech_output: false, speech_output_detail: null },
  gemini: {
    key_configured: true,
    cloud_processing: true,
    cloud_inference: true,
    allowed: true,
    reason: '',
    default_model: 'gemini-3.1-flash-live-preview',
    free_tier_models: ['gemini-3.1-flash-live-preview'],
    voices: ['Puck'],
    notice: 'Gemini Live sends your voice to Google.',
    never_offered_tools: ['system.privacy'],
  },
  active: false,
};

const HEADLINES = {
  success: true,
  tool_name: 'news.headlines',
  data: {
    topic: 'all',
    count: 1,
    unavailable_sources: [],
    headlines: [
      {
        title: 'A new open model tops the coding benchmarks',
        url: 'https://techcrunch.com/story',
        source: 'TechCrunch',
        topic: 'technology',
        published: new Date().toISOString(),
        summary: '',
      },
    ],
  },
};

function serve() {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      if (url.includes('/preferences')) {
        const patch = init.body ? JSON.parse(String(init.body)) : {};
        const values = { ...preferencesStore.getState().values, ...patch };
        return Promise.resolve(new Response(JSON.stringify(values), { status: 200 }));
      }
      const body = url.includes('/voice/agent')
        ? AGENT
        : url.includes('/system/performance')
          ? {
              cpu_percent: 42,
              cpu_count: 8,
              memory_percent: 68,
              memory_used_gb: 10,
              memory_total_gb: 16,
              storage: { percent: 78, used_gb: 400, total_gb: 512 },
              network_connected: true,
              battery: null,
              uptime_hours: 3,
            }
          : url.includes('/tools/execute')
            ? HEADLINES
            : url.includes('/audit')
              ? { count: 0, events: [] }
              : {};
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
    }),
  );
}

beforeEach(() => {
  socket = undefined;
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('requestAnimationFrame', () => 1);
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
  preferencesStore.setState({ loaded: true, values: { ...DEFAULT_PREFERENCES } });
  appStore.setState({ screen: 'home', backendOnline: true, pendingPrompt: null });
  serve();
});

describe('Home, the agent', () => {
  it('greets, keeps the ask bar right under the greeting, and shows the computer’s load', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    expect(screen.getByRole('heading', { name: /^Hello, I’m\s*PRIVIA\s*\.$/ })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Ask PRIVIA anything' })).toBeInTheDocument();
    expect(screen.queryByText(/Hey PRIVIA/)).toBeNull();
    expect(await screen.findByText('42%')).toBeInTheDocument();
    expect(screen.getByText('78%')).toBeInTheDocument();
    expect(screen.getByText('System Online')).toBeInTheDocument();
  });

  it('reads no news until headlines are turned on', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    expect(screen.getByRole('button', { name: 'Turn on headlines' })).toBeInTheDocument();
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/tools/execute'))).toBe(
      false,
    );
  });

  it('shows headlines once they are on', async () => {
    preferencesStore.setState({
      loaded: true,
      values: { ...DEFAULT_PREFERENCES, home_news: true },
    });
    const { Home } = await import('./Home');
    render(<Home />);
    expect(
      await screen.findByText('A new open model tops the coding benchmarks'),
    ).toBeInTheDocument();
    expect(screen.getByText(/TechCrunch/)).toBeInTheDocument();
  });

  it('sends a typed question to the AI Workspace when no conversation is running', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    const input = screen.getByRole('textbox', { name: 'Ask PRIVIA anything' });
    fireEvent.change(input, { target: { value: 'Summarize my week' } });
    fireEvent.submit(input.closest('form')!);
    expect(appStore.getState().screen).toBe('workspace');
    expect(appStore.getState().pendingPrompt?.text).toBe('Summarize my week');
  });

  it('starts listening on Quick Talk and shows the answer with its sources', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    await screen.findByText(/Gemini Live \(cloud\)/);
    act(() => appStore.setState((s) => ({ talkRequest: s.talkRequest + 1 })));
    await waitFor(() => expect(socket).toBeDefined());
    act(() => socket!.open());
    expect(socket!.json()[0]).toEqual({ type: 'start', mode: 'gemini' });

    act(() => {
      socket!.emit({
        type: 'ready',
        mode: 'gemini',
        session_id: 's1',
        processing: 'Google Gemini (cloud)',
        speech_output: true,
        web: true,
      });
      socket!.emit({ type: 'state', state: 'listening' });
    });
    // The greeting stays; the bar says what PRIVIA is doing, and send becomes stop.
    expect(screen.getByRole('heading', { name: /^Hello, I’m\s*PRIVIA\s*\.$/ })).toBeInTheDocument();
    const bar = screen.getByRole('textbox', { name: 'Ask PRIVIA anything' });
    expect(bar).toHaveAttribute('placeholder', 'Listening…');
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();

    act(() => {
      socket!.emit({ type: 'transcript', role: 'user', text: 'What is new in AI?', final: true });
      socket!.emit({ type: 'state', state: 'processing' });
      socket!.emit({ type: 'tool', name: 'news.headlines', status: 'running' });
    });
    expect(bar).toHaveAttribute('placeholder', 'Searching the web…');

    act(() => {
      socket!.emit({
        type: 'tool',
        name: 'news.headlines',
        status: 'done',
        accessed_resources: ['https://www.techcrunch.com/a', 'https://bbc.co.uk/b'],
      });
      socket!.emit({
        type: 'transcript',
        role: 'assistant',
        text: 'Three things [1].\n\nSources:\n1. [AI story](https://www.techcrunch.com/a) · TechCrunch',
        final: true,
      });
    });
    // PRIVIA's words appear under the greeting, without the source list or links.
    expect(screen.getByText('Three things.')).toBeInTheDocument();
    expect(screen.queryByText(/Sources:/)).toBeNull();
    expect(screen.getByRole('button', { name: '1 · techcrunch.com' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '2 · bbc.co.uk' })).toBeInTheDocument();
  });

  it('folds the cards away and back, and remembers it', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    expect(screen.getByRole('complementary', { name: 'Home cards' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Hide cards' }));
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'Home cards' })).toBeNull(),
    );
    expect(preferencesStore.getState().values.home_cards).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Show cards' }));
    expect(await screen.findByRole('complementary', { name: 'Home cards' })).toBeInTheDocument();
  });

  it('has no Quick Actions card; the action cards go through the AI Workspace', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    expect(screen.queryByText('Quick Actions')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Create a task list/ }));
    expect(appStore.getState().screen).toBe('workspace');
    expect(appStore.getState().pendingPrompt?.text).toBe('Create a note called Task list');

    appStore.setState({ screen: 'home', pendingPrompt: null });
    fireEvent.click(screen.getByRole('button', { name: /Summarize a document/ }));
    expect(appStore.getState().pendingPrompt).toMatchObject({ send: false, attach: true });
  });

  it('opens VS Code through the tool runtime, not directly', async () => {
    const { Home } = await import('./Home');
    render(<Home />);
    fireEvent.click(screen.getByRole('button', { name: /Open VS Code/ }));
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            String(url).includes('/tools/execute') &&
            String((init as RequestInit).body).includes('"apps.open"'),
        ),
      ).toBe(true),
    );
  });
});
