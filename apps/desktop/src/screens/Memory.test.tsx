import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MemoryItem, MemoryOverview } from '@/lib/types';
import { Memory } from './Memory';

function item(patch: Partial<MemoryItem> = {}): MemoryItem {
  return {
    id: 'mem_1',
    content: 'Your manager is Priya.',
    kind: 'about_you',
    source: 'told',
    status: 'kept',
    subject: null,
    pinned: false,
    use_count: 3,
    last_used_at: null,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    conversation: null,
    ...patch,
  };
}

function overview(patch: Partial<MemoryOverview> = {}): MemoryOverview {
  const memories = patch.memories ?? [
    item(),
    item({
      id: 'mem_2',
      content: 'Prefers short answers.',
      kind: 'preference',
      source: 'suggested',
    }),
    item({
      id: 'mem_3',
      content: 'In shop, "revenue" means total minus refunds.',
      kind: 'data',
      subject: 'shop',
      source: 'added',
    }),
    item({ id: 'mem_4', content: 'Likes espresso', source: 'restored', use_count: 0 }),
  ];
  return {
    settings: { enabled: true, suggest: true, history: true },
    counts: {
      memories: memories.length,
      restored: memories.filter((m) => m.source === 'restored').length,
      suggestions: 1,
      past_conversations: 70,
      by_kind: {
        about_you: memories.filter((m) => m.kind === 'about_you').length,
        preference: memories.filter((m) => m.kind === 'preference').length,
        data: memories.filter((m) => m.kind === 'data').length,
      },
    },
    memories,
    suggestions: [
      item({
        id: 'mem_s',
        content: "You're a full-stack developer.",
        status: 'suggested',
        source: 'suggested',
        conversation: 'Index for orders',
        use_count: 0,
      }),
    ],
    ...patch,
  };
}

const calls: { key: string; body: unknown }[] = [];

function serve(data: MemoryOverview) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      const parsed = new URL(url, 'http://localhost');
      const key = `${init.method ?? 'GET'} ${parsed.pathname}${parsed.search}`;
      calls.push({ key, body: init.body ? JSON.parse(String(init.body)) : undefined });
      let reply: unknown = {};
      if (key === 'GET /api/v1/memory') reply = data;
      else if (key === 'GET /api/v1/memory/export')
        reply = { memories: data.memories, suggestions: [] };
      else if (key.startsWith('DELETE /api/v1/memory?')) reply = { deleted: 5 };
      else if (key.startsWith('PUT')) reply = { settings: data.settings };
      else reply = { memory: item() };
      return Promise.resolve(new Response(JSON.stringify(reply), { status: 200 }));
    }),
  );
}

afterEach(() => {
  calls.length = 0;
  vi.unstubAllGlobals();
});

const sent = (key: string) => calls.filter((c) => c.key === key).map((c) => c.body);

describe('Settings › Memory', () => {
  it('shows what Neo remembers, where each came from, and the counts', async () => {
    serve(overview());
    render(<Memory />);
    expect(await screen.findByText('Your manager is Priya.')).toBeInTheDocument();
    expect(screen.getByText(/You told Neo .* used 3 times/)).toBeInTheDocument();
    expect(screen.getByText(/Suggested by Neo, you said yes/)).toBeInTheDocument();
    expect(screen.getByText('Restored from PRIVIA 2.0')).toBeInTheDocument();
    expect(screen.getByText('shop')).toBeInTheDocument();
    expect(screen.getByText('past conversations searchable')).toBeInTheDocument();
    expect(screen.getByText('restored from PRIVIA 2.0')).toBeInTheDocument();
    expect(screen.getByText('Memories are never sent to a cloud model.')).toBeInTheDocument();
  });

  it('keeps, edits or dismisses a suggestion', async () => {
    serve(overview());
    render(<Memory />);
    const suggestions = (await screen.findByText('Suggestions waiting for you (1)')).closest(
      'section',
    )!;
    expect(within(suggestions).getByText(/Noticed in “Index for orders”/)).toBeInTheDocument();
    fireEvent.click(within(suggestions).getByRole('button', { name: 'Keep' }));
    await waitFor(() => expect(sent('POST /api/v1/memory/mem_s/keep')).toEqual([{}]));

    fireEvent.click(within(suggestions).getByRole('button', { name: 'Edit' }));
    fireEvent.change(within(suggestions).getByLabelText('Edit suggestion'), {
      target: { value: "You're a senior full-stack developer." },
    });
    fireEvent.click(within(suggestions).getByRole('button', { name: 'Keep' }));
    await waitFor(() =>
      expect(sent('POST /api/v1/memory/mem_s/keep')[1]).toEqual({
        content: "You're a senior full-stack developer.",
      }),
    );
  });

  it('filters and searches memories', async () => {
    serve(overview());
    render(<Memory />);
    await screen.findByText('Your manager is Priya.');
    fireEvent.click(screen.getByRole('tab', { name: /Preferences/ }));
    expect(screen.getByText('Prefers short answers.')).toBeInTheDocument();
    expect(screen.queryByText('Your manager is Priya.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: /All/ }));
    fireEvent.change(screen.getByPlaceholderText('Search memories'), {
      target: { value: 'revenue' },
    });
    expect(screen.getByText(/means total minus refunds/)).toBeInTheDocument();
    expect(screen.queryByText('Prefers short answers.')).not.toBeInTheDocument();
  });

  it('adds, edits, pins and deletes (after confirming) a memory', async () => {
    serve(overview());
    render(<Memory />);
    await screen.findByText('Your manager is Priya.');
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    fireEvent.change(screen.getByLabelText('New memory'), {
      target: { value: 'I prefer metric units.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(sent('POST /api/v1/memory')).toEqual([{ content: 'I prefer metric units.' }]),
    );

    const row = screen.getByText('Your manager is Priya.').closest('li')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Pin' }));
    await waitFor(() => expect(sent('PATCH /api/v1/memory/mem_1')).toEqual([{ pinned: true }]));

    fireEvent.click(within(row).getByRole('button', { name: /Delete “Your manager/ }));
    expect(sent('DELETE /api/v1/memory/mem_1')).toHaveLength(0);
    fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent('DELETE /api/v1/memory/mem_1')).toHaveLength(1));
  });

  it('turns memory off and deletes everything only after confirming', async () => {
    serve(overview());
    render(<Memory />);
    await screen.findByText('Your manager is Priya.');
    fireEvent.click(screen.getByRole('switch', { name: 'On' }));
    await waitFor(() => expect(sent('PUT /api/v1/memory/settings')).toEqual([{ enabled: false }]));

    fireEvent.click(screen.getByRole('button', { name: 'Delete all memories' }));
    expect(calls.some((c) => c.key.startsWith('DELETE /api/v1/memory?'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Delete all' }));
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'DELETE /api/v1/memory?confirm=all')).toBe(true),
    );
  });

  it('explains how to start when nothing is remembered', async () => {
    serve(overview({ memories: [], suggestions: [] }));
    render(<Memory />);
    expect(await screen.findByText('Neo doesn’t remember anything yet')).toBeInTheDocument();
  });
});
