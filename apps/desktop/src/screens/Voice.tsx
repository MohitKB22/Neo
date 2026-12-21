import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { useVoiceAgent, type TranscriptLine } from '@/hooks/useVoiceAgent';
import { api, ApiRequestError } from '@/lib/api';
import { openExternal } from '@/lib/connection';
import { navigate, pushToast } from '@/lib/store';
import type { VoiceAgentStatus, VoiceMode, VoicePreferences, VoiceServerState } from '@/lib/types';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import {
  Chip,
  Dot,
  ErrorState,
  Icon,
  Notice,
  Page,
  Section,
  Segmented,
  SkeletonList,
  Spinner,
  Toggle,
} from '@/components/primitives';

const STATE_LABELS: Record<VoiceServerState, string> = {
  idle: 'Ready when you are',
  connecting: 'Connecting',
  listening: 'Listening',
  processing: 'Thinking',
  speaking: 'Speaking',
  interrupted: 'Listening',
  disconnected: 'Session ended',
  error: 'Stopped',
};

const MODE_OPTIONS: { value: VoiceMode; label: string }[] = [
  { value: 'local', label: 'On this device' },
  { value: 'gemini', label: 'Gemini Live' },
];

/**
 * Voice: a live spoken conversation with PRIVIA.
 *
 * Two engines. On this device, speech is recognised and spoken locally and the
 * normal agent answers. Gemini Live is Google's real-time voice model, reached
 * through PRIVIA's engine so the API key never enters this window. Actions go
 * through the same permissions and approvals as typed chat either way.
 */
export function Voice() {
  const status = useAsync(() => api.voiceAgent(), []);
  const [state, setState] = useState<VoiceAgentStatus | null>(null);
  const data = state ?? status.data;
  const voice = useVoiceAgent();
  const live = voice.phase === 'starting' || voice.phase === 'live';

  const save = async (patch: Partial<VoicePreferences>) => {
    try {
      setState(await api.updateVoiceAgent(patch));
    } catch (caught) {
      pushToast({
        kind: 'error',
        title: 'Could not save that',
        detail: caught instanceof Error ? caught.message : undefined,
      });
    }
  };

  if (status.loading && !data) {
    return (
      <Page>
        <SkeletonList rows={4} />
      </Page>
    );
  }
  if (status.error || !data) {
    return (
      <Page>
        <ErrorState
          title="Voice settings are not available"
          detail={status.error?.message}
          onRetry={status.reload}
        />
      </Page>
    );
  }

  const mode = data.preferences.mode;
  const ready = mode === 'local' ? data.local.available : data.gemini.allowed;

  return (
    <Page
      width="max-w-6xl"
      intro="Talk to PRIVIA. It listens, answers out loud, and can act for you. Anything that changes your files or runs a command still waits for your approval on screen."
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-5">
          <section className="panel flex flex-col items-center px-6 py-8">
            <div className="mb-6 flex w-full flex-wrap items-center justify-between gap-3">
              <Segmented
                label="Voice engine"
                value={mode}
                options={MODE_OPTIONS}
                onChange={(next) => {
                  if (!live) void save({ mode: next });
                }}
              />
              <EngineChip mode={voice.info?.mode ?? mode} info={voice.info} status={data} />
            </div>

            <VoiceOrb
              level={voice.level}
              state={live ? voice.serverState : 'idle'}
              speaking={voice.speaking}
              muted={voice.muted}
            />
            <p className="mt-5 text-sm font-medium text-graphite-100" aria-live="polite">
              {live
                ? voice.muted
                  ? 'Microphone muted'
                  : voice.speaking
                    ? 'Speaking'
                    : STATE_LABELS[voice.serverState]
                : voice.phase === 'ended'
                  ? 'Session ended'
                  : STATE_LABELS.idle}
            </p>
            <p className="mt-1 h-5 text-sm text-graphite-500">{live ? (voice.status ?? '') : ''}</p>

            <div className="mt-5 flex flex-wrap items-center justify-center gap-2">
              {live ? (
                <>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={voice.toggleMute}
                    aria-pressed={voice.muted}
                  >
                    <Icon name="mic" className="h-4 w-4" />
                    {voice.muted ? 'Unmute' : 'Mute'}
                  </button>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={voice.interrupt}
                    disabled={!voice.speaking}
                  >
                    <Icon name="stop" className="h-4 w-4" />
                    Stop talking
                  </button>
                  <button type="button" className="btn-danger" onClick={voice.end}>
                    <Icon name="x" className="h-4 w-4" />
                    End
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn-primary px-5"
                  disabled={!ready}
                  onClick={() => void voice.start(mode)}
                >
                  <Icon name="mic" className="h-4 w-4" />
                  {voice.phase === 'ended' ? 'Start again' : 'Start talking'}
                </button>
              )}
            </div>
            {!live && !ready ? (
              <p className="mt-3 max-w-md text-center text-sm text-graphite-500">
                {mode === 'local'
                  ? 'On-device speech recognition is not installed in this build. Use Gemini Live, or type in the AI Workspace.'
                  : data.gemini.reason}
              </p>
            ) : null}
          </section>

          {voice.error ? (
            <ErrorState
              title={errorTitle(voice.error.code)}
              detail={voice.error.message}
              code={voice.error.code}
            />
          ) : null}
          {voice.error &&
          voice.info?.mode !== 'local' &&
          mode === 'gemini' &&
          data.local.available ? (
            <button
              type="button"
              className="btn-ghost"
              onClick={() => {
                void save({ mode: 'local' });
                voice.clearError();
              }}
            >
              Switch to on-device voice
            </button>
          ) : null}
          {voice.notices
            // The free-tier notice is already on screen beside the settings.
            .filter((notice) => notice !== data.gemini.notice || mode !== 'gemini')
            .map((notice, index) => (
              <Notice
                key={`${index}-${notice}`}
                tone={notice.includes('Google') ? 'caution' : 'info'}
              >
                {notice}
              </Notice>
            ))}

          <Conversation lines={voice.transcript} live={live} onSay={voice.say} />
        </div>

        <aside className="space-y-5">
          {mode === 'gemini' ? (
            <GeminiSettings data={data} disabled={live} onSave={save} />
          ) : (
            <LocalSettings data={data} />
          )}
          {voice.tools.length ? (
            <Section title="What PRIVIA did">
              <ul className="space-y-2">
                {voice.tools.map((tool) => (
                  <li key={tool.id} className="flex items-center justify-between gap-2 text-sm">
                    <span className="truncate font-mono text-2xs text-graphite-300">
                      {tool.name}
                    </span>
                    <Chip tone={toolTone(tool.status)}>{tool.status.replace(/_/g, ' ')}</Chip>
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
        </aside>
      </div>

      {voice.confirmation ? (
        <ConfirmDialog
          request={voice.confirmation}
          onApprove={voice.approve}
          onReject={voice.reject}
        />
      ) : null}
    </Page>
  );
}

function errorTitle(code: string): string {
  if (code === 'MIC_DENIED' || code === 'MIC_UNAVAILABLE') return 'The microphone is not available';
  if (code === 'LIVE_QUOTA') return 'Gemini Live’s limit is reached';
  if (code === 'LIVE_AUTH') return 'Google did not accept the key';
  if (code === 'CLOUD_NOT_ALLOWED') return 'Gemini Live needs cloud permission';
  if (code === 'STT_UNAVAILABLE') return 'On-device speech recognition is missing';
  return 'The voice session stopped';
}

function toolTone(status: string): 'ok' | 'danger' | 'caution' | 'neutral' {
  if (status === 'done') return 'ok';
  if (status === 'failed') return 'danger';
  if (status === 'awaiting_confirmation') return 'caution';
  return 'neutral';
}

function EngineChip({
  mode,
  info,
  status,
}: {
  mode: VoiceMode;
  info: ReturnType<typeof useVoiceAgent>['info'];
  status: VoiceAgentStatus;
}) {
  if (mode === 'local') {
    return (
      <Chip tone="ok" title="Speech is recognised and spoken on this computer">
        <Icon name="lock" className="h-3 w-3" />
        On this device
      </Chip>
    );
  }
  return (
    <Chip tone="caution" title="Your voice is sent to Google while the session runs">
      <Icon name="cloud" className="h-3 w-3" />
      {info?.model ?? status.preferences.live_model}
    </Chip>
  );
}

/** The animated centre of the screen. Grows with the voice level. */
function VoiceOrb({
  level,
  state,
  speaking,
  muted,
}: {
  level: number;
  state: VoiceServerState;
  speaking: boolean;
  muted: boolean;
}) {
  const active = state !== 'idle' && state !== 'disconnected' && state !== 'error';
  const scale = 1 + Math.min(level, 1) * 0.35;
  const thinking = state === 'processing' || state === 'connecting';
  return (
    <div className="relative flex h-56 w-56 items-center justify-center" aria-hidden>
      <div
        className={`absolute inset-0 rounded-full border border-brand-line ${
          active && !muted ? 'animate-pulse-soft' : 'opacity-30'
        }`}
      />
      <div
        className="absolute inset-6 rounded-full transition-transform duration-100"
        style={{
          transform: `scale(${active ? scale : 1})`,
          background:
            'radial-gradient(circle at 35% 30%, rgb(var(--c-accent-hi) / 0.95) 0%, rgb(var(--c-accent-strong) / 0.9) 38%, rgb(var(--c-accent-deep) / 0.95) 75%, rgb(var(--c-accent-ink)) 100%)',
          boxShadow: active
            ? `0 0 ${40 + level * 80}px ${8 + level * 24}px rgb(var(--c-accent) / ${speaking ? 0.55 : 0.35})`
            : '0 0 30px 4px rgb(var(--c-accent) / 0.15)',
          opacity: muted ? 0.45 : 1,
        }}
      />
      {thinking ? (
        <div className="absolute inset-3 animate-spin rounded-full border-2 border-transparent border-t-graphite-200/60" />
      ) : null}
      <Icon name="mic" className="relative h-8 w-8 text-graphite-100/90" />
    </div>
  );
}

function Conversation({
  lines,
  live,
  onSay,
}: {
  lines: TranscriptLine[];
  live: boolean;
  onSay: (text: string) => void;
}) {
  const [draft, setDraft] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' });
  }, [lines]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!draft.trim()) return;
    onSay(draft);
    setDraft('');
  };

  return (
    <Section
      title="Conversation"
      description="What you said and what PRIVIA answered. Saved with your other conversations on this computer."
    >
      {lines.length === 0 ? (
        <p className="text-sm text-graphite-500">
          {live ? 'Say something. PRIVIA is listening.' : 'Nothing said yet.'}
        </p>
      ) : (
        <ol className="max-h-[22rem] space-y-3 overflow-y-auto pr-1">
          {lines.map((line) => (
            <li
              key={line.id}
              className={`flex ${line.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              <p
                className={`max-w-[80%] rounded-xl px-3 py-2 text-sm ${
                  line.role === 'user'
                    ? 'bg-graphite-800 text-graphite-100'
                    : 'border border-brand-line bg-brand-soft text-graphite-100'
                } ${line.final ? '' : 'opacity-75'}`}
              >
                {line.text}
              </p>
            </li>
          ))}
          <div ref={endRef} />
        </ol>
      )}
      {live ? (
        <form onSubmit={submit} className="mt-4 flex gap-2">
          <input
            className="field"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Or type here"
            aria-label="Type to PRIVIA"
            maxLength={4000}
          />
          <button type="submit" className="btn-ghost" disabled={!draft.trim()}>
            <Icon name="send" className="h-4 w-4" />
            Send
          </button>
        </form>
      ) : null}
    </Section>
  );
}

function LocalSettings({ data }: { data: VoiceAgentStatus }) {
  return (
    <Section title="On this device" description="Nothing you say leaves this computer.">
      <ul className="space-y-3 text-sm">
        <li className="flex items-start gap-2">
          <Dot tone={data.local.available ? 'ok' : 'bad'} />
          <span className="-mt-1 text-graphite-300">
            Speech recognition: {data.local.available ? 'ready (Whisper)' : 'not installed'}
            {!data.local.available && data.local.detail ? (
              <span className="mt-0.5 block text-graphite-500">{data.local.detail}</span>
            ) : null}
          </span>
        </li>
        <li className="flex items-start gap-2">
          <Dot tone={data.local.speech_output ? 'ok' : 'warn'} />
          <span className="-mt-1 text-graphite-300">
            Spoken replies: {data.local.speech_output ? 'system voice' : 'text only'}
          </span>
        </li>
      </ul>
      <p className="mt-4 text-sm text-graphite-500">
        Answers come from your normal AI routing, so they use the local model when it is running.
        Wear headphones if PRIVIA hears itself.
      </p>
    </Section>
  );
}

function GeminiSettings({
  data,
  disabled,
  onSave,
}: {
  data: VoiceAgentStatus;
  disabled: boolean;
  onSave: (patch: Partial<VoicePreferences>) => Promise<void>;
}) {
  const [models, setModels] = useState<string[] | null>(null);
  const [checking, setChecking] = useState(false);
  const prefs = data.preferences;
  const options = Array.from(
    new Set([prefs.live_model, ...data.gemini.free_tier_models, ...(models ?? [])]),
  );

  const check = async () => {
    setChecking(true);
    try {
      setModels((await api.voiceAgentModels()).models);
    } catch (caught) {
      pushToast({
        kind: 'error',
        title: 'Could not list models',
        detail: caught instanceof ApiRequestError ? caught.message : undefined,
      });
    } finally {
      setChecking(false);
    }
  };

  const steps: { done: boolean; label: string; action: () => void; button: string }[] = [
    {
      done: data.gemini.key_configured,
      label: 'Gemini key saved, Gemini chosen as cloud model',
      action: () => navigate('models'),
      button: 'AI Model Hub',
    },
    {
      done: data.gemini.cloud_processing,
      label: 'Cloud processing turned on',
      action: () => navigate('privacy'),
      button: 'Privacy',
    },
    {
      done: data.gemini.cloud_inference,
      label: 'Cloud inference allowed',
      action: () => navigate('privacy'),
      button: 'Privacy',
    },
  ];

  return (
    <>
      <Section
        title="Gemini Live"
        description="Google’s real-time voice model. Your voice goes to Google while a session runs."
      >
        <ol className="space-y-3">
          {steps.map((step) => (
            <li key={step.label} className="flex items-center justify-between gap-3 text-sm">
              <span className="flex items-center gap-2 text-graphite-300">
                <Icon
                  name={step.done ? 'check' : 'alert'}
                  className={`h-4 w-4 shrink-0 ${step.done ? 'text-ok' : 'text-caution'}`}
                />
                {step.label}
              </span>
              {step.done ? null : (
                <button type="button" className="btn-quiet text-xs" onClick={step.action}>
                  {step.button}
                </button>
              )}
            </li>
          ))}
        </ol>
        {!data.gemini.key_configured ? (
          <p className="mt-3 text-sm text-graphite-500">
            Get a free key at{' '}
            <button
              type="button"
              className="underline decoration-brand-line underline-offset-2 hover:decoration-brand"
              onClick={() => void openExternal('https://aistudio.google.com/apikey')}
            >
              aistudio.google.com/apikey
            </button>{' '}
            and paste it in AI Model Hub, never in a chat.
          </p>
        ) : null}
        <div className="mt-4 space-y-3">
          <Notice tone="caution">{data.gemini.notice}</Notice>
          <p className="text-sm text-graphite-500">
            Cloud processing is one switch for all of PRIVIA: while it is on, typed chat may also
            use Gemini when no local model is running.
          </p>
        </div>
      </Section>

      <Section title="Session settings">
        <label className="label" htmlFor="voice-model">
          Model
        </label>
        <div className="mt-1 flex gap-2">
          <select
            id="voice-model"
            className="field"
            value={prefs.live_model}
            disabled={disabled}
            onChange={(event) => void onSave({ live_model: event.target.value })}
          >
            {options.map((model) => (
              <option key={model} value={model}>
                {model}
                {data.gemini.free_tier_models.includes(model) ? ' (free tier)' : ''}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn-ghost shrink-0"
            onClick={() => void check()}
            disabled={!data.gemini.key_configured || checking}
            title="Ask Google which live models this key can use"
          >
            {checking ? <Spinner /> : <Icon name="refresh" className="h-4 w-4" />}
          </button>
        </div>

        <label className="label mt-4 block" htmlFor="voice-voice">
          Voice
        </label>
        <select
          id="voice-voice"
          className="field mt-1"
          value={prefs.live_voice ?? ''}
          disabled={disabled}
          onChange={(event) => void onSave({ live_voice: event.target.value })}
        >
          <option value="">Google’s default</option>
          {data.gemini.voices.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>

        <div className="mt-3 border-t border-graphite-800">
          <Toggle
            checked={prefs.live_web || prefs.live_tools}
            disabled={disabled || prefs.live_tools}
            onChange={(next) => void onSave({ live_web: next })}
            label="Web and news lookups"
            description="Gemini can search the web and read the latest headlines through PRIVIA, so it answers about current events with sources. It cannot see your files or notes this way."
          />
          <Toggle
            checked={prefs.live_tools}
            disabled={disabled}
            onChange={(next) => void onSave({ live_tools: next })}
            label="Let Gemini use PRIVIA’s tools"
            description="Files, notes, commands and apps, within the permissions you granted. What a tool returns is sent to Google. Actions still wait for your approval."
            tone="caution"
          />
        </div>
      </Section>
    </>
  );
}
