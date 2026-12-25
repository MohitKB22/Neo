import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { PrivacyState } from '@/lib/types';
import { Privacy } from './Privacy';

function state(patch: Partial<PrivacyState> = {}): PrivacyState {
  return {
    local_processing: true,
    cloud_processing: false,
    cloud_provider: null,
    current_llm: null,
    stt_available: false,
    tts_available: false,
    telemetry_enabled: false,
    data_leaving_device: false,
    allowed_directories: [],
    terminal_roots: [],
    integrations: [],
    grants: [],
    recent_activity: [],
    database_path: '/tmp/privia.db',
    retired_data: {},
    ...patch,
  };
}

const calls: string[] = [];

function serve(privacy: PrivacyState) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      const parsed = new URL(url, 'http://localhost');
      const key = `${init.method ?? 'GET'} ${parsed.pathname}`;
      calls.push(`${key}?${parsed.searchParams.toString()}`);
      const body =
        key === 'GET /api/v1/privacy'
          ? privacy
          : key === 'GET /api/v1/permissions'
            ? { scopes: [], grants: [] }
            : key === 'POST /api/v1/privacy/purge'
              ? { deleted: { email_drafts: 3, notebooks: 1 } }
              : {};
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
    }),
  );
}

afterEach(() => {
  calls.length = 0;
  vi.unstubAllGlobals();
});

describe('Privacy Center', () => {
  it('erases memories and files given to Neo separately, each after a confirmation', async () => {
    serve(state());
    render(<Privacy />);
    await screen.findByText('Nothing is leaving this device');
    expect(screen.queryByRole('button', { name: 'Delete notebooks' })).not.toBeInTheDocument();
    expect(screen.queryByText('From features Neo no longer has')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Delete memories' }));
    expect(calls.some((c) => c.startsWith('POST /api/v1/privacy/purge'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }));
    await waitFor(() =>
      expect(calls.find((c) => c.startsWith('POST /api/v1/privacy/purge'))).toMatch(
        /memories=true/,
      ),
    );
    const sent = calls.find((c) => c.startsWith('POST /api/v1/privacy/purge'))!;
    expect(sent).not.toMatch(/uploads=true|conversations=true|retired=true/);

    fireEvent.click(screen.getByRole('button', { name: 'Delete files given to Neo' }));
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }));
    await waitFor(() =>
      expect(calls.filter((c) => c.startsWith('POST /api/v1/privacy/purge'))[1]).toMatch(
        /uploads=true/,
      ),
    );
  });

  it('lists data left by removed features and erases only that, after a confirmation', async () => {
    serve(state({ retired_data: { email_drafts: 3, notebooks: 1 } }));
    render(<Privacy />);
    await screen.findByText('From features Neo no longer has');
    expect(screen.getByText(/3 email drafts, 1 notebook\./)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Erase them' }));
    expect(calls.some((c) => c.startsWith('POST /api/v1/privacy/purge'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }));

    await waitFor(() =>
      expect(calls).toContain(
        'POST /api/v1/privacy/purge?conversations=false&audit_log=false&retired=true&memories=false&uploads=false',
      ),
    );
  });
});
