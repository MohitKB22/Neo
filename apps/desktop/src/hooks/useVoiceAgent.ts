import { useCallback, useEffect, useRef, useState } from 'react';
import { openVoiceSocket } from '@/lib/connection';
import type { ConfirmationRequest, VoiceEvent, VoiceMode, VoiceServerState } from '@/lib/types';
import { MicUnavailableError, PcmPlayer, startMicCapture, type MicCapture } from '@/lib/voiceAudio';

export type VoicePhase = 'idle' | 'starting' | 'live' | 'ended' | 'failed';

export interface TranscriptLine {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  final: boolean;
}

export interface ToolLine {
  id: number;
  name: string;
  status: string;
  /** Web pages a lookup returned (search results, headlines). */
  resources: string[];
}

export interface VoiceError {
  code: string;
  message: string;
}

export interface VoiceSessionInfo {
  mode: VoiceMode;
  sessionId: string;
  processing: string;
  model?: string;
  tools?: boolean;
  web?: boolean;
  speechOutput: boolean;
}

/**
 * A live voice conversation with PRIVIA.
 *
 * The hook owns the microphone, the socket and the speaker for as long as a
 * session runs, and releases all three when the session ends, when it fails,
 * and when the screen goes away. Nothing listens after that.
 */
export function useVoiceAgent() {
  const [phase, setPhase] = useState<VoicePhase>('idle');
  const [serverState, setServerState] = useState<VoiceServerState>('idle');
  const [speaking, setSpeaking] = useState(false);
  const [muted, setMuted] = useState(false);
  const [level, setLevel] = useState(0);
  const [transcript, setTranscript] = useState<TranscriptLine[]>([]);
  const [tools, setTools] = useState<ToolLine[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [notices, setNotices] = useState<string[]>([]);
  const [confirmation, setConfirmation] = useState<ConfirmationRequest | null>(null);
  const [error, setError] = useState<VoiceError | null>(null);
  const [info, setInfo] = useState<VoiceSessionInfo | null>(null);

  const socketRef = useRef<WebSocket | null>(null);
  const micRef = useRef<MicCapture | null>(null);
  const playerRef = useRef<PcmPlayer | null>(null);
  const readyRef = useRef(false);
  const mutedRef = useRef(false);
  const micLevelRef = useRef(0);
  const counterRef = useRef(0);
  const rafRef = useRef<number | null>(null);

  const nextId = () => {
    counterRef.current += 1;
    return counterRef.current;
  };

  const release = useCallback(() => {
    readyRef.current = false;
    micRef.current?.stop();
    micRef.current = null;
    playerRef.current?.close();
    playerRef.current = null;
    const socket = socketRef.current;
    socketRef.current = null;
    if (socket) {
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      if (socket.readyState === WebSocket.OPEN) {
        try {
          socket.send(JSON.stringify({ type: 'end' }));
        } catch {
          // closing anyway
        }
      }
      if (socket.readyState !== WebSocket.CLOSED) socket.close();
    }
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = null;
    micLevelRef.current = 0;
    setLevel(0);
    setSpeaking(false);
    setMuted(false);
    mutedRef.current = false;
  }, []);

  // Release everything if the screen goes away mid-conversation.
  useEffect(() => release, [release]);

  const send = useCallback((payload: Record<string, unknown>) => {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
  }, []);

  const closeOpenLines = () =>
    setTranscript((lines) => lines.map((line) => (line.final ? line : { ...line, final: true })));

  const handleEvent = useCallback(
    (event: VoiceEvent) => {
      switch (event.type) {
        case 'ready':
          readyRef.current = true;
          setInfo({
            mode: event.mode,
            sessionId: event.session_id,
            processing: event.processing,
            model: event.model,
            tools: event.tools,
            web: event.web,
            speechOutput: event.speech_output,
          });
          setPhase('live');
          break;
        case 'state':
          setServerState(event.state);
          break;
        case 'audio_format':
          if (playerRef.current) playerRef.current.sampleRate = event.sample_rate;
          break;
        case 'transcript':
          setTranscript((lines) => {
            const last = lines[lines.length - 1];
            if (event.final) {
              // A final line supersedes the same speaker's partial one.
              if (last && last.role === event.role && !last.final) {
                return [...lines.slice(0, -1), { ...last, text: event.text, final: true }];
              }
              return [...lines, { id: nextId(), role: event.role, text: event.text, final: true }];
            }
            if (last && last.role === event.role && !last.final) {
              return [...lines.slice(0, -1), { ...last, text: last.text + event.text }];
            }
            const closed = lines.map((line) => (line.final ? line : { ...line, final: true }));
            return [...closed, { id: nextId(), role: event.role, text: event.text, final: false }];
          });
          break;
        case 'speech_started':
          // On-device mode: the person started talking. If PRIVIA is speaking,
          // it stops (barge-in).
          playerRef.current?.flush();
          break;
        case 'interrupted':
          playerRef.current?.flush();
          closeOpenLines();
          break;
        case 'turn_complete':
          closeOpenLines();
          setStatus(null);
          break;
        case 'tool':
          setTools((lines) => {
            const open = [...lines]
              .reverse()
              .find((l) => l.name === event.name && l.status === 'running');
            const resources = event.accessed_resources ?? [];
            if (open && event.status !== 'running') {
              return lines.map((l) =>
                l.id === open.id ? { ...l, status: event.status, resources } : l,
              );
            }
            return [
              ...lines.slice(-7),
              { id: nextId(), name: event.name, status: event.status, resources },
            ];
          });
          break;
        case 'activity':
          setStatus(event.event.message ?? (event.event.tool ? `Using ${event.event.tool}` : null));
          break;
        case 'confirmation':
          setConfirmation(event.confirmation);
          break;
        case 'confirmation_result':
          setConfirmation((current) => (current?.id === event.confirmation_id ? null : current));
          break;
        case 'notice':
          setNotices((list) => [...list.slice(-3), event.message]);
          break;
        case 'error':
          setError({ code: event.code, message: event.message });
          if (!event.recoverable) {
            setPhase('failed');
            release();
          }
          break;
        default:
          break;
      }
    },
    [release],
  );

  const start = useCallback(
    async (mode: VoiceMode) => {
      release();
      setError(null);
      setNotices([]);
      setTools([]);
      setStatus(null);
      setConfirmation(null);
      setInfo(null);
      setServerState('connecting');
      setPhase('starting');

      const player = new PcmPlayer(() => setSpeaking(false));
      playerRef.current = player;
      try {
        micRef.current = await startMicCapture((pcm, frameLevel) => {
          micLevelRef.current = frameLevel;
          const socket = socketRef.current;
          if (readyRef.current && !mutedRef.current && socket?.readyState === WebSocket.OPEN) {
            socket.send(pcm);
          }
        });
      } catch (caught) {
        release();
        setPhase('failed');
        setServerState('error');
        setError({
          code:
            caught instanceof MicUnavailableError && caught.denied
              ? 'MIC_DENIED'
              : 'MIC_UNAVAILABLE',
          message: caught instanceof Error ? caught.message : 'No microphone is available.',
        });
        return;
      }

      let socket: WebSocket;
      try {
        socket = await openVoiceSocket();
      } catch {
        release();
        setPhase('failed');
        setError({ code: 'BACKEND_OFFLINE', message: 'PRIVIA’s engine is not reachable.' });
        return;
      }
      socketRef.current = socket;
      socket.onopen = () => socket.send(JSON.stringify({ type: 'start', mode }));
      socket.onmessage = (message: MessageEvent<string | ArrayBuffer>) => {
        if (typeof message.data === 'string') {
          try {
            handleEvent(JSON.parse(message.data) as VoiceEvent);
          } catch {
            // ignore malformed events
          }
          return;
        }
        playerRef.current?.play(message.data);
        setSpeaking(true);
      };
      socket.onerror = () => undefined;
      socket.onclose = () => {
        const wasLive = readyRef.current;
        release();
        setServerState('disconnected');
        setPhase((current) => (current === 'failed' ? current : wasLive ? 'ended' : 'failed'));
        if (!wasLive) {
          setError(
            (current) =>
              current ?? { code: 'CLOSED', message: 'The voice session could not start.' },
          );
        }
      };

      const tick = () => {
        const out = playerRef.current?.level() ?? 0;
        setLevel(Math.max(out, mutedRef.current ? 0 : micLevelRef.current));
        rafRef.current = requestAnimationFrame(tick);
      };
      rafRef.current = requestAnimationFrame(tick);
    },
    [handleEvent, release],
  );

  const end = useCallback(() => {
    release();
    setServerState('disconnected');
    setPhase('ended');
    setConfirmation(null);
  }, [release]);

  const toggleMute = useCallback(() => {
    const next = !mutedRef.current;
    mutedRef.current = next;
    micRef.current?.setMuted(next);
    setMuted(next);
    if (next) send({ type: 'audio_end' });
  }, [send]);

  const interrupt = useCallback(() => {
    playerRef.current?.flush();
    send({ type: 'interrupt' });
  }, [send]);

  const say = useCallback(
    (text: string) => {
      if (text.trim()) send({ type: 'text', text: text.trim() });
    },
    [send],
  );

  const decide = useCallback(
    (approve: boolean) => {
      if (!confirmation) return;
      send({ type: 'confirm', confirmation_id: confirmation.id, approve });
      setConfirmation(null);
    },
    [confirmation, send],
  );

  return {
    phase,
    serverState,
    speaking,
    muted,
    level,
    transcript,
    tools,
    status,
    notices,
    confirmation,
    error,
    info,
    start,
    end,
    toggleMute,
    interrupt,
    say,
    approve: () => decide(true),
    reject: () => decide(false),
    clearError: () => setError(null),
  };
}
