import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { useToolRunner } from '@/hooks/useToolRunner';
import { useVoiceAgent, type TranscriptLine } from '@/hooks/useVoiceAgent';
import { api } from '@/lib/api';
import { describeActivity, type ActivityKind } from '@/lib/activity';
import { openExternal } from '@/lib/connection';
import { formatRelative, spokenText } from '@/lib/format';
import { preferencesStore, savePreferences } from '@/lib/preferences';
import { appStore, askPrivia, navigate, pushToast } from '@/lib/store';
import { statusStore } from '@/lib/status';
import type { Headline, HeadlinesResult, SystemPerformance, VoiceAgentStatus } from '@/lib/types';
import { AgentOrb, type OrbState } from '@/components/AgentOrb';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Icon, Spinner, type IconName } from '@/components/primitives';

/** Tools whose results are web pages: they become source chips under the answer. */
const WEB_TOOLS = new Set(['browser.search', 'browser.open_url', 'news.headlines']);

/** A coloured tile per kind of activity, so the list reads at a glance. */
const KIND_STYLE: Record<ActivityKind, { icon: IconName; tile: string }> = {
  chat: { icon: 'chat', tile: 'text-[#35d06b] bg-[#35d06b]/15' },
  file: { icon: 'folderOpen', tile: 'text-[#ffad33] bg-[#ffad33]/15' },
  note: { icon: 'note', tile: 'text-[#ff9a3c] bg-[#ff9a3c]/15' },
  web: { icon: 'globe', tile: 'text-[#5aa9ff] bg-[#5aa9ff]/15' },
  terminal: { icon: 'terminal', tile: 'text-[#c79bff] bg-[#c79bff]/15' },
  shield: { icon: 'shield', tile: 'text-glow bg-glow/15' },
  settings: { icon: 'settings', tile: 'text-graphite-300 bg-white/[0.06]' },
  // Kept so activity recorded before these features were removed still reads.
  memory: { icon: 'brain', tile: 'text-graphite-300 bg-white/[0.06]' },
  email: { icon: 'mail', tile: 'text-graphite-300 bg-white/[0.06]' },
  calendar: { icon: 'calendar', tile: 'text-graphite-300 bg-white/[0.06]' },
};

/** A picture for each kind of headline, drawn here: nothing is loaded from news sites. */
const TOPIC_TILE: Record<string, { icon: IconName; tile: string }> = {
  technology: {
    icon: 'cpu',
    tile: 'text-[#ffb347] bg-[radial-gradient(circle_at_35%_30%,#3a2a12,#120c06_75%)]',
  },
  world: {
    icon: 'globe',
    tile: 'text-white bg-[radial-gradient(circle_at_30%_25%,#2f7bff,#0a1a4a_70%)]',
  },
  india: {
    icon: 'landmark',
    tile: 'text-white bg-[linear-gradient(160deg,#ff9f43,#b4462a_60%,#3a0f0a)]',
  },
};

/** Quick Talk and the global shortcut bump a counter; each bump is answered once. */
let talkHandled = 0;
let muteHandled = 0;

function hostOf(url: string): string | null {
  try {
    const host = new URL(url).hostname;
    return host.replace(/^www\./, '') || null;
  } catch {
    return null;
  }
}

function lastLine(lines: TranscriptLine[], role: TranscriptLine['role']): TranscriptLine | null {
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    if (lines[i]!.role === role) return lines[i]!;
  }
  return null;
}

function errorText(code: string, message: string): string {
  if (code === 'MIC_DENIED')
    return 'PRIVIA is not allowed to use the microphone. Allow it in your system settings.';
  if (code === 'MIC_UNAVAILABLE') return 'No microphone is available.';
  if (code === 'BACKEND_OFFLINE') return 'PRIVIA’s engine is not reachable.';
  return message;
}

/**
 * Home is the agent: PRIVIA's orb, what it is saying right under the greeting,
 * one bar to type or talk, a few actions, and beside it news, recent activity
 * and this computer's status. The cards fold away with the button at the top.
 */
export function Home() {
  const voice = useVoiceAgent();
  const status = useAsync(() => api.voiceAgent(), []);
  const online = appStore.useStore((state) => state.backendOnline);
  const talkRequest = appStore.useStore((state) => state.talkRequest);
  const muteRequest = appStore.useStore((state) => state.muteRequest);
  const reduceMotion = preferencesStore.useStore((state) => state.values.reduce_motion);
  const cardsOpen = preferencesStore.useStore((state) => state.values.home_cards);
  const [blocked, setBlocked] = useState<string | null>(null);

  const live = voice.phase === 'starting' || voice.phase === 'live';
  const agent = status.data;
  const mode = agent?.preferences.mode ?? 'local';

  const start = () => {
    setBlocked(null);
    voice.clearError();
    const reason = startBlocker(agent);
    if (reason) {
      setBlocked(reason);
      return;
    }
    void voice.start(mode);
  };

  // Keep the latest start() for the effects below without re-running them.
  const startRef = useRef(start);
  startRef.current = start;

  useEffect(() => {
    if (talkRequest <= talkHandled || status.loading) return;
    talkHandled = talkRequest;
    if (!live) startRef.current();
  }, [talkRequest, status.loading, live]);

  useEffect(() => {
    if (muteRequest <= muteHandled) return;
    muteHandled = muteRequest;
    if (live) voice.toggleMute();
  }, [muteRequest, live, voice]);

  useEffect(() => {
    appStore.setState({ micActive: live && !voice.muted });
    return () => appStore.setState({ micActive: false });
  }, [live, voice.muted]);

  const running = voice.tools.find((tool) => tool.status === 'running');
  const orb: OrbState = !online
    ? 'offline'
    : !live
      ? 'idle'
      : voice.muted
        ? 'muted'
        : voice.speaking
          ? 'speaking'
          : voice.serverState === 'processing' || voice.serverState === 'connecting'
            ? 'thinking'
            : 'listening';

  const connecting = voice.phase === 'starting' || voice.serverState === 'connecting';
  const heard = live ? lastLine(voice.transcript, 'user') : null;
  const said = live || voice.phase === 'ended' ? lastLine(voice.transcript, 'assistant') : null;
  const latest = voice.transcript[voice.transcript.length - 1];

  /** What the ask bar says while a conversation runs, in place of its placeholder. */
  const barStatus = !live
    ? null
    : connecting
      ? { text: 'Connecting…', echo: false }
      : orb === 'muted'
        ? { text: 'Microphone muted · type to PRIVIA…', echo: false }
        : orb === 'speaking'
          ? { text: 'Speaking… press stop to end', echo: false }
          : orb === 'thinking'
            ? {
                text: running && WEB_TOOLS.has(running.name) ? 'Searching the web…' : 'Thinking…',
                echo: false,
              }
            : latest?.role === 'user' && heard && !heard.final
              ? { text: heard.text, echo: true }
              : { text: 'Listening…', echo: false };

  const sources = useMemo(() => {
    const hosts: { host: string; url: string }[] = [];
    const recent = voice.tools.filter((t) => WEB_TOOLS.has(t.name) && t.status === 'done');
    for (const tool of recent.slice(-2)) {
      for (const url of tool.resources) {
        const host = hostOf(url);
        if (host && !hosts.some((h) => h.host === host)) hosts.push({ host, url });
      }
    }
    return hosts;
  }, [voice.tools]);

  const caption = said ? spokenText(said.text) : '';
  const notice = voice.error
    ? { tone: 'text-danger', text: errorText(voice.error.code, voice.error.message) }
    : blocked
      ? { tone: 'text-caution', text: blocked }
      : null;
  const showWords = Boolean(notice || caption);

  return (
    <div className="relative h-full overflow-hidden">
      <div className="drag-region absolute inset-x-0 top-0 z-0 h-10" aria-hidden="true" />
      <div
        className={`relative grid h-full grid-cols-1 gap-6 overflow-y-auto px-6 pb-5 pt-4 lg:overflow-hidden ${
          cardsOpen ? 'lg:grid-cols-[minmax(0,1fr)_340px] xl:grid-cols-[minmax(0,1fr)_372px]' : ''
        }`}
      >
        <section className="relative flex min-h-[640px] min-w-0 flex-col items-center">
          <CardsToggle open={cardsOpen} />

          <StatusPill online={online} live={live && !voice.muted} />

          <AgentOrb
            state={orb}
            level={voice.level}
            reduceMotion={reduceMotion}
            className="pointer-events-none -my-2 min-h-[260px] w-full max-h-[560px] flex-1"
          />

          <h2 className="z-10 text-center text-[1.9rem] font-medium tracking-[-0.01em] text-white">
            Hello, I’m <span className="font-semibold text-glow">PRIVIA</span>.
          </h2>

          {/* What PRIVIA is saying, right under the greeting. The bar below makes room. */}
          <div
            className={`z-10 grid w-full max-w-[760px] transition-all duration-300 motion-reduce:transition-none ${
              showWords ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'
            }`}
            aria-live="polite"
          >
            <div className="overflow-hidden">
              <div className="flex flex-col items-center gap-2 pb-1 pt-2.5 text-center">
                {notice ? (
                  <p className={`text-sm ${notice.tone}`} role="alert">
                    {notice.text}{' '}
                    {voice.error?.code.startsWith('LIVE') ||
                    voice.error?.code === 'CLOUD_NOT_ALLOWED' ||
                    blocked ? (
                      <button
                        type="button"
                        className="underline underline-offset-2"
                        onClick={() => navigate('voice')}
                      >
                        Voice settings
                      </button>
                    ) : null}
                  </p>
                ) : caption ? (
                  <p className="line-clamp-3 text-[1.02rem] leading-relaxed text-graphite-100">
                    <Icon
                      name="speaker"
                      className="mr-2 inline h-[18px] w-[18px] -translate-y-px text-glow-hi"
                    />
                    {caption}
                  </p>
                ) : null}
                {sources.length && !notice ? (
                  <div className="flex flex-wrap justify-center gap-1.5">
                    {sources.slice(0, 3).map((source, index) => (
                      <button
                        key={source.host}
                        type="button"
                        onClick={() => void openExternal(source.url)}
                        className="rounded-full border border-brand-line bg-brand-soft px-2.5 py-0.5 text-2xs text-graphite-200 hover:bg-brand/25"
                      >
                        {index + 1} · {source.host}
                      </button>
                    ))}
                    {sources.length > 3 ? (
                      <span className="rounded-full border border-brand-line px-2.5 py-0.5 text-2xs text-graphite-400">
                        +{sources.length - 3}
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>
          </div>

          <AskBar
            live={live}
            starting={voice.phase === 'starting'}
            muted={voice.muted}
            level={orb === 'listening' ? voice.level : 0}
            status={barStatus}
            onTalk={start}
            onEnd={voice.end}
            onMute={voice.toggleMute}
            onSay={voice.say}
          />

          <ActionCards disabled={live} />

          <div className="min-h-4 flex-[0.3]" aria-hidden="true" />
          <EngineLine agent={agent} />
        </section>

        {cardsOpen ? (
          <aside
            aria-label="Home cards"
            className="flex min-w-0 flex-col gap-4 lg:overflow-y-auto lg:pb-1"
          >
            <NewsPanel />
            <ActivityPanel />
            <SystemStatus online={online} />
          </aside>
        ) : null}
      </div>

      {voice.confirmation ? (
        <ConfirmDialog
          request={voice.confirmation}
          onApprove={voice.approve}
          onReject={voice.reject}
        />
      ) : null}
    </div>
  );
}

/** Why a voice conversation cannot start right now, or null. */
function startBlocker(agent: VoiceAgentStatus | null | undefined): string | null {
  if (!agent) return null;
  if (agent.preferences.mode === 'gemini') {
    return agent.gemini.allowed ? null : agent.gemini.reason || 'Gemini Live is not set up yet.';
  }
  return agent.local.available
    ? null
    : 'On-device speech recognition is not installed yet, or choose Gemini Live.';
}

/** Folds the cards beside the agent away, and back. Remembered between launches. */
function CardsToggle({ open }: { open: boolean }) {
  return (
    <button
      type="button"
      onClick={() => void savePreferences({ home_cards: !open })}
      aria-label={open ? 'Hide cards' : 'Show cards'}
      aria-expanded={open}
      title={open ? 'Hide news, activity and status' : 'Show news, activity and status'}
      className="absolute right-0 top-0 z-20 flex h-9 w-9 items-center justify-center rounded-lg border border-white/[0.07] bg-glow-ink/80 text-graphite-300 transition-colors hover:border-brand-line hover:text-white"
    >
      <Icon name={open ? 'cardsHide' : 'cardsShow'} className="h-[18px] w-[18px]" />
    </button>
  );
}

function StatusPill({ online, live }: { online: boolean; live: boolean }) {
  return (
    <div className="z-10 flex h-[42px] items-center rounded-full border border-brand-line bg-glow-ink/85 pl-4 text-[0.95rem] font-medium text-graphite-100 shadow-[0_0_22px_-8px_rgb(var(--c-accent)/0.6)]">
      <span
        className={`mr-2.5 h-3 w-3 rounded-full ${
          online ? 'bg-[#23d160] shadow-[0_0_10px_#23d160]' : 'bg-danger'
        }`}
      />
      {online ? 'System Online' : 'Offline'}
      <span className="ml-3 flex h-full w-11 items-center justify-center border-l border-white/[0.08] text-glow">
        <Icon name="audioLines" className={`h-5 w-5 ${live ? 'animate-pulse' : ''}`} />
      </span>
    </div>
  );
}

/** Which engine will hear you, said plainly: on this device, or Google's cloud. */
function EngineLine({ agent }: { agent: VoiceAgentStatus | null | undefined }) {
  if (!agent) return null;
  const cloud = agent.preferences.mode === 'gemini';
  return (
    <p className="z-10 mt-2 text-2xs text-graphite-500">
      Voice: {cloud ? 'Gemini Live (cloud)' : 'on this device'}
      {cloud && agent.preferences.live_web && !agent.preferences.live_tools
        ? ' · web and news lookups'
        : ''}
      {' · '}
      <button
        type="button"
        className="underline underline-offset-2 hover:text-graphite-300"
        onClick={() => navigate('voice')}
      >
        Change
      </button>
    </p>
  );
}

/**
 * One bar for typing and talking: attach on the left; the mic and send on the
 * right. While PRIVIA listens, thinks or speaks, the bar says so and send
 * becomes stop.
 */
function AskBar({
  live,
  starting,
  muted,
  level,
  status,
  onTalk,
  onEnd,
  onMute,
  onSay,
}: {
  live: boolean;
  starting: boolean;
  muted: boolean;
  level: number;
  status: { text: string; echo: boolean } | null;
  onTalk: () => void;
  onEnd: () => void;
  onMute: () => void;
  onSay: (text: string) => void;
}) {
  const [text, setText] = useState('');

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    // In a conversation, typing joins it; otherwise the AI Workspace answers.
    if (live) onSay(value);
    else askPrivia(value, { newConversation: true });
    setText('');
  };

  const pulse = Math.min(1, Math.max(0, level));
  return (
    <div className="relative z-10 mt-4 w-full max-w-[760px]">
      <Platform />
      <form
        onSubmit={submit}
        className="relative flex h-[60px] items-center gap-1.5 rounded-[18px] border border-glow/70 bg-gradient-to-b from-glow-ink2/95 to-glow-ink/95 px-2 shadow-[0_0_30px_-4px_rgb(var(--c-accent)/0.45)] focus-within:border-glow-hi"
      >
        <button
          type="button"
          onClick={() =>
            askPrivia(text.trim(), { send: false, attach: true, newConversation: true })
          }
          disabled={live}
          aria-label="Attach a file"
          title="Attach a file"
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-graphite-100 transition-colors hover:bg-white/[0.06] disabled:opacity-40"
        >
          <Icon name="plus" className="h-[22px] w-[22px]" />
        </button>
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={status?.text ?? 'Ask PRIVIA anything…'}
          aria-label="Ask PRIVIA anything"
          className={`min-w-0 flex-1 bg-transparent text-[1rem] text-graphite-100 focus:outline-none ${
            status?.echo ? 'placeholder:text-graphite-100' : 'placeholder:text-graphite-500'
          }`}
        />
        <button
          type="button"
          onClick={live ? onMute : onTalk}
          aria-label={live ? (muted ? 'Unmute microphone' : 'Mute microphone') : 'Talk to PRIVIA'}
          aria-pressed={live ? muted : undefined}
          title={live ? (muted ? 'Unmute' : 'Mute') : 'Talk to PRIVIA'}
          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full transition-colors ${
            live && !muted ? 'bg-glow/15 text-glow-hi' : 'text-graphite-100 hover:bg-white/[0.06]'
          }`}
          style={
            live && !muted
              ? { boxShadow: `0 0 0 ${2 + 7 * pulse}px rgb(var(--c-accent)/${0.18 + 0.3 * pulse})` }
              : undefined
          }
        >
          <Icon name={live && muted ? 'micOff' : 'mic'} className="h-5 w-5" />
        </button>
        {live ? (
          <button
            type="button"
            onClick={onEnd}
            aria-label="Stop"
            title="Stop: end the conversation"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[radial-gradient(circle_at_45%_35%,rgb(var(--c-accent-hi)),rgb(var(--c-accent-strong)))] text-white shadow-[0_0_18px_rgb(var(--c-accent)/0.7)]"
          >
            {starting ? (
              <Spinner className="h-4 w-4" />
            ) : (
              <span className="block h-3.5 w-3.5 rounded-[3px] bg-white" />
            )}
          </button>
        ) : (
          <button
            type="submit"
            disabled={!text.trim()}
            aria-label="Send"
            title="Send"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[radial-gradient(circle_at_45%_35%,rgb(var(--c-accent-hi)),rgb(var(--c-accent-strong)))] text-white shadow-[0_0_18px_rgb(var(--c-accent)/0.6)] transition-transform enabled:hover:scale-105 disabled:opacity-60"
          >
            <Icon name="send" className="h-[18px] w-[18px]" />
          </button>
        )}
      </form>
    </div>
  );
}

/** The glowing rings the ask bar stands on. */
function Platform() {
  const rings = [0, 1, 2, 3, 4, 5];
  return (
    <svg
      aria-hidden="true"
      viewBox="-450 -70 900 140"
      className="pointer-events-none absolute left-1/2 top-1/2 -z-10 h-[150px] w-[1100px] max-w-[170%] -translate-x-1/2 -translate-y-[38%]"
    >
      <defs>
        <radialGradient
          id="privia-platform"
          cx="0"
          cy="0"
          r="1"
          gradientUnits="userSpaceOnUse"
          gradientTransform="translate(0 0) scale(340 60)"
        >
          <stop offset="0" style={{ stopColor: 'rgb(var(--c-accent))', stopOpacity: 0.3 }} />
          <stop offset="1" style={{ stopColor: 'rgb(var(--c-accent))', stopOpacity: 0 }} />
        </radialGradient>
        <filter id="privia-platform-glow" x="-20%" y="-50%" width="140%" height="200%">
          <feGaussianBlur stdDeviation="3" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <ellipse cx="0" cy="0" rx="340" ry="60" fill="url(#privia-platform)" />
      <g filter="url(#privia-platform-glow)" fill="none">
        {rings.map((ring) => (
          <ellipse
            key={ring}
            cx="0"
            cy="0"
            rx={250 + ring * 34}
            ry={30 + ring * 7}
            style={{ stroke: 'rgb(var(--c-accent-hi))' }}
            strokeOpacity={Math.max(0.08, 0.6 - ring * 0.1)}
            strokeWidth={ring < 2 ? 2 : 1.2}
          />
        ))}
      </g>
    </svg>
  );
}

/** Three medium action cards under the ask bar. Each goes through the usual permissions. */
function ActionCards({ disabled }: { disabled: boolean }) {
  const { run, dialog } = useToolRunner();

  const openCode = async () => {
    const result = await run('apps.open', { name: 'Visual Studio Code' });
    if (result?.success) pushToast({ kind: 'success', title: 'Opened Visual Studio Code' });
  };

  const cards: { label: string; hint: string; icon: IconName; act: () => void }[] = [
    { label: 'Open VS Code', hint: 'Starts the app', icon: 'code', act: () => void openCode() },
    {
      label: 'Summarize a document',
      hint: 'Pick a file',
      icon: 'file',
      act: () =>
        askPrivia('Summarize this file', { send: false, attach: true, newConversation: true }),
    },
    {
      label: 'Create a task list',
      hint: 'Saved as a note',
      icon: 'listChecks',
      act: () => askPrivia('Create a note called Task list', { newConversation: true }),
    },
  ];

  return (
    <div className="z-10 mt-5 grid w-full max-w-[760px] grid-cols-3 gap-3">
      {cards.map((card) => (
        <button
          key={card.label}
          type="button"
          onClick={card.act}
          disabled={disabled}
          className="group flex h-[68px] items-center gap-2.5 rounded-2xl border border-glow/45 bg-glow-ink/80 px-3 text-left transition-colors hover:border-glow-hi hover:bg-glow-ink2/85 disabled:opacity-50"
        >
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-glow/15 text-glow-hi group-hover:text-white">
            <Icon name={card.icon} className="h-5 w-5" />
          </span>
          <span className="min-w-0">
            <span className="block truncate text-[0.9rem] font-medium text-white">
              {card.label}
            </span>
            <span className="block truncate text-2xs text-graphite-400">{card.hint}</span>
          </span>
        </button>
      ))}
      {dialog}
    </div>
  );
}

function Panel({
  title,
  action,
  children,
  className = '',
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`relative rounded-2xl border border-glow/45 bg-gradient-to-b from-glow-ink2/85 to-glow-ink/90 px-[18px] py-4 shadow-[0_0_24px_-8px_rgb(var(--c-accent)/0.4)] ${className}`}
    >
      <header className="mb-3 flex items-center justify-between gap-2">
        <h3 className="text-[1.08rem] font-semibold tracking-[-0.01em] text-white">{title}</h3>
        {action}
      </header>
      {children}
    </section>
  );
}

function LinkButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex items-center gap-1 text-[0.82rem] font-medium text-glow-hi hover:text-glow-pale"
    >
      {label}
      <Icon name="arrowRight" className="h-3.5 w-3.5" />
    </button>
  );
}

/**
 * Reads headlines aloud with a voice on this computer: PRIVIA's own speech
 * engine when it is installed, otherwise one of the system's local voices.
 * Nothing is sent anywhere to be spoken.
 */
function useReadAloud() {
  const status = statusStore.useStore((state) => state.status);
  const engineReady = status?.speech.tts.status === 'ready';
  const [reading, setReading] = useState<number | null>(null);
  const token = useRef(0);
  const audio = useRef<HTMLAudioElement | null>(null);

  const localVoice = () => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return null;
    const voices = window.speechSynthesis.getVoices().filter((voice) => voice.localService);
    return voices.find((voice) => voice.lang.startsWith('en')) ?? voices[0] ?? null;
  };

  const say = async (line: string): Promise<void> => {
    if (engineReady) {
      const clip = await api.synthesize(line);
      await new Promise<void>((resolve) => {
        const player = new Audio(`data:audio/wav;base64,${clip.audio_base64}`);
        audio.current = player;
        player.onended = () => resolve();
        player.onerror = () => resolve();
        void player.play().catch(() => resolve());
      });
      return;
    }
    const voice = localVoice();
    if (!voice) return;
    await new Promise<void>((resolve) => {
      const utterance = new SpeechSynthesisUtterance(line);
      utterance.voice = voice;
      utterance.onend = () => resolve();
      utterance.onerror = () => resolve();
      window.speechSynthesis.speak(utterance);
    });
  };

  const stop = () => {
    token.current += 1;
    audio.current?.pause();
    if (typeof window !== 'undefined' && 'speechSynthesis' in window)
      window.speechSynthesis.cancel();
    setReading(null);
  };

  const read = async (lines: string[]) => {
    const mine = ++token.current;
    for (let i = 0; i < lines.length; i += 1) {
      if (token.current !== mine) return;
      setReading(i);
      try {
        await say(lines[i]!);
      } catch {
        pushToast({ kind: 'error', title: 'PRIVIA could not read that aloud' });
        break;
      }
    }
    if (token.current === mine) setReading(null);
  };

  useEffect(() => () => stop(), []); // eslint-disable-line react-hooks/exhaustive-deps

  return { reading, read, stop, available: engineReady || localVoice() !== null };
}

function NewsPanel() {
  const enabled = preferencesStore.useStore((state) => state.values.home_news);
  const [items, setItems] = useState<Headline[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const { run, dialog, busy } = useToolRunner();
  const aloud = useReadAloud();

  const load = async (refresh = false) => {
    const result = await run('news.headlines', { topic: 'all', limit: 6, refresh }, undefined, {
      quiet: true,
    });
    if (!result) return;
    if (result.success) {
      setItems(((result.data ?? {}) as HeadlinesResult).headlines ?? []);
      setFailed(null);
    } else if (result.error_code !== 'TOOL_PERMISSION_DENIED') {
      setFailed(result.error ?? 'Headlines are not available right now.');
    }
  };

  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    if (!enabled) return;
    void loadRef.current();
    const timer = window.setInterval(() => void loadRef.current(), 15 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [enabled]);

  const shown = (items ?? []).slice(0, 3);
  return (
    <Panel
      title="Daily News & Tech"
      action={
        enabled ? (
          <button
            type="button"
            onClick={() => void load(true)}
            aria-label="Refresh headlines"
            title="Refresh headlines"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-glow hover:bg-white/[0.05]"
          >
            {busy ? <Spinner className="h-4 w-4" /> : <Icon name="refresh" className="h-5 w-5" />}
          </button>
        ) : undefined
      }
    >
      {!enabled ? (
        <div className="text-[0.82rem] leading-relaxed text-graphite-400">
          <p>
            See the latest world, tech and India headlines here. PRIVIA reads public news feeds
            (BBC, TechCrunch, The Verge, The Hindu) only while this is on, and sends nothing about
            you.
          </p>
          <button
            type="button"
            className="btn-primary mt-3 w-full"
            onClick={() => void savePreferences({ home_news: true })}
          >
            Turn on headlines
          </button>
        </div>
      ) : failed && !items?.length ? (
        <p className="text-[0.82rem] text-graphite-400">{failed}</p>
      ) : items === null ? (
        <div className="space-y-3 py-1">
          {[0, 1, 2].map((row) => (
            <div key={row} className="h-14 animate-pulse rounded-xl bg-white/[0.04]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <p className="text-[0.82rem] text-graphite-400">No headlines right now.</p>
      ) : (
        <>
          <ul className="space-y-1">
            {shown.map((item, index) => {
              const tile = TOPIC_TILE[item.topic] ?? TOPIC_TILE.world!;
              const current = aloud.reading === index;
              return (
                <li key={item.url}>
                  <button
                    type="button"
                    onClick={() => void openExternal(item.url)}
                    className={`relative flex w-full gap-3 rounded-xl px-1.5 py-1.5 text-left transition-colors hover:bg-white/[0.03] ${
                      current ? 'bg-glow/[0.12]' : ''
                    }`}
                    title={item.summary || item.title}
                  >
                    {current ? (
                      <span className="absolute left-0 top-2 h-[calc(100%-16px)] w-[3px] rounded-full bg-glow" />
                    ) : null}
                    <span
                      className={`flex h-[54px] w-[58px] shrink-0 items-center justify-center rounded-xl ${tile.tile}`}
                    >
                      <Icon name={tile.icon} className="h-6 w-6" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="line-clamp-2 text-[0.88rem] font-medium leading-snug text-white">
                        {item.title}
                      </span>
                      <span className="mt-0.5 flex justify-between gap-2 text-2xs text-graphite-400">
                        <span className="truncate">{item.source}</span>
                        <span className="shrink-0">
                          {item.published ? formatRelative(item.published) : ''}
                        </span>
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          <footer className="mt-2.5 flex items-center border-t border-white/[0.07] pt-2.5 text-[0.84rem] font-medium">
            <button
              type="button"
              disabled={!aloud.available || shown.length === 0}
              onClick={() =>
                aloud.reading === null
                  ? void aloud.read(shown.map((item) => `${item.title}. ${item.source}.`))
                  : aloud.stop()
              }
              title={
                aloud.available
                  ? 'Read these headlines aloud with a voice on this computer'
                  : 'No voice is installed on this computer for reading aloud'
              }
              className="flex items-center gap-2.5 text-white disabled:opacity-50"
            >
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-glow text-white">
                <Icon
                  name={aloud.reading === null ? 'play' : 'audioLines'}
                  className="h-3.5 w-3.5"
                />
              </span>
              {aloud.reading === null
                ? 'Read Headlines Aloud'
                : `Reading aloud · ${aloud.reading + 1} of ${shown.length}`}
            </button>
            <span className="ml-auto border-l border-white/[0.08] pl-3">
              <LinkButton
                label="More News"
                onClick={() => askPrivia('What’s the latest news?', { newConversation: true })}
              />
            </span>
          </footer>
        </>
      )}
      {dialog}
    </Panel>
  );
}

function ActivityPanel() {
  const activity = useAsync(() => api.audit({ limit: 120 }), []);
  const sessionsVersion = appStore.useStore((state) => state.sessionsVersion);
  const reload = activity.reload;
  useEffect(() => {
    if (sessionsVersion) reload();
  }, [sessionsVersion, reload]);
  const items = describeActivity(activity.data?.events ?? [], 4);

  return (
    <Panel
      title="Recent Activity"
      action={<LinkButton label="View all" onClick={() => navigate('activity')} />}
    >
      {activity.loading && !activity.data ? (
        <div className="h-16 animate-pulse rounded-md bg-white/[0.04]" />
      ) : items.length === 0 ? (
        <p className="text-[0.82rem] text-graphite-500">What PRIVIA does for you will show here.</p>
      ) : (
        <ul className="space-y-0.5">
          {items.map((item) => {
            const style = KIND_STYLE[item.kind];
            return (
              <li key={item.id} className="flex h-10 items-center gap-3 text-[0.86rem]">
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${
                    item.failed ? 'bg-danger/15 text-danger' : style.tile
                  }`}
                >
                  <Icon name={style.icon} className="h-4 w-4" />
                </span>
                <span className="min-w-0 flex-1 truncate font-medium text-graphite-100">
                  {item.text}
                </span>
                <span className="shrink-0 text-2xs text-graphite-400">
                  {formatRelative(item.when)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

function Ring({ label, value }: { label: string; value: number | null }) {
  const radius = 24;
  const circumference = 2 * Math.PI * radius;
  const shown = value === null ? 0 : Math.max(0, Math.min(100, value));
  return (
    <div className="flex flex-col items-center">
      <div className="relative h-[60px] w-[60px]">
        <svg viewBox="0 0 60 60" className="h-full w-full -rotate-90">
          <circle
            cx="30"
            cy="30"
            r={radius}
            fill="none"
            stroke="rgba(255,255,255,0.08)"
            strokeWidth="5"
          />
          <circle
            cx="30"
            cy="30"
            r={radius}
            fill="none"
            className="stroke-glow"
            strokeWidth="5"
            strokeLinecap="round"
            strokeDasharray={`${(circumference * shown) / 100} ${circumference}`}
            style={{
              filter: 'drop-shadow(0 0 4px rgb(var(--c-accent)))',
              transition: 'stroke-dasharray 0.6s',
            }}
          />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[0.82rem] font-semibold text-white">
          {value === null ? '–' : `${Math.round(value)}%`}
        </span>
      </div>
      <span className="mt-1.5 text-2xs text-graphite-300">{label}</span>
    </div>
  );
}

function SystemStatus({ online }: { online: boolean }) {
  const [data, setData] = useState<SystemPerformance | null>(null);

  useEffect(() => {
    let cancelled = false;
    const read = () => {
      if (document.visibilityState !== 'visible') return;
      api
        .systemPerformance()
        .then((next) => {
          if (!cancelled) setData(next);
        })
        .catch(() => undefined);
    };
    read();
    const timer = window.setInterval(read, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const battery = data?.battery ?? null;
  const connected = data?.network_connected !== false;
  return (
    <Panel
      title="System Status"
      action={<LinkButton label="View Details" onClick={() => navigate('settings')} />}
    >
      <div className="flex items-center">
        <div className="flex flex-1 justify-between pr-3">
          <Ring label="CPU" value={data?.cpu_percent ?? null} />
          <Ring label="RAM" value={data?.memory_percent ?? null} />
          <Ring label="Storage" value={data?.storage.percent ?? null} />
        </div>
        <ul className="w-[112px] shrink-0 space-y-2.5 border-l border-white/[0.08] pl-3 text-[0.78rem] text-graphite-100">
          {battery ? (
            <li className="flex items-center gap-2">
              <Icon
                name={battery.plugged_in ? 'charging' : 'battery'}
                className="h-4 w-4 text-[#35d06b]"
              />
              <span>
                <span className="block font-semibold">{Math.round(battery.percent)}%</span>
                <span className="block text-2xs text-graphite-400">Battery</span>
              </span>
            </li>
          ) : null}
          <li className="flex items-center gap-2">
            <Icon
              name={connected ? 'wifi' : 'wifiOff'}
              className={`h-4 w-4 ${connected ? '' : 'text-caution'}`}
            />
            {connected ? 'Connected' : 'Offline'}
          </li>
          <li className="flex items-center gap-2">
            <Icon
              name={online ? 'circleCheck' : 'alert'}
              className={`h-4 w-4 ${online ? 'text-[#35d06b]' : 'text-danger'}`}
            />
            {online ? 'Python OK' : 'Engine down'}
          </li>
        </ul>
      </div>
    </Panel>
  );
}
