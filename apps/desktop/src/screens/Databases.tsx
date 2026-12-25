/**
 * Settings › Databases: the person's own databases that Neo may answer from.
 *
 * Every database starts read-only. "Allow changes" lets Neo propose INSERT,
 * UPDATE or DELETE statements, and each one still waits for approval of the
 * exact SQL. Passwords go to Neo's secret store and never come back here.
 */

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { api, ApiRequestError } from '@/lib/api';
import { isDesktop, pickDatabaseFile } from '@/lib/connection';
import { pushToast } from '@/lib/store';
import {
  DEFAULT_PORTS,
  parseConnectionUrl,
  suggestName,
  type DatabaseForm as Form,
} from '@/lib/databases';
import type { DatabaseConnection, DatabaseFields, DatabaseKind, DatabaseStatus } from '@/lib/types';
import {
  Chip,
  Dot,
  EmptyState,
  ErrorState,
  Icon,
  Notice,
  Page,
  Section,
  SkeletonList,
  Spinner,
  Toggle,
} from '@/components/primitives';

const KINDS: { value: DatabaseKind; label: string; badge: string }[] = [
  { value: 'postgres', label: 'PostgreSQL', badge: 'PG' },
  { value: 'mysql', label: 'MySQL', badge: 'MY' },
  { value: 'sqlite', label: 'SQLite file', badge: 'SQL' },
];

const SSL_MODES: { value: string; label: string }[] = [
  { value: 'auto', label: 'Automatic (off on this computer, verified elsewhere)' },
  { value: 'verify', label: 'Encrypted and verified' },
  { value: 'require', label: 'Encrypted, not verified' },
  { value: 'off', label: 'Off' },
];

function badge(kind: DatabaseKind): string {
  return KINDS.find((k) => k.value === kind)?.badge ?? 'DB';
}

function message(caught: unknown): string {
  return caught instanceof Error ? caught.message : String(caught);
}

const EMPTY_FORM: Form = {
  name: '',
  kind: 'postgres',
  host: 'localhost',
  port: '5432',
  database_name: '',
  username: '',
  password: '',
  path: '',
  ssl_mode: 'auto',
  allow_writes: false,
};

function formFor(connection: DatabaseConnection): Form {
  return {
    name: connection.name,
    kind: connection.kind,
    host: connection.host ?? '',
    port: connection.port ? String(connection.port) : '',
    database_name: connection.database_name ?? '',
    username: connection.username ?? '',
    password: '',
    path: connection.path ?? '',
    ssl_mode: connection.ssl_mode || 'auto',
    allow_writes: connection.allow_writes,
  };
}

function fieldsFrom(form: Form, editing: DatabaseConnection | null): DatabaseFields {
  const server = form.kind !== 'sqlite';
  const fields: DatabaseFields = {
    name: form.name.trim(),
    kind: form.kind,
    host: server ? form.host.trim() || null : null,
    port: server && form.port.trim() ? Number(form.port) : null,
    database_name: server ? form.database_name.trim() || null : null,
    username: server ? form.username.trim() || null : null,
    path: server ? null : form.path.trim() || null,
    ssl_mode: server ? form.ssl_mode : 'auto',
    allow_writes: form.allow_writes,
  };
  // Editing: an empty box keeps the saved password. Adding: send what was typed.
  if (server && (form.password || !editing)) fields.password = form.password || null;
  return fields;
}

export function Databases() {
  const list = useAsync(() => api.databases(), []);
  const [editing, setEditing] = useState<DatabaseConnection | 'new' | null>(null);
  const [refreshing, setRefreshing] = useState<string | null>(null);

  const refresh = async (connection: DatabaseConnection) => {
    setRefreshing(connection.id);
    try {
      const result = await api.refreshDatabase(connection.id);
      pushToast(
        result.test.ok
          ? { kind: 'success', title: `${connection.name} reconnected`, detail: result.test.detail }
          : {
              kind: 'error',
              title: `Could not reach ${connection.name}`,
              detail: result.test.detail,
            },
      );
      list.reload();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Could not reconnect', detail: message(caught) });
    } finally {
      setRefreshing(null);
    }
  };

  if (list.error) {
    return (
      <Page>
        <ErrorState detail={list.error.message} onRetry={list.reload} />
      </Page>
    );
  }

  const databases = list.data?.databases ?? [];
  const local = list.data?.local_model;
  const addButton = (
    <button type="button" className="btn-primary" onClick={() => setEditing('new')}>
      <Icon name="plus" className="h-4 w-4" />
      Add database
    </button>
  );

  return (
    <Page intro="Databases Neo can answer questions from. Neo connects from this computer: nothing is copied or uploaded.">
      {local && !local.available && databases.length ? (
        <Notice tone="caution" title="Plain-English questions need the model on this computer">
          Start Ollama or LM Studio so Neo can write the SQL. Until then you can type SQL yourself,
          for example: <span className="font-mono">run on {databases[0]!.name}: SELECT …</span>
        </Notice>
      ) : null}

      <Section
        title="Your databases"
        description="Ask about them in plain English. The model on this computer writes the SQL, and Neo shows it with every answer."
        action={databases.length ? addButton : undefined}
      >
        {list.loading ? (
          <SkeletonList rows={3} />
        ) : databases.length === 0 ? (
          <EmptyState
            icon={<Icon name="database" className="h-4 w-4" />}
            title="No databases yet"
            detail="Add a PostgreSQL or MySQL server, or a SQLite file. Neo starts read-only."
            action={addButton}
          />
        ) : (
          <ul className="space-y-2">
            {databases.map((connection) => (
              <DatabaseRow
                key={connection.id}
                connection={connection}
                busy={refreshing === connection.id}
                onEdit={() => setEditing(connection)}
                onRefresh={() => void refresh(connection)}
              />
            ))}
          </ul>
        )}
      </Section>

      <div className="flex items-start gap-3 rounded-xl border border-ok/25 bg-ok-soft px-4 py-3 text-sm text-graphite-300">
        <Icon name="lock" className="mt-0.5 h-4 w-4 shrink-0 text-ok" />
        <p>
          Passwords are kept in Neo&apos;s encrypted secret store, never in its database, logs or
          exports. Questions about your databases are answered only by the model on this computer,
          never by a cloud model.
        </p>
      </div>

      {editing ? (
        <DatabaseDialog
          editing={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            list.reload();
          }}
        />
      ) : null}
    </Page>
  );
}

function DatabaseRow({
  connection,
  busy,
  onEdit,
  onRefresh,
}: {
  connection: DatabaseConnection;
  busy: boolean;
  onEdit: () => void;
  onRefresh: () => void;
}) {
  const status = connection.status;
  const ok = status.state === 'connected';
  const failed = status.state === 'error';
  const tables = connection.tables ?? status.tables;
  return (
    <li className="flex flex-wrap items-center gap-3 rounded-xl border border-graphite-800 bg-graphite-900/60 px-4 py-3">
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-brand-line bg-brand-soft font-mono text-2xs font-semibold text-graphite-100">
        {badge(connection.kind)}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-graphite-100">{connection.name}</p>
        <p className="truncate font-mono text-xs text-graphite-500" title={connection.address}>
          {connection.address}
        </p>
        {failed && status.detail ? (
          <p className="mt-1 text-xs text-danger">{status.detail}</p>
        ) : null}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {connection.allow_writes ? (
          <Chip tone="caution" title="Every change shows you the exact SQL and waits for your OK.">
            changes ask first
          </Chip>
        ) : (
          <Chip tone="brand" title="Neo can only read this database.">
            read only
          </Chip>
        )}
        <Chip tone={ok ? 'ok' : failed ? 'danger' : 'neutral'}>
          <Dot tone={ok ? 'ok' : failed ? 'bad' : 'warn'} />
          {ok
            ? `connected${tables != null ? ` · ${tables} ${tables === 1 ? 'table' : 'tables'}` : ''}`
            : failed
              ? 'can’t connect'
              : 'not checked yet'}
        </Chip>
        <button
          type="button"
          className="btn-icon"
          onClick={onRefresh}
          disabled={busy}
          aria-label={`Reconnect ${connection.name}`}
          title="Reconnect and reread the tables"
        >
          {busy ? <Spinner /> : <Icon name="refresh" className="h-4 w-4" />}
        </button>
        <button type="button" className="btn-ghost" onClick={onEdit}>
          Edit
        </button>
      </div>
    </li>
  );
}

function Field({
  label,
  hint,
  children,
  htmlFor,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
  htmlFor: string;
}) {
  return (
    <div>
      <label htmlFor={htmlFor} className="mb-1 block text-xs text-graphite-400">
        {label}
      </label>
      {children}
      {hint ? <p className="mt-1 text-2xs text-graphite-500">{hint}</p> : null}
    </div>
  );
}

export function DatabaseDialog({
  editing,
  onClose,
  onSaved,
}: {
  editing: DatabaseConnection | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState<Form>(editing ? formFor(editing) : EMPTY_FORM);
  const [url, setUrl] = useState('');
  const [nameTouched, setNameTouched] = useState(Boolean(editing));
  const [result, setResult] = useState<DatabaseStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'test' | 'save' | 'remove' | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const firstField = useRef<HTMLInputElement>(null);
  const server = form.kind !== 'sqlite';

  useEffect(() => firstField.current?.focus(), []);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, onClose]);

  const update = (patch: Partial<Form>) => {
    setResult(null);
    setError(null);
    setForm((current) => {
      const next = { ...current, ...patch };
      if (!nameTouched) {
        const source = next.kind === 'sqlite' ? next.path : next.database_name;
        if (source) next.name = suggestName(source);
      }
      return next;
    });
  };

  const chooseKind = (kind: DatabaseKind) => {
    if (kind === form.kind) return;
    const port = DEFAULT_PORTS[kind];
    update({ kind, port: port ? String(port) : '' });
  };

  const applyUrl = (raw: string) => {
    setUrl(raw);
    const parsed = parseConnectionUrl(raw);
    if (parsed) update(parsed);
  };

  const chooseFile = async () => {
    const chosen = await pickDatabaseFile().catch(() => null);
    if (chosen) update({ path: chosen });
  };

  const explain = (caught: unknown) => {
    if (caught instanceof ApiRequestError) {
      const test = caught.details?.test as DatabaseStatus | undefined;
      if (test) setResult(test);
      setError(test ? null : caught.message);
    } else setError(message(caught));
  };

  const test = async () => {
    setBusy('test');
    setError(null);
    try {
      const fields = fieldsFrom(form, editing);
      if (editing && server && !form.password && editing.has_password) {
        // Testing an edit without retyping the password: reconnect the saved one.
        if (
          fields.host === editing.host &&
          fields.port === editing.port &&
          fields.database_name === editing.database_name &&
          fields.username === editing.username
        ) {
          const refreshed = await api.refreshDatabase(editing.id);
          setResult(refreshed.test);
          return;
        }
      }
      setResult(await api.testDatabase(fields));
    } catch (caught) {
      explain(caught);
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy('save');
    setError(null);
    try {
      const fields = fieldsFrom(form, editing);
      if (editing) {
        const changes: DatabaseFields = { ...fields };
        delete changes.kind;
        await api.updateDatabase(editing.id, changes);
        pushToast({ kind: 'success', title: `${fields.name} saved` });
      } else {
        const added = await api.addDatabase(fields);
        pushToast({
          kind: 'success',
          title: `${added.database.name} connected`,
          detail: added.database.allow_writes
            ? 'Changes will ask you first.'
            : 'Neo can only read it.',
        });
      }
      onSaved();
    } catch (caught) {
      explain(caught);
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (!editing) return;
    setBusy('remove');
    try {
      await api.removeDatabase(editing.id);
      pushToast({
        kind: 'success',
        title: `${editing.name} removed`,
        detail: 'Neo forgot its settings and password. The database itself was not touched.',
      });
      onSaved();
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(null);
    }
  };

  const canSubmit =
    form.name.trim() &&
    (server
      ? form.host.trim() && form.database_name.trim() && form.username.trim()
      : form.path.trim());

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-graphite-950/80 p-6 backdrop-blur-sm"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="db-dialog-title"
        className="max-h-full w-full max-w-xl animate-slide-up overflow-y-auto rounded-2xl border border-graphite-700 bg-graphite-900 shadow-lift"
      >
        <header className="px-6 pb-2 pt-5">
          <h2 id="db-dialog-title" className="text-base font-semibold text-graphite-100">
            {editing ? `Edit ${editing.name}` : 'Add a database'}
          </h2>
          <p className="mt-1 text-sm text-graphite-500">
            Neo connects from this computer. Nothing is copied or uploaded.
          </p>
        </header>

        <div className="space-y-4 px-6 py-3">
          {editing ? null : (
            <div
              role="radiogroup"
              aria-label="Kind of database"
              className="grid grid-cols-3 gap-1 rounded-xl border border-graphite-700 bg-graphite-950/60 p-1"
            >
              {KINDS.map((kind) => {
                const active = kind.value === form.kind;
                return (
                  <button
                    key={kind.value}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    onClick={() => chooseKind(kind.value)}
                    className={`flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
                      active
                        ? 'border border-brand-line bg-brand-soft text-graphite-100'
                        : 'border border-transparent text-graphite-400 hover:text-graphite-100'
                    }`}
                  >
                    <span className="rounded border border-graphite-600 px-1 font-mono text-[0.6rem] font-semibold">
                      {kind.badge}
                    </span>
                    {kind.label}
                  </button>
                );
              })}
            </div>
          )}

          {server ? (
            <>
              <div className="grid grid-cols-2 gap-3">
                <Field
                  label="Name"
                  htmlFor="db-name"
                  hint="How you’ll refer to it when you ask Neo."
                >
                  <input
                    id="db-name"
                    ref={firstField}
                    className="field"
                    value={form.name}
                    placeholder="shop_db"
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => {
                      setNameTouched(true);
                      update({ name: event.target.value });
                    }}
                  />
                </Field>
                <Field label="Database" htmlFor="db-database">
                  <input
                    id="db-database"
                    className="field font-mono"
                    value={form.database_name}
                    placeholder="shop"
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => update({ database_name: event.target.value })}
                  />
                </Field>
                <Field label="Host" htmlFor="db-host">
                  <input
                    id="db-host"
                    className="field font-mono"
                    value={form.host}
                    placeholder="localhost"
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => update({ host: event.target.value })}
                  />
                </Field>
                <Field label="Port" htmlFor="db-port">
                  <input
                    id="db-port"
                    className="field font-mono"
                    inputMode="numeric"
                    value={form.port}
                    onChange={(event) => update({ port: event.target.value.replace(/\D/g, '') })}
                  />
                </Field>
                <Field label="User" htmlFor="db-user" hint="A user that can only read is safest.">
                  <input
                    id="db-user"
                    className="field font-mono"
                    value={form.username}
                    placeholder="neo_reader"
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => update({ username: event.target.value })}
                  />
                </Field>
                <Field
                  label="Password"
                  htmlFor="db-password"
                  hint={
                    editing?.has_password
                      ? 'Saved. Leave empty to keep it.'
                      : 'Kept in Neo’s encrypted secret store.'
                  }
                >
                  <input
                    id="db-password"
                    className="field font-mono"
                    type="password"
                    value={form.password}
                    placeholder={editing?.has_password ? '••••••••' : ''}
                    autoComplete="new-password"
                    onChange={(event) => update({ password: event.target.value })}
                  />
                </Field>
              </div>
              <Field label="Or paste a connection URL" htmlFor="db-url">
                <input
                  id="db-url"
                  className="field font-mono"
                  value={url}
                  placeholder={
                    form.kind === 'mysql'
                      ? 'mysql://user@host:3306/db'
                      : 'postgres://user@host:5432/db?sslmode=require'
                  }
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(event) => applyUrl(event.target.value)}
                />
              </Field>
              <Field label="Encryption" htmlFor="db-ssl">
                <select
                  id="db-ssl"
                  className="field"
                  value={form.ssl_mode}
                  onChange={(event) => update({ ssl_mode: event.target.value })}
                >
                  {SSL_MODES.map((mode) => (
                    <option key={mode.value} value={mode.value}>
                      {mode.label}
                    </option>
                  ))}
                </select>
              </Field>
            </>
          ) : (
            <>
              <Field label="Name" htmlFor="db-name" hint="How you’ll refer to it when you ask Neo.">
                <input
                  id="db-name"
                  ref={firstField}
                  className="field"
                  value={form.name}
                  placeholder="expenses"
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(event) => {
                    setNameTouched(true);
                    update({ name: event.target.value });
                  }}
                />
              </Field>
              <Field label="File" htmlFor="db-path">
                <div className="flex gap-2">
                  <input
                    id="db-path"
                    className="field font-mono"
                    value={form.path}
                    placeholder="/Users/you/Documents/expenses.sqlite"
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => update({ path: event.target.value })}
                  />
                  {isDesktop() ? (
                    <button
                      type="button"
                      className="btn-ghost shrink-0"
                      onClick={() => void chooseFile()}
                    >
                      Choose file…
                    </button>
                  ) : null}
                </div>
              </Field>
            </>
          )}

          <div className="rounded-xl border border-graphite-800 px-4">
            <Toggle
              checked={form.allow_writes}
              onChange={(next) => update({ allow_writes: next })}
              tone="caution"
              label="Allow changes"
              description="Off: Neo can only read. On: every INSERT, UPDATE or DELETE shows you the exact SQL and waits for your OK."
            />
          </div>

          {result ? (
            <div
              role="status"
              className={`flex items-start gap-2 rounded-xl border px-4 py-3 text-sm ${
                result.ok
                  ? 'border-ok/30 bg-ok-soft text-ok'
                  : 'border-danger/30 bg-danger-soft text-danger'
              }`}
            >
              <Icon name={result.ok ? 'check' : 'alert'} className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                {result.detail}
                {result.ok && result.read_only_session ? ' · read-only session' : ''}
              </span>
            </div>
          ) : null}
          {error ? (
            <p role="alert" className="text-sm text-danger">
              {error}
            </p>
          ) : null}
        </div>

        <footer className="flex flex-wrap items-center gap-2 border-t border-graphite-800 px-6 py-4">
          {editing ? (
            confirmRemove ? (
              <span className="flex items-center gap-2 text-xs text-graphite-400">
                Forget {editing.name}? The database itself is not touched.
                <button
                  type="button"
                  className="btn-danger"
                  disabled={busy !== null}
                  onClick={() => void remove()}
                >
                  {busy === 'remove' ? <Spinner /> : null}
                  Remove
                </button>
                <button type="button" className="btn-quiet" onClick={() => setConfirmRemove(false)}>
                  Keep
                </button>
              </span>
            ) : (
              <button
                type="button"
                className="btn-quiet text-danger hover:text-danger"
                onClick={() => setConfirmRemove(true)}
              >
                <Icon name="trash" className="h-4 w-4" />
                Remove
              </button>
            )
          ) : null}
          <span className="flex-1" />
          <button type="button" className="btn-ghost" onClick={onClose} disabled={busy !== null}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-ghost"
            onClick={() => void test()}
            disabled={!canSubmit || busy !== null}
          >
            {busy === 'test' ? <Spinner /> : null}
            Test connection
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => void save()}
            disabled={!canSubmit || busy !== null}
          >
            {busy === 'save' ? <Spinner /> : null}
            Save
          </button>
        </footer>
      </div>
    </div>
  );
}
