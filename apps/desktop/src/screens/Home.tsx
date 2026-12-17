import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { useToolRunner } from '@/hooks/useToolRunner';
import { useVoiceAgent, type TranscriptLine } from '@/hooks/useVoiceAgent';
import { api } from '@/lib/api';
import { describeActivity, type ActivityKind } from '@/lib/activity';
import { openExternal } from '@/lib/connection';
import { formatRelative } from '@/lib/format';
import { preferencesStore, savePreferences } from '@/lib/preferences';
import { appStore, askPrivia, navigate } from '@/lib/store';
import { statusStore } from '@/lib/status';
import type { Headline, HeadlinesResult, SystemPerformance, VoiceAgentStatus } from '@/lib/types';
import { AgentOrb, type OrbState } from '@/components/AgentOrb';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Icon, Spinner, type IconName } from '@/components/primitives';

/** Tools whose results are web pages: they become source chips under the answer. */
const WEB_TOOLS = new Set(['browser.search', 'browser.open_url', 'news.headlines']);

const KIND_ICON: Record<ActivityKind, IconName> = {
  file: 'file',
  note: 'note',
  memory: 'brain',
  email: 'mail',
  calendar: 'calendar',
  web: 'globe',
  terminal: 'terminal',
  shield: 'shield',
  chat: 'chat',
  settings: 'settings',
};

const QUICK_ACTIONS: { label: string; icon: IconName; run: () => void }[] = [
  { label: 'AI Workspace', icon: 'chat', run: () => navigate('workspace') },
  { label: 'Search Memory', icon: 'brain', run: () => navigate('memory') },
  { label: 'My Files', icon: 'files', run: () => navigate('files') },
  { label: 'New Note', icon: 'note', run: () => navigate('notes') },
];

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
 * Home is the agent: PRIVIA's orb, a way to talk or type to it, live headlines,
 * what it did recently, quick actions and this computer's status. Every other
 * section stays one click away in the sidebar.
 */
export function Home() {
  const voice = useVoiceAgent();
  const status = useAsync(() => api.voiceAgent(), []);
  const online = appStore.useStore((state) => state.backendOnline);
  const talkRequest = appStore.useStore((state) => state.talkRequest);
  const muteRequest = appStore.useStore((state) => state.muteRequest);
  const reduceMotion = preferencesStore.useStore((state) => state.values.reduce_motion);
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

  const pill = !online
    ? { text: 'Offline', dot: 'bg-danger' }
    : !live
      ? { text: 'System Online', dot: 'bg-ok' }
      : voice.phase === 'starting' || voice.serverState === 'connecting'
        ? { text: 'Connecting', dot: 'bg-brand-hover' }
        : orb === 'muted'
          ? { text: 'Microphone muted', dot: 'bg-caution' }
          : orb === 'speaking'
            ? { text: 'Speaking', dot: 'bg-brand-hover' }
            : orb === 'thinking'
              ? {
                  text: running
                    ? WEB_TOOLS.has(running.name)
                      ? 'Searching the web'
                      : 'Working'
                    : 'Thinking',
                  dot: 'bg-brand-hover',
                }
              : { text: 'Listening', dot: 'bg-brand-hover' };

  const heading = !live
    ? 'Hello, I’m PRIVIA.'
    : orb === 'muted'
      ? 'Microphone muted'
      : orb === 'speaking'
        ? 'Speaking…'
        : orb === 'thinking'
          ? 'Thinking…'
          : 'Listening…';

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

  const heard = live || voice.phase === 'ended' ? lastLine(voice.transcript, 'user') : null;
  const said = live || voice.phase === 'ended' ? lastLine(voice.transcript, 'assistant') : null;

  return (
    <div className="relative h-full overflow-hidden">
      <div className="drag-region absolute inset-x-0 top-0 z-0 h-10" aria-hidden="true" />
      <div className="relative grid h-full grid-cols-1 gap-6 overflow-y-auto px-6 pb-5 pt-4 lg:grid-cols-[minmax(0,1fr)_300px] xl:grid-cols-[minmax(0,1fr)_320px] lg:overflow-hidden">
        <section className="relative flex min-h-[640px] min-w-0 flex-col items-center">
          <div
            className="z-10 flex items-center gap-2 rounded-full border border-brand-line bg-brand-soft px-3.5 py-1.5 text-[0.8rem] text-graphite-100 shadow-[0_0_20px_-6px_rgba(229,72,77,0.6)]"
            aria-live="polite"
          >
            <span className={`h-1.5 w-1.5 rounded-full ${pill.dot}`} />
            {pill.text}
          </div>

          <AgentOrb
            state={orb}
            level={voice.level}
            reduceMotion={reduceMotion}
            className="pointer-events-none -my-2 min-h-[260px] w-full flex-1"
          />

          <h2 className="z-10 text-center text-[1.6rem] font-medium tracking-[-0.01em] text-white">
            {heading}
          </h2>

          <AskBar
            live={live}
            starting={voice.phase === 'starting'}
            muted={voice.muted}
            onTalk={start}
            onEnd={voice.end}
            onMute={voice.toggleMute}
            onSay={voice.say}
          />

          <div className="z-10 mt-12 flex h-[7.5rem] w-full max-w-[560px] flex-col items-center gap-2 overflow-hidden text-center">
            {voice.error ? (
              <p className="text-sm text-danger" role="alert">
                {errorText(voice.error.code, voice.error.message)}{' '}
                {voice.error.code.startsWith('LIVE') || voice.error.code === 'CLOUD_NOT_ALLOWED' ? (
                  <button
                    type="button"
                    className="underline underline-offset-2"
                    onClick={() => navigate('voice')}
                  >
                    Voice settings
                  </button>
                ) : null}
              </p>
            ) : blocked ? (
              <p className="text-sm text-caution" role="alert">
                {blocked}{' '}
                <button
                  type="button"
                  className="underline underline-offset-2"
                  onClick={() => navigate('voice')}
                >
                  Voice settings
                </button>
              </p>
            ) : heard || said ? (
              <>
                {heard ? (
                  <p className="line-clamp-1 text-sm text-graphite-400">“{heard.text}”</p>
                ) : null}
                {said ? (
                  <p className="line-clamp-3 text-[0.95rem] leading-relaxed text-graphite-100">
                    {said.text}
                  </p>
                ) : null}
              </>
            ) : (
              <EngineLine agent={agent} />
            )}
            {sources.length ? (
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

          <div className="z-10 mt-auto flex w-full items-end justify-start pt-4">
            <SystemStatus />
          </div>
        </section>

        <aside className="flex min-w-0 flex-col gap-4 lg:overflow-y-auto lg:pb-1">
          <NewsPanel />
          <ActivityPanel />
          <QuickActions />
        </aside>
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

/** Which engine will hear you, said plainly: on this device, or Google's cloud. */
function EngineLine({ agent }: { agent: VoiceAgentStatus | null | undefined }) {
  if (!agent) return null;
  const cloud = agent.preferences.mode === 'gemini';
  return (
    <p className="text-2xs text-graphite-500">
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

function AskBar({
  live,
  starting,
  muted,
  onTalk,
  onEnd,
  onMute,
  onSay,
}: {
  live: boolean;
  starting: boolean;
  muted: boolean;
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

  return (
    <div className="relative z-10 mt-4 w-full max-w-[520px]">
      <Platform />
      <form
        onSubmit={submit}
        className="relative flex h-[52px] items-center gap-2 rounded-xl border border-brand-line bg-[#14090b]/90 pl-4 pr-2 shadow-[0_0_30px_-6px_rgba(229,72,77,0.6)] focus-within:border-brand-hover"
      >
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={live ? 'Type to PRIVIA…' : 'Ask PRIVIA anything…'}
          aria-label="Ask PRIVIA anything"
          className="min-w-0 flex-1 bg-transparent text-[0.98rem] text-graphite-100 placeholder:text-graphite-500 focus:outline-none"
        />
        {live ? (
          <>
            <button
              type="button"
              onClick={onMute}
              aria-pressed={muted}
              aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
              title={muted ? 'Unmute' : 'Mute'}
              className="btn-icon h-9 w-9"
            >
              <Icon name="mic" className={`h-4 w-4 ${muted ? 'opacity-40' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onEnd}
              aria-label="End conversation"
              title="End conversation"
              className="flex h-9 w-9 items-center justify-center rounded-full bg-[radial-gradient(circle_at_40%_35%,#ff9fa3,#e5484d_55%,#8c1f27)] text-white shadow-[0_0_18px_rgba(229,72,77,0.8)]"
            >
              {starting ? (
                <Spinner className="h-4 w-4" />
              ) : (
                <Icon name="stop" className="h-3.5 w-3.5" />
              )}
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={onTalk}
            aria-label="Talk to PRIVIA"
            title="Talk to PRIVIA"
            className="flex h-9 w-9 items-center justify-center rounded-full bg-[radial-gradient(circle_at_40%_35%,#ff9fa3,#e5484d_55%,#8c1f27)] text-white shadow-[0_0_18px_rgba(229,72,77,0.8)] transition-transform hover:scale-105"
          >
            <Icon name="mic" className="h-4 w-4" />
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
      className="pointer-events-none absolute left-1/2 top-1/2 -z-10 h-[150px] w-[900px] max-w-[160%] -translate-x-1/2 -translate-y-[38%]"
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
          <stop offset="0" stopColor="#e5484d" stopOpacity="0.32" />
          <stop offset="1" stopColor="#e5484d" stopOpacity="0" />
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
            rx={200 + ring * 48}
            ry={24 + ring * 8}
            stroke="#ff6e73"
            strokeOpacity={Math.max(0.08, 0.6 - ring * 0.1)}
            strokeWidth={ring < 2 ? 2 : 1.2}
          />
        ))}
      </g>
    </svg>
  );
}

function Panel({
  title,
  badge,
  action,
  children,
  className = '',
}: {
  title: string;
  badge?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`relative rounded-[14px] border border-brand/40 bg-gradient-to-b from-[#28090d]/60 to-[#12080a]/70 px-4 py-3.5 shadow-[0_0_26px_-10px_rgba(229,72,77,0.55)] ${className}`}
    >
      <header className="mb-2.5 flex items-center justify-between gap-2">
        <h3 className="text-[0.95rem] font-medium text-white">{title}</h3>
        {badge ?? action}
      </header>
      {children}
    </section>
  );
}

function NewsPanel() {
  const enabled = preferencesStore.useStore((state) => state.values.home_news);
  const [items, setItems] = useState<Headline[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const { run, dialog, busy } = useToolRunner();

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

  return (
    <Panel
      title="Daily News & Tech"
      badge={
        enabled ? (
          <button
            type="button"
            onClick={() => void load(true)}
            title="Refresh headlines"
            className="flex items-center gap-1.5 rounded-full border border-brand-line px-2.5 py-0.5 text-2xs text-[#ffb3b6] hover:bg-brand-soft"
          >
            {busy ? (
              <Spinner className="h-3 w-3" />
            ) : (
              <span className="h-1.5 w-1.5 rounded-full bg-[#e5484d] shadow-[0_0_8px_#e5484d]" />
            )}
            Live
          </button>
        ) : undefined
      }
    >
      {!enabled ? (
        <div className="text-[0.8rem] leading-relaxed text-graphite-400">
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
        <p className="text-[0.8rem] text-graphite-400">{failed}</p>
      ) : items === null ? (
        <div className="space-y-3 py-1">
          {[0, 1, 2].map((row) => (
            <div key={row} className="h-9 animate-pulse rounded-md bg-white/[0.04]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <p className="text-[0.8rem] text-graphite-400">No headlines right now.</p>
      ) : (
        <ul className="space-y-1">
          {items.slice(0, 4).map((item) => (
            <li key={item.url}>
              <button
                type="button"
                onClick={() => void openExternal(item.url)}
                className="flex w-full gap-2.5 rounded-lg px-1 py-1.5 text-left hover:bg-white/[0.03]"
                title={item.summary || item.title}
              >
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#e5484d] shadow-[0_0_8px_#e5484d]" />
                <span className="min-w-0">
                  <span className="line-clamp-2 text-[0.82rem] leading-snug text-graphite-100">
                    {item.title}
                  </span>
                  <span className="mt-0.5 block text-2xs text-graphite-500">
                    {item.source}
                    {item.published ? ` · ${formatRelative(item.published)}` : ''}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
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
      action={
        <button
          type="button"
          onClick={() => navigate('activity')}
          className="text-2xs text-[#e5767a] hover:text-[#ffb3b6]"
        >
          View all →
        </button>
      }
    >
      {activity.loading && !activity.data ? (
        <div className="h-16 animate-pulse rounded-md bg-white/[0.04]" />
      ) : items.length === 0 ? (
        <p className="text-[0.8rem] text-graphite-500">What PRIVIA does for you will show here.</p>
      ) : (
        <ul>
          {items.map((item, index) => (
            <li
              key={item.id}
              className={`flex items-center gap-2.5 py-1.5 text-[0.8rem] ${
                index ? 'border-t border-white/[0.04]' : ''
              }`}
            >
              <Icon
                name={KIND_ICON[item.kind]}
                className={`h-3.5 w-3.5 shrink-0 ${item.failed ? 'text-danger' : 'text-graphite-400'}`}
              />
              <span className="min-w-0 flex-1 truncate text-graphite-200">{item.text}</span>
              <span className="shrink-0 text-2xs text-graphite-500">
                {formatRelative(item.when)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function QuickActions() {
  return (
    <Panel title="Quick Actions">
      <div className="grid grid-cols-2 gap-2">
        {QUICK_ACTIONS.map((action) => (
          <button
            key={action.label}
            type="button"
            onClick={action.run}
            className="flex items-center gap-2 rounded-lg border border-brand/40 bg-brand-soft px-2.5 py-2 text-left text-[0.78rem] text-graphite-100 transition-colors hover:border-brand-hover hover:bg-brand/20"
          >
            <Icon name={action.icon} className="h-3.5 w-3.5 shrink-0 text-[#ff9fa3]" />
            <span className="truncate">{action.label}</span>
          </button>
        ))}
      </div>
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
            stroke="#e5484d"
            strokeWidth="5"
            strokeLinecap="round"
            strokeDasharray={`${(circumference * shown) / 100} ${circumference}`}
            style={{ filter: 'drop-shadow(0 0 4px #e5484d)', transition: 'stroke-dasharray 0.6s' }}
          />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[0.8rem] font-medium text-white">
          {value === null ? '–' : `${Math.round(value)}%`}
        </span>
      </div>
      <span className="mt-1 text-2xs text-graphite-400">{label}</span>
    </div>
  );
}

function SystemStatus() {
  const [data, setData] = useState<SystemPerformance | null>(null);
  const status = statusStore.useStore((state) => state.status);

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

  const local = status?.models.local;
  return (
    <Panel title="System Status" className="w-[260px]">
      <div className="flex justify-between">
        <Ring label="CPU" value={data?.cpu_percent ?? null} />
        <Ring label="RAM" value={data?.memory_percent ?? null} />
        <Ring label="Storage" value={data?.storage.percent ?? null} />
      </div>
      <p className="mt-2.5 flex items-center gap-2 text-2xs text-graphite-300">
        <span
          className={`h-1.5 w-1.5 rounded-full ${data?.network_connected === false ? 'bg-caution' : 'bg-ok'}`}
        />
        {data?.network_connected === false ? 'Offline' : 'Network'} ·{' '}
        {local?.available ? 'local model ready' : 'offline planner'}
      </p>
    </Panel>
  );
}
