import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { DatabaseConnection } from '@/lib/types';
import { Databases } from './Databases';

function connection(patch: Partial<DatabaseConnection> = {}): DatabaseConnection {
  return {
    id: 'dbc_1',
    name: 'shop_db',
    kind: 'postgres',
    label: 'PostgreSQL',
    host: 'localhost',
    port: 5432,
    database_name: 'shop',
    username: 'neo_reader',
    path: null,
    ssl_mode: 'auto',
    ssl: 'off',
    allow_writes: false,
    address: 'postgres://neo_reader@localhost:5432/shop',
    has_password: true,
    status: { state: 'connected', ok: true, tables: 3 },
    tables: 3,
    ...patch,
  };
}

const requests: { key: string; body: unknown }[] = [];

function serve(databases: DatabaseConnection[], localModel = true) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      const parsed = new URL(url, 'http://localhost');
      const key = `${init.method ?? 'GET'} ${parsed.pathname}`;
      const body = init.body ? JSON.parse(String(init.body)) : undefined;
      requests.push({ key, body });
      let reply: unknown = {};
      if (key === 'GET /api/v1/databases') {
        reply = {
          databases,
          local_model: { available: localModel, model: 'llama3.2', detail: '' },
        };
      } else if (key === 'POST /api/v1/databases/test') {
        reply = {
          ok: true,
          state: 'connected',
          detail: 'Connected · PostgreSQL 16.4 · 3 tables',
          read_only_session: true,
        };
      } else if (key === 'POST /api/v1/databases') {
        reply = { database: connection({ name: body.name, allow_writes: body.allow_writes }) };
      } else if (key.startsWith('PATCH /api/v1/databases/')) {
        reply = { database: connection(body) };
      } else if (key.startsWith('DELETE /api/v1/databases/')) {
        reply = { removed: 'shop_db' };
      }
      return Promise.resolve(new Response(JSON.stringify(reply), { status: 200 }));
    }),
  );
}

afterEach(() => {
  requests.length = 0;
  vi.unstubAllGlobals();
});

const sent = (key: string) => requests.filter((r) => r.key === key).map((r) => r.body);

describe('Settings › Databases', () => {
  it('lists databases as read only or asking first, with their status', async () => {
    serve([
      connection(),
      connection({
        id: 'dbc_2',
        name: 'expenses',
        kind: 'sqlite',
        address: '/Users/me/expenses.sqlite',
        allow_writes: true,
        status: { state: 'error', detail: 'Neo can’t open that SQLite file.' },
      }),
    ]);
    render(<Databases />);
    const shop = (await screen.findByText('shop_db')).closest('li')!;
    expect(within(shop).getByText('read only')).toBeInTheDocument();
    expect(within(shop).getByText('connected · 3 tables')).toBeInTheDocument();
    const expenses = screen.getByText('expenses').closest('li')!;
    expect(within(expenses).getByText('changes ask first')).toBeInTheDocument();
    expect(within(expenses).getByText('Neo can’t open that SQLite file.')).toBeInTheDocument();
  });

  it('says how to ask without the local model', async () => {
    serve([connection()], false);
    render(<Databases />);
    expect(
      await screen.findByText('Plain-English questions need the model on this computer'),
    ).toBeInTheDocument();
  });

  it('adds a database from a pasted URL, read-only unless changes are allowed', async () => {
    serve([]);
    render(<Databases />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add database' }));
    const dialog = screen.getByRole('dialog', { name: 'Add a database' });
    fireEvent.change(within(dialog).getByLabelText('Or paste a connection URL'), {
      target: { value: 'postgres://neo_reader:pw@db.local:6543/shop' },
    });
    expect(within(dialog).getByLabelText('Name')).toHaveValue('shop');
    expect(within(dialog).getByLabelText('Port')).toHaveValue('6543');

    fireEvent.click(within(dialog).getByRole('button', { name: 'Test connection' }));
    expect(await within(dialog).findByText(/read-only session/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent('POST /api/v1/databases')).toHaveLength(1));
    expect(sent('POST /api/v1/databases')[0]).toEqual({
      name: 'shop',
      kind: 'postgres',
      host: 'db.local',
      port: 6543,
      database_name: 'shop',
      username: 'neo_reader',
      path: null,
      ssl_mode: 'auto',
      allow_writes: false,
      password: 'pw',
    });
  });

  it('adds a SQLite file without host, user or password', async () => {
    serve([]);
    render(<Databases />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add database' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('radio', { name: /SQLite file/ }));
    expect(within(dialog).queryByLabelText('Host')).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('File'), {
      target: { value: '/Users/me/Expenses 2026.sqlite' },
    });
    fireEvent.click(within(dialog).getByRole('switch', { name: 'Allow changes' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent('POST /api/v1/databases')).toHaveLength(1));
    expect(sent('POST /api/v1/databases')[0]).toMatchObject({
      name: 'expenses_2026',
      kind: 'sqlite',
      path: '/Users/me/Expenses 2026.sqlite',
      host: null,
      allow_writes: true,
    });
    expect(sent('POST /api/v1/databases')[0]).not.toHaveProperty('password');
  });

  it('keeps the saved password when editing and removes only after a second click', async () => {
    serve([connection()]);
    render(<Databases />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    const dialog = screen.getByRole('dialog', { name: 'Edit shop_db' });
    expect(within(dialog).queryByRole('radiogroup')).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('switch', { name: 'Allow changes' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent('PATCH /api/v1/databases/dbc_1')).toHaveLength(1));
    const update = sent('PATCH /api/v1/databases/dbc_1')[0] as Record<string, unknown>;
    expect(update.allow_writes).toBe(true);
    expect(update).not.toHaveProperty('password');
    expect(update).not.toHaveProperty('kind');

    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    const again = screen.getByRole('dialog');
    fireEvent.click(within(again).getByRole('button', { name: 'Remove' }));
    expect(sent('DELETE /api/v1/databases/dbc_1')).toHaveLength(0);
    expect(within(again).getByText(/The database itself is not touched/)).toBeInTheDocument();
    fireEvent.click(within(again).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(sent('DELETE /api/v1/databases/dbc_1')).toHaveLength(1));
  });
});
