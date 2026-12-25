import { type FormEvent, useState } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { api } from '@/lib/api';
import { openExternal } from '@/lib/connection';
import { navigate, pushToast } from '@/lib/store';
import { refreshStatus } from '@/lib/status';
import type {
  CloudProvider,
  ModelHubState,
  ModelInfo,
  ProviderModel,
  RoutingMode,
} from '@/lib/types';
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
} from '@/components/primitives';

/**
 * AI Model Hub: which model answers, and where data goes when it does.
 *
 * Keys are typed here once and sent to the local backend, which stores them in
 * the keychain or the encrypted local store. No response contains a key, so
 * this screen never holds one after the form is cleared.
 */
export function ModelHub() {
  const hub = useAsync(() => api.modelHub(), []);
  const [state, setState] = useState<ModelHubState | null>(null);
  const data = state ?? hub.data;

  const apply = (next: ModelHubState) => {
    setState(next);
    void refreshStatus();
  };

  if (hub.error && !data) {
    return (
      <Page width="max-w-4xl">
        <ErrorState
          title="Could not load AI Model Hub"
          detail={hub.error.message}
          onRetry={hub.reload}
        />
      </Page>
    );
  }

  return (
    <Page
      width="max-w-4xl"
      intro="Choose which model answers. Local models run on this computer. Cloud models are optional: they stay unused until you turn on cloud processing and allow it, and each one says where your messages would go."
    >
      {!data ? (
        <SkeletonList rows={5} />
      ) : (
        <>
          <RightNow data={data} />
          <Routing data={data} onChange={apply} />
          <Section
            title="Cloud providers"
            description="Add a key only for the providers you want. Keys are stored in your keychain or Neo's encrypted local store, never in the database, logs or exports."
          >
            <ul className="space-y-3">
              {data.providers.map((provider) => (
                <ProviderCard
                  key={provider.id}
                  provider={provider}
                  cloudEnabled={data.cloud_enabled}
                  onChange={apply}
                />
              ))}
            </ul>
          </Section>
        </>
      )}
    </Page>
  );
}

function RightNow({ data }: { data: ModelHubState }) {
  const selected = data.providers.find((p) => p.id === data.routing.cloud_provider);
  const cloudReady = data.cloud_enabled && data.cloud_permission && Boolean(selected?.configured);
  return (
    <section className="panel grid gap-px overflow-hidden bg-graphite-800 sm:grid-cols-3">
      <Fact
        label="On this computer"
        tone="ok"
        value={
          data.local.provider === 'ollama' || data.local.provider === 'lmstudio'
            ? `${data.local.label} · ${data.local.model}`
            : 'Offline planner'
        }
        detail="Nothing leaves the machine."
      />
      <Fact
        label="Cloud processing"
        tone={data.cloud_enabled ? 'warn' : 'idle'}
        value={data.cloud_enabled ? 'On' : 'Off'}
        detail={
          data.cloud_enabled
            ? data.cloud_permission
              ? 'Allowed for cloud models.'
              : 'On, but the cloud permission is not granted.'
            : 'No message is sent to any provider.'
        }
        action={
          <button
            type="button"
            className="btn-quiet h-7 px-2 text-xs"
            onClick={() => navigate('privacy')}
          >
            Privacy Center
            <Icon name="arrowRight" className="h-3.5 w-3.5" />
          </button>
        }
      />
      <Fact
        label="Cloud model"
        tone={cloudReady ? 'warn' : 'idle'}
        value={
          selected ? `${selected.label} · ${selected.model || 'choose a model'}` : 'None chosen'
        }
        detail={
          !selected
            ? 'Add a key below to choose one.'
            : cloudReady
              ? data.routing.mode === 'selected'
                ? 'Answers every request.'
                : 'Used only if the local model is unavailable.'
              : 'Not used while cloud processing is off or not allowed.'
        }
      />
    </section>
  );
}

function Fact({
  label,
  value,
  detail,
  tone,
  action,
}: {
  label: string;
  value: string;
  detail: string;
  tone: 'ok' | 'warn' | 'idle';
  action?: React.ReactNode;
}) {
  return (
    <div className="bg-graphite-850 p-4">
      <p className="label">{label}</p>
      <p className="mt-2 flex items-center gap-2 text-sm font-medium text-graphite-100">
        <Dot tone={tone} />
        <span className="truncate">{value}</span>
      </p>
      <p className="mt-1 text-xs text-graphite-500">{detail}</p>
      {action ? <div className="-ml-2 mt-2">{action}</div> : null}
    </div>
  );
}

function Routing({
  data,
  onChange,
}: {
  data: ModelHubState;
  onChange: (next: ModelHubState) => void;
}) {
  const [busy, setBusy] = useState(false);
  const configured = data.providers.filter((p) => p.configured);
  const backups = data.routing.fallback;
  const candidates = configured.filter((p) => p.id !== data.routing.cloud_provider);

  const save = async (patch: Parameters<typeof api.setRouting>[0]) => {
    setBusy(true);
    try {
      onChange(await api.setRouting(patch));
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Not saved', detail: (caught as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const toggleBackup = (id: string, on: boolean) =>
    void save({ fallback: on ? [...backups, id] : backups.filter((b) => b !== id) });

  const move = (id: string, step: -1 | 1) => {
    const index = backups.indexOf(id);
    const target = index + step;
    const other = backups[target];
    if (index < 0 || other === undefined) return;
    const order = [...backups];
    order[index] = other;
    order[target] = id;
    void save({ fallback: order });
  };

  return (
    <Section
      title="Routing"
      description="When Neo uses the cloud model. Both options need cloud processing on and the cloud permission granted; without them every request stays on this computer."
      action={busy ? <Spinner /> : undefined}
    >
      <Segmented<RoutingMode>
        label="Routing mode"
        value={data.routing.mode}
        onChange={(mode) => void save({ mode })}
        options={[
          { value: 'local_first', label: 'Local first' },
          { value: 'selected', label: 'Use the cloud model' },
        ]}
      />
      <p className="mt-2 text-sm text-graphite-400">
        {data.routing.mode === 'local_first'
          ? 'Your local model answers whenever it is running. The cloud model is used only when it is not.'
          : 'The cloud model you chose answers every request. If it is not allowed right now, the request stays local.'}
      </p>

      <div className="mt-5">
        <p className="label mb-1">Backups when the cloud model fails</p>
        <p className="mb-3 text-sm text-graphite-500">
          Off unless you tick them. If the cloud model runs out of quota, is rate limited or rejects
          its key, Neo tries these in order, then your local model, and tells you each time. It
          never picks a provider for you.
        </p>
        {candidates.length === 0 ? (
          <p className="text-xs text-graphite-500">
            Add a key for a second provider to use it as a backup.
          </p>
        ) : (
          <ul className="space-y-1.5">
            {candidates.map((provider) => {
              const position = backups.indexOf(provider.id);
              const on = position >= 0;
              return (
                <li
                  key={provider.id}
                  className="flex items-center gap-3 rounded-lg border border-graphite-800 px-3 py-2"
                >
                  <input
                    id={`backup-${provider.id}`}
                    type="checkbox"
                    checked={on}
                    disabled={busy}
                    onChange={(event) => toggleBackup(provider.id, event.target.checked)}
                    className="h-4 w-4 accent-brand"
                  />
                  <label
                    htmlFor={`backup-${provider.id}`}
                    className="flex-1 text-sm text-graphite-200"
                  >
                    {provider.label}
                    <span className="ml-2 font-mono text-xs text-graphite-500">
                      {provider.model}
                    </span>
                  </label>
                  {on ? (
                    <span className="flex items-center gap-1">
                      <Chip>#{position + 1}</Chip>
                      <button
                        type="button"
                        className="btn-icon h-7 w-7"
                        aria-label={`Move ${provider.label} up`}
                        disabled={busy || position === 0}
                        onClick={() => move(provider.id, -1)}
                      >
                        <Icon name="chevronLeft" className="h-3.5 w-3.5 rotate-90" />
                      </button>
                      <button
                        type="button"
                        className="btn-icon h-7 w-7"
                        aria-label={`Move ${provider.label} down`}
                        disabled={busy || position === backups.length - 1}
                        onClick={() => move(provider.id, 1)}
                      >
                        <Icon name="chevronRight" className="h-3.5 w-3.5 rotate-90" />
                      </button>
                    </span>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Section>
  );
}

function ProviderCard({
  provider,
  cloudEnabled,
  onChange,
}: {
  provider: CloudProvider;
  cloudEnabled: boolean;
  onChange: (next: ModelHubState) => void;
}) {
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [health, setHealth] = useState<ModelInfo | null>(null);
  const [models, setModels] = useState<ProviderModel[] | null>(null);

  const run = async <T,>(label: string, action: () => Promise<T>): Promise<T | null> => {
    setBusy(label);
    try {
      return await action();
    } catch (caught) {
      pushToast({ kind: 'error', title: provider.label, detail: (caught as Error).message });
      return null;
    } finally {
      setBusy(null);
    }
  };

  const saveKey = async (event: FormEvent) => {
    event.preventDefault();
    const value = key.trim();
    if (!value) return;
    const next = await run('save', () => api.saveProviderKey(provider.id, value));
    // Clear the field either way: the key should not linger in the page.
    setKey('');
    if (next) {
      onChange(next);
      pushToast({
        kind: 'success',
        title: `${provider.label} key saved`,
        detail: 'Use Test to check it. Nothing is sent until cloud processing is on.',
      });
    }
  };

  const test = async () => {
    const result = await run('test', () => api.testProvider(provider.id));
    if (result) {
      setHealth(result.health);
      setModels(result.models);
      const refreshed = await api.modelHub().catch(() => null);
      if (refreshed) onChange(refreshed);
    }
  };

  const chooseModel = async (model: string) => {
    const next = await run('model', () => api.setProviderModel(provider.id, model));
    if (next) onChange(next);
  };

  const select = async () => {
    const next = await run('select', () => api.setRouting({ cloud_provider: provider.id }));
    if (next) onChange(next);
  };

  const remove = async () => {
    const next = await run('remove', () => api.removeProviderKey(provider.id));
    if (next) {
      setHealth(null);
      setModels(null);
      onChange(next);
    }
  };

  return (
    <li className="rounded-xl border border-graphite-700/70 bg-graphite-900/60 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-graphite-100">
            <Icon name="cloud" className="h-4 w-4 text-graphite-400" />
            {provider.label}
            {provider.tags.map((tag) => (
              <Chip key={tag}>{tag}</Chip>
            ))}
          </p>
          <p className="mt-1.5 max-w-2xl text-sm text-graphite-400">{provider.privacy_note}</p>
          <p className="mt-1 max-w-2xl text-xs text-graphite-500">{provider.limits_note}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {provider.selected ? <Chip tone="brand">Cloud model</Chip> : null}
          {provider.fallback ? <Chip>Backup</Chip> : null}
          {provider.configured ? (
            <Chip tone="ok">
              <Icon name="key" className="h-3 w-3" />
              {provider.key_source === 'environment' ? 'Key from .env' : 'Key saved'}
            </Chip>
          ) : (
            <Chip>Not set up</Chip>
          )}
        </div>
      </div>

      {provider.warning ? (
        <div className="mt-3">
          <Notice tone="caution">{provider.warning}</Notice>
        </div>
      ) : null}

      {!provider.configured ? (
        <form onSubmit={(event) => void saveKey(event)} className="mt-3 flex flex-wrap gap-2">
          <input
            className="field min-w-[16rem] flex-1 font-mono"
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder={`Paste your ${provider.label} API key`}
            aria-label={`${provider.label} API key`}
            value={key}
            onChange={(event) => setKey(event.target.value)}
          />
          <button type="submit" className="btn-primary" disabled={busy !== null || !key.trim()}>
            {busy === 'save' ? <Spinner className="h-3.5 w-3.5" /> : 'Save key'}
          </button>
          <button
            type="button"
            className="btn-quiet text-xs"
            onClick={() => void openExternal(provider.key_url)}
          >
            Get a key
            <Icon name="arrowRight" className="h-3.5 w-3.5" />
          </button>
        </form>
      ) : (
        <div className="mt-3 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs text-graphite-500" htmlFor={`model-${provider.id}`}>
              Model
            </label>
            {models && models.length ? (
              <select
                id={`model-${provider.id}`}
                className="field w-auto min-w-[16rem] font-mono text-xs"
                value={provider.model}
                disabled={busy !== null}
                onChange={(event) => void chooseModel(event.target.value)}
              >
                {models.some((m) => m.id === provider.model) ? null : (
                  <option value={provider.model}>{provider.model || 'Choose a model'}</option>
                )}
                {models.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.id}
                    {model.free ? ' (free)' : ''}
                  </option>
                ))}
              </select>
            ) : (
              <span className="font-mono text-xs text-graphite-200">
                {provider.model || 'Test the key to choose a model'}
              </span>
            )}
            <span className="ml-auto flex flex-wrap gap-2">
              <button
                type="button"
                className="btn-ghost h-8 text-xs"
                disabled={busy !== null}
                onClick={() => void test()}
                title="Checks the key by listing models. No message is sent."
              >
                {busy === 'test' ? <Spinner className="h-3.5 w-3.5" /> : 'Test key'}
              </button>
              {!provider.selected ? (
                <button
                  type="button"
                  className="btn-ghost h-8 text-xs"
                  disabled={busy !== null}
                  onClick={() => void select()}
                >
                  Make this the cloud model
                </button>
              ) : null}
              {provider.key_source === 'secret_store' ? (
                <button
                  type="button"
                  className="btn-danger h-8 text-xs"
                  disabled={busy !== null}
                  onClick={() => void remove()}
                >
                  Remove key
                </button>
              ) : null}
            </span>
          </div>
          {health ? <HealthLine health={health} /> : null}
          {provider.selected && !cloudEnabled ? (
            <p className="text-xs text-graphite-500">
              Cloud processing is off, so this model is not used yet.
            </p>
          ) : null}
        </div>
      )}
    </li>
  );
}

function HealthLine({ health }: { health: ModelInfo }) {
  const quota = health.quota ? Object.entries(health.quota) : [];
  return (
    <div className="rounded-lg border border-graphite-800 bg-graphite-900 px-3 py-2 text-xs">
      <p className="flex items-center gap-2 text-graphite-300">
        <Dot tone={health.available ? 'ok' : 'bad'} />
        {health.detail}
        {health.latency_ms != null ? (
          <span className="text-graphite-500">· {health.latency_ms} ms</span>
        ) : null}
      </p>
      {quota.length ? (
        <p className="mt-1 text-graphite-500">
          Reported by the provider:{' '}
          {quota.map(([name, value]) => `${name.replace(/_/g, ' ')} ${String(value)}`).join(' · ')}
        </p>
      ) : null}
    </div>
  );
}
