/**
 * Settings › Memory: everything Neo remembers, in one place.
 *
 * What you told Neo, suggestions waiting for Keep / Edit / Dismiss, past
 * conversations it can search, and what your databases and files mean.
 * Memories stay on this computer and only the local model uses them; nothing
 * about memory appears as a card in conversations.
 */

import { useMemo, useState } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { api } from '@/lib/api';
import { formatRelative } from '@/lib/format';
import { pushToast } from '@/lib/store';
import type { MemoryItem, MemoryKind, MemoryOverview, MemorySettings } from '@/lib/types';
import {
  Chip,
  EmptyState,
  ErrorState,
  Icon,
  Page,
  Section,
  SkeletonList,
  Spinner,
  Toggle,
} from '@/components/primitives';

const KIND_LABEL: Record<MemoryKind, string> = {
  about_you: 'About you',
  preference: 'Preference',
  data: 'Databases & files',
};

type Filter = 'all' | MemoryKind | 'restored';

function provenance(memory: MemoryItem): string {
  const when = formatRelative(memory.created_at);
  const where = memory.conversation ? ` in “${memory.conversation}”` : '';
  const base =
    memory.status === 'suggested'
      ? `Noticed${where} · ${when}`
      : memory.source === 'told'
        ? `You told Neo · ${when}`
        : memory.source === 'suggested'
          ? `Suggested by Neo, you said yes · ${when}`
          : memory.source === 'added'
            ? `Added in Settings · ${when}`
            : 'Restored from PRIVIA 2.0';
  if (memory.status === 'suggested' || !memory.use_count) return base;
  return `${base} · used ${memory.use_count} ${memory.use_count === 1 ? 'time' : 'times'}`;
}

function message(caught: unknown): string {
  return caught instanceof Error ? caught.message : String(caught);
}

export function Memory() {
  const overview = useAsync(() => api.memory(), []);

  if (overview.error) {
    return (
      <Page>
        <ErrorState detail={overview.error.message} onRetry={overview.reload} />
      </Page>
    );
  }
  const data = overview.data;
  return (
    <Page intro="What Neo remembers, so you don’t repeat yourself. Memories stay on this computer and only the model on this computer uses them.">
      {!data ? (
        <SkeletonList rows={4} />
      ) : (
        <>
          <Remembers data={data} onChange={overview.reload} />
          {data.settings.enabled && data.suggestions.length ? (
            <Suggestions items={data.suggestions} onChange={overview.reload} />
          ) : null}
          <Memories data={data} onChange={overview.reload} />
          <Footer data={data} onChange={overview.reload} />
        </>
      )}
    </Page>
  );
}

function Remembers({ data, onChange }: { data: MemoryOverview; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const settings = data.settings;

  const save = async (changes: Partial<MemorySettings>) => {
    setBusy(true);
    try {
      await api.setMemorySettings(changes);
      onChange();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Not saved', detail: message(caught) });
    } finally {
      setBusy(false);
    }
  };

  const facts = [
    { value: data.counts.memories, label: data.counts.memories === 1 ? 'memory' : 'memories' },
    { value: data.counts.past_conversations, label: 'past conversations searchable' },
    ...(data.counts.restored
      ? [{ value: data.counts.restored, label: 'restored from PRIVIA 2.0' }]
      : []),
  ];

  return (
    <section className="panel p-5">
      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold text-graphite-100">Neo remembers</h2>
          <p className="mt-1 text-sm text-graphite-400">
            What you tell it, what it suggests and you approve, your past conversations, and what
            your databases and files mean. Memories stay on this computer and are only used by the
            local model.
          </p>
        </div>
        <div className="w-32 shrink-0">
          <Toggle
            checked={settings.enabled}
            disabled={busy}
            onChange={(next) => void save({ enabled: next })}
            label={settings.enabled ? 'On' : 'Off'}
          />
        </div>
      </div>
      <p className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm text-graphite-400">
        {facts.map((fact) => (
          <span key={fact.label}>
            <span className="font-semibold text-graphite-100">{fact.value}</span> {fact.label}
          </span>
        ))}
      </p>
      <div className="mt-2 grid gap-x-8 sm:grid-cols-2">
        <Toggle
          checked={settings.suggest}
          disabled={busy || !settings.enabled}
          onChange={(next) => void save({ suggest: next })}
          label="Suggest things to remember"
          description="They wait below until you keep or dismiss them."
        />
        <Toggle
          checked={settings.history}
          disabled={busy || !settings.enabled}
          onChange={(next) => void save({ history: next })}
          label="Search past conversations"
          description="When you ask about something you discussed before."
        />
      </div>
    </section>
  );
}

function Suggestions({ items, onChange }: { items: MemoryItem[]; onChange: () => void }) {
  return (
    <Section
      title={`Suggestions waiting for you (${items.length})`}
      description="Nothing is saved until you keep it."
    >
      <ul className="divide-y divide-graphite-800">
        {items.map((item) => (
          <SuggestionRow key={item.id} item={item} onChange={onChange} />
        ))}
      </ul>
    </Section>
  );
}

function SuggestionRow({ item, onChange }: { item: MemoryItem; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(item.content);
  const [busy, setBusy] = useState(false);

  const act = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await action();
      pushToast({ kind: 'success', title: done });
      setEditing(false);
      onChange();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Not saved', detail: message(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex flex-wrap items-center gap-3 py-3">
      <div className="min-w-0 flex-1">
        {editing ? (
          <input
            className="field"
            value={text}
            autoFocus
            aria-label="Edit suggestion"
            onChange={(event) => setText(event.target.value)}
          />
        ) : (
          <p className="text-sm text-graphite-100">{item.content}</p>
        )}
        <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-graphite-500">
          <Chip tone={item.kind === 'data' ? 'brand' : 'neutral'}>
            {item.subject ?? KIND_LABEL[item.kind]}
          </Chip>
          {provenance(item)}
        </p>
      </div>
      <div className="flex shrink-0 gap-2">
        {editing ? (
          <>
            <button
              type="button"
              className="btn-primary"
              disabled={busy || !text.trim()}
              onClick={() => void act(() => api.keepMemory(item.id, text.trim()), 'Kept')}
            >
              Keep
            </button>
            <button type="button" className="btn-ghost" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              className="btn-primary"
              disabled={busy}
              onClick={() => void act(() => api.keepMemory(item.id), 'Kept')}
            >
              Keep
            </button>
            <button type="button" className="btn-ghost" onClick={() => setEditing(true)}>
              Edit
            </button>
            <button
              type="button"
              className="btn-ghost"
              disabled={busy}
              onClick={() => void act(() => api.dismissMemory(item.id), 'Dismissed')}
            >
              Dismiss
            </button>
          </>
        )}
      </div>
    </li>
  );
}

function Memories({ data, onChange }: { data: MemoryOverview; onChange: () => void }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [adding, setAdding] = useState(false);

  const shown = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return data.memories.filter((m) => {
      if (filter === 'restored' && m.source !== 'restored') return false;
      if (filter !== 'all' && filter !== 'restored' && m.kind !== filter) return false;
      const text = `${m.content} ${m.subject ?? ''}`.toLowerCase();
      return words.every((w) => text.includes(w));
    });
  }, [data.memories, filter, query]);

  const filters: { id: Filter; label: string; count: number }[] = [
    { id: 'all', label: 'All', count: data.counts.memories },
    { id: 'about_you', label: 'About you', count: data.counts.by_kind.about_you },
    { id: 'preference', label: 'Preferences', count: data.counts.by_kind.preference },
    { id: 'data', label: 'Databases & files', count: data.counts.by_kind.data },
    ...(data.counts.restored
      ? [{ id: 'restored' as Filter, label: 'Restored', count: data.counts.restored }]
      : []),
  ];

  return (
    <Section
      title="Memories"
      action={
        <div className="flex items-center gap-2">
          <label className="relative">
            <span className="sr-only">Search memories</span>
            <Icon
              name="search"
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-graphite-500"
            />
            <input
              className="field h-9 w-56 pl-8"
              placeholder="Search memories"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <button type="button" className="btn-primary" onClick={() => setAdding(true)}>
            <Icon name="plus" className="h-4 w-4" />
            Add
          </button>
        </div>
      }
    >
      {adding ? (
        <AddMemory
          onDone={() => {
            setAdding(false);
            onChange();
          }}
          onCancel={() => setAdding(false)}
        />
      ) : null}
      <div role="tablist" aria-label="Filter memories" className="mb-2 flex flex-wrap gap-2">
        {filters.map((f) => (
          <button
            key={f.id}
            type="button"
            role="tab"
            aria-selected={filter === f.id}
            onClick={() => setFilter(f.id)}
            className={`rounded-full border px-3 py-1 text-xs transition-colors ${
              filter === f.id
                ? 'border-brand-line bg-brand-soft text-graphite-100'
                : 'border-graphite-700 text-graphite-400 hover:text-graphite-100'
            }`}
          >
            {f.label} <span className="ml-1 text-graphite-500">{f.count}</span>
          </button>
        ))}
      </div>
      {data.memories.length === 0 ? (
        <EmptyState
          icon={<Icon name="brain" className="h-4 w-4" />}
          title="Neo doesn’t remember anything yet"
          detail="Tell it in a conversation (“remember that my manager is Priya”), keep a suggestion, or add one here."
        />
      ) : shown.length === 0 ? (
        <p className="py-6 text-center text-sm text-graphite-500">No memories match.</p>
      ) : (
        <ul className="divide-y divide-graphite-800">
          {shown.map((memory) => (
            <MemoryRow key={memory.id} memory={memory} onChange={onChange} />
          ))}
        </ul>
      )}
    </Section>
  );
}

function AddMemory({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [content, setContent] = useState('');
  const [kind, setKind] = useState<MemoryKind | ''>('');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      await api.addMemory({ content: content.trim(), ...(kind ? { kind } : {}) });
      pushToast({ kind: 'success', title: 'Neo will remember that' });
      onDone();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Not saved', detail: message(caught) });
      setBusy(false);
    }
  };

  return (
    <div className="mb-4 space-y-2 rounded-xl border border-graphite-700 bg-graphite-900/60 p-3">
      <textarea
        className="field min-h-[4.5rem]"
        autoFocus
        placeholder="For example: I prefer short answers with bullet points."
        aria-label="New memory"
        value={content}
        maxLength={500}
        onChange={(event) => setContent(event.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="field h-9 w-48"
          aria-label="Kind of memory"
          value={kind}
          onChange={(event) => setKind(event.target.value as MemoryKind | '')}
        >
          <option value="">Let Neo decide</option>
          <option value="about_you">About you</option>
          <option value="preference">Preference</option>
          <option value="data">Databases & files</option>
        </select>
        <span className="flex-1" />
        <button type="button" className="btn-ghost" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="btn-primary"
          disabled={busy || !content.trim()}
          onClick={() => void save()}
        >
          {busy ? <Spinner /> : null}
          Save
        </button>
      </div>
    </div>
  );
}

function MemoryRow({ memory, onChange }: { memory: MemoryItem; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(memory.content);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  const run = async (action: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    try {
      await action();
      if (done) pushToast({ kind: 'success', title: done });
      setEditing(false);
      setConfirming(false);
      onChange();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Not saved', detail: message(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex flex-wrap items-center gap-3 py-3">
      <div className="min-w-0 flex-1">
        {editing ? (
          <input
            className="field"
            value={text}
            autoFocus
            aria-label="Edit memory"
            maxLength={500}
            onChange={(event) => setText(event.target.value)}
          />
        ) : (
          <p className="text-sm text-graphite-100">{memory.content}</p>
        )}
        <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-graphite-500">
          <Chip tone={memory.kind === 'data' ? 'brand' : 'neutral'}>
            {memory.subject ?? KIND_LABEL[memory.kind]}
          </Chip>
          {provenance(memory)}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {editing ? (
          <>
            <button
              type="button"
              className="btn-primary"
              disabled={busy || !text.trim()}
              onClick={() =>
                void run(() => api.editMemory(memory.id, { content: text.trim() }), 'Saved')
              }
            >
              Save
            </button>
            <button type="button" className="btn-ghost" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </>
        ) : confirming ? (
          <span className="flex items-center gap-2 text-xs text-graphite-400">
            Delete this memory?
            <button
              type="button"
              className="btn-danger"
              disabled={busy}
              onClick={() => void run(() => api.deleteMemory(memory.id), 'Deleted')}
            >
              Delete
            </button>
            <button type="button" className="btn-quiet" onClick={() => setConfirming(false)}>
              Keep
            </button>
          </span>
        ) : (
          <>
            <button
              type="button"
              className={`btn-icon ${memory.pinned ? 'text-brand' : ''}`}
              aria-label={memory.pinned ? 'Unpin' : 'Pin'}
              aria-pressed={memory.pinned}
              title={memory.pinned ? 'Pinned: always considered' : 'Pin: always consider this'}
              disabled={busy}
              onClick={() => void run(() => api.editMemory(memory.id, { pinned: !memory.pinned }))}
            >
              <Icon name="pin" className="h-4 w-4" />
            </button>
            <button type="button" className="btn-quiet" onClick={() => setEditing(true)}>
              <Icon name="edit" className="h-3.5 w-3.5" />
              Edit
            </button>
            <button
              type="button"
              className="btn-icon text-danger"
              aria-label={`Delete “${memory.content}”`}
              onClick={() => setConfirming(true)}
            >
              <Icon name="trash" className="h-4 w-4" />
            </button>
          </>
        )}
      </div>
    </li>
  );
}

function Footer({ data, onChange }: { data: MemoryOverview; onChange: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  const exportAll = async () => {
    try {
      const body = await api.exportMemories();
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(body, null, 2)], { type: 'application/json' }),
      );
      const link = document.createElement('a');
      link.href = url;
      link.download = 'neo-memories.json';
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Could not export', detail: message(caught) });
    }
  };

  const deleteAll = async () => {
    setBusy(true);
    try {
      const { deleted } = await api.deleteAllMemories();
      pushToast({ kind: 'success', title: `Deleted ${deleted} memories` });
      setConfirming(false);
      onChange();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Could not delete', detail: message(caught) });
    } finally {
      setBusy(false);
    }
  };

  const total = data.counts.memories + data.counts.suggestions;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p className="flex items-center gap-2 text-sm text-graphite-500">
        <Icon name="lock" className="h-4 w-4 text-ok" />
        Memories are never sent to a cloud model.
      </p>
      <span className="flex-1" />
      <button type="button" className="btn-ghost" onClick={() => void exportAll()}>
        Export
      </button>
      {confirming ? (
        <span className="flex items-center gap-2 text-sm text-graphite-400">
          Delete all {total} memories and suggestions? This can’t be undone.
          <button
            type="button"
            className="btn-danger"
            disabled={busy}
            onClick={() => void deleteAll()}
          >
            {busy ? <Spinner /> : null}
            Delete all
          </button>
          <button type="button" className="btn-quiet" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </span>
      ) : (
        <button
          type="button"
          className="btn-ghost text-danger hover:text-danger"
          disabled={total === 0}
          onClick={() => setConfirming(true)}
        >
          <Icon name="trash" className="h-4 w-4" />
          Delete all memories
        </button>
      )}
    </div>
  );
}
