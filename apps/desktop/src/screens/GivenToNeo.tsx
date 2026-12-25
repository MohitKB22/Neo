/**
 * My Files › Given to Neo: files the person uploaded or dropped on Neo.
 *
 * Neo keeps its own copy in its uploads folder. Deleting removes that copy and
 * what Neo read from it; the conversations keep their messages, and the
 * person's original file is never touched. Every delete asks first.
 */

import { useEffect, useRef, useState, type DragEvent } from 'react';
import { useAsync } from '@/hooks/useAsync';
import { api } from '@/lib/api';
import { formatBytes, formatRelative } from '@/lib/format';
import { pushToast } from '@/lib/store';
import { giveToNeo } from '@/lib/uploads';
import type { UploadedFile } from '@/lib/types';
import { EmptyState, ErrorState, Icon, SkeletonList, Spinner } from '@/components/primitives';

function extension(name: string): string {
  const dot = name.lastIndexOf('.');
  return dot > 0 ? name.slice(dot + 1, dot + 5).toUpperCase() : 'FILE';
}

function usage(file: UploadedFile): string {
  if (file.missing) return 'Neo’s copy is missing';
  if (file.conversations === 0) return 'not used yet';
  return `used in ${file.conversations} ${file.conversations === 1 ? 'conversation' : 'conversations'}`;
}

type Deleting =
  { kind: 'one'; file: UploadedFile } | { kind: 'some'; files: UploadedFile[] } | { kind: 'all' };

export function GivenToNeo({ onChange }: { onChange?: (count: number) => void }) {
  const list = useAsync(() => api.uploads(), []);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState<Deleting | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const uploads = list.data?.uploads ?? [];
  useEffect(() => {
    if (list.data) onChange?.(list.data.uploads.length);
  }, [list.data, onChange]);

  const add = async (files: File[]) => {
    setUploading(true);
    const added = await giveToNeo(files);
    setUploading(false);
    if (added.length) list.reload();
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    void add(Array.from(event.dataTransfer.files));
  };

  const open = async (file: UploadedFile) => {
    try {
      await api.openUpload(file.id);
    } catch (caught) {
      pushToast({
        kind: 'error',
        title: `Could not open ${file.name}`,
        detail: (caught as Error).message,
      });
    }
  };

  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (list.error) {
    return (
      <div className="p-8">
        <ErrorState detail={list.error.message} onRetry={list.reload} />
      </div>
    );
  }

  const chosen = uploads.filter((u) => selected.has(u.id));
  const total = list.data?.total_bytes ?? 0;

  return (
    <div className="mx-auto w-full max-w-4xl space-y-4 px-8 py-6">
      <div
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex flex-wrap items-center gap-4 rounded-xl border border-dashed px-5 py-4 transition-colors ${
          dragging ? 'border-brand bg-brand-soft' : 'border-graphite-700 bg-graphite-900/40'
        }`}
      >
        <Icon name="upload" className="h-5 w-5 shrink-0 text-brand" />
        <div className="min-w-0 flex-1">
          <p className="text-sm text-graphite-200">
            Drop files here, or use <span className="font-medium">+</span> in the ask bar
          </p>
          <p className="mt-0.5 text-xs text-graphite-500">
            Neo keeps its own copy{list.data ? ` in ${list.data.folder}` : ''}. Deleting it here
            never touches your original.
          </p>
        </div>
        <input
          ref={input}
          type="file"
          multiple
          className="hidden"
          aria-label="Choose files to give Neo"
          onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = '';
            void add(files);
          }}
        />
        <button
          type="button"
          className="btn-ghost"
          onClick={() => input.current?.click()}
          disabled={uploading}
        >
          {uploading ? <Spinner /> : null}
          Upload…
        </button>
      </div>

      {list.loading ? (
        <SkeletonList rows={3} />
      ) : uploads.length === 0 ? (
        <EmptyState
          icon={<Icon name="file" className="h-4 w-4" />}
          title="You haven’t given Neo any files"
          detail="Files you upload or drop here are copied into Neo, so you can attach them to a conversation."
        />
      ) : (
        <>
          <ul className="divide-y divide-graphite-800 overflow-hidden rounded-xl border border-graphite-800 bg-graphite-900/60">
            {uploads.map((file) => (
              <li
                key={file.id}
                className={`flex items-center gap-3 px-4 py-3 ${selected.has(file.id) ? 'bg-brand-soft/40' : ''}`}
              >
                <input
                  type="checkbox"
                  className="h-4 w-4 shrink-0 accent-[rgb(var(--c-brand))]"
                  checked={selected.has(file.id)}
                  onChange={() => toggle(file.id)}
                  aria-label={`Select ${file.name}`}
                />
                <span className="flex h-10 w-10 shrink-0 items-end justify-center rounded-lg border border-graphite-700 bg-graphite-950/60 pb-1.5 font-mono text-[0.6rem] font-semibold text-graphite-400">
                  {extension(file.name)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm text-graphite-100" title={file.name}>
                    {file.name}
                  </p>
                  <p
                    className={`truncate text-xs ${file.missing ? 'text-caution' : 'text-graphite-500'}`}
                  >
                    {formatBytes(file.size_bytes)} · given {formatRelative(file.created_at)} ·{' '}
                    {usage(file)}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => void open(file)}
                  disabled={file.missing}
                >
                  Open
                </button>
                <button
                  type="button"
                  className="btn-ghost text-danger hover:text-danger"
                  onClick={() => setDeleting({ kind: 'one', file })}
                  aria-label={`Delete ${file.name}`}
                >
                  <Icon name="trash" className="h-4 w-4" />
                  Delete
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-xs text-graphite-500">
              {uploads.length} {uploads.length === 1 ? 'file' : 'files'} · {formatBytes(total)}
            </p>
            <span className="flex-1" />
            {chosen.length ? (
              <button
                type="button"
                className="btn-ghost text-danger hover:text-danger"
                onClick={() => setDeleting({ kind: 'some', files: chosen })}
              >
                <Icon name="trash" className="h-4 w-4" />
                Delete selected ({chosen.length})
              </button>
            ) : null}
            <button
              type="button"
              className="btn-ghost text-danger hover:text-danger"
              onClick={() => setDeleting({ kind: 'all' })}
            >
              <Icon name="trash" className="h-4 w-4" />
              Delete all files given to Neo
            </button>
          </div>
        </>
      )}

      {deleting ? (
        <DeleteDialog
          deleting={deleting}
          count={uploads.length}
          onClose={() => setDeleting(null)}
          onDone={() => {
            setDeleting(null);
            setSelected(new Set());
            list.reload();
          }}
        />
      ) : null}
    </div>
  );
}

function DeleteDialog({
  deleting,
  count,
  onClose,
  onDone,
}: {
  deleting: Deleting;
  count: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const files =
    deleting.kind === 'one' ? [deleting.file] : deleting.kind === 'some' ? deleting.files : [];
  const conversations = files.reduce((sum, f) => sum + f.conversations, 0);
  const title =
    deleting.kind === 'one'
      ? `Delete ${deleting.file.name} from Neo?`
      : deleting.kind === 'some'
        ? `Delete ${files.length} files from Neo?`
        : `Delete all ${count} files given to Neo?`;
  const plural = deleting.kind !== 'one';

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const confirm = async () => {
    setBusy(true);
    try {
      if (deleting.kind === 'all') {
        const { deleted } = await api.deleteAllUploads();
        pushToast({ kind: 'success', title: `Deleted ${deleted} files from Neo` });
      } else {
        for (const file of files) await api.deleteUpload(file.id);
        pushToast({
          kind: 'success',
          title: plural ? `Deleted ${files.length} files from Neo` : `Deleted ${files[0]!.name}`,
          detail: 'Your original is not changed.',
        });
      }
      onDone();
    } catch (caught) {
      pushToast({ kind: 'error', title: 'Could not delete', detail: (caught as Error).message });
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-graphite-950/80 p-6 backdrop-blur-sm"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="delete-upload-title"
        className="w-full max-w-md animate-slide-up rounded-2xl border border-graphite-700 bg-graphite-900 p-6 shadow-lift"
      >
        <h2 id="delete-upload-title" className="text-base font-semibold text-graphite-100">
          {title}
        </h2>
        <ul className="mt-3 list-disc space-y-1.5 pl-5 text-sm text-graphite-300">
          <li>
            Neo deletes its {plural ? 'copies' : 'copy'} and the text it read from{' '}
            {plural ? 'them' : 'the file'}.
          </li>
          {deleting.kind === 'all' || conversations > 0 ? (
            <li>
              {deleting.kind === 'all'
                ? 'Conversations keep their messages; the files show as deleted.'
                : `The ${conversations} ${conversations === 1 ? 'conversation keeps its' : 'conversations keep their'} messages; ${plural ? 'the files show' : 'the file shows'} as deleted.`}
            </li>
          ) : null}
          <li>
            Your original {plural ? 'files on this computer are' : 'file on this computer is'} not
            touched.
          </li>
        </ul>
        <p className="mt-3 text-sm text-graphite-500">This can’t be undone.</p>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose} disabled={busy} autoFocus>
            Cancel
          </button>
          <button
            type="button"
            className="btn-danger"
            onClick={() => void confirm()}
            disabled={busy}
          >
            {busy ? <Spinner /> : <Icon name="trash" className="h-4 w-4" />}
            Delete
          </button>
        </div>
      </div>
    </div>
  );
}
