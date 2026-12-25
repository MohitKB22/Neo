import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { UploadedFile } from '@/lib/types';
import { GivenToNeo } from './GivenToNeo';

function file(patch: Partial<UploadedFile> = {}): UploadedFile {
  return {
    id: 'upl_1',
    name: 'Q3-report.pdf',
    path: '/Users/me/.privia/uploads/upl_1/Q3-report.pdf',
    size_bytes: 2_400_000,
    media_type: 'application/pdf',
    created_at: new Date().toISOString(),
    conversations: 2,
    missing: false,
    ...patch,
  };
}

const calls: { key: string; body: unknown }[] = [];

function serve(uploads: UploadedFile[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      const parsed = new URL(url, 'http://localhost');
      const key = `${init.method ?? 'GET'} ${parsed.pathname}${parsed.search}`;
      calls.push({ key, body: init.body });
      let reply: unknown = {};
      if (key === 'GET /api/v1/uploads') {
        reply = {
          uploads,
          total_bytes: uploads.reduce((sum, u) => sum + u.size_bytes, 0),
          folder: '/Users/me/.privia/uploads',
          max_bytes: 25 * 1024 * 1024,
        };
      } else if (key === 'POST /api/v1/uploads') {
        reply = { uploads: [file({ id: 'upl_9', name: 'new.txt', conversations: 0 })] };
      } else if (key.startsWith('DELETE /api/v1/uploads?confirm=all')) {
        reply = { deleted: uploads.length };
      } else if (key.startsWith('DELETE /api/v1/uploads/')) {
        reply = { deleted: { id: 'x', name: 'x', conversations: 0 } };
      } else if (key.endsWith('/open')) {
        reply = { opened: 'x' };
      }
      return Promise.resolve(new Response(JSON.stringify(reply), { status: 200 }));
    }),
  );
}

afterEach(() => {
  calls.length = 0;
  vi.unstubAllGlobals();
});

const made = (prefix: string) => calls.filter((c) => c.key.startsWith(prefix));

describe('My Files › Given to Neo', () => {
  it('lists the files with their size and where they were used', async () => {
    serve([
      file(),
      file({ id: 'upl_2', name: 'sales.csv', size_bytes: 812_000, conversations: 0 }),
    ]);
    render(<GivenToNeo />);
    expect(await screen.findByText('Q3-report.pdf')).toBeInTheDocument();
    expect(screen.getByText(/used in 2 conversations/)).toBeInTheDocument();
    expect(screen.getByText(/not used yet/)).toBeInTheDocument();
    expect(screen.getByText('PDF')).toBeInTheDocument();
    expect(screen.getByText(/2 files/)).toBeInTheDocument();
  });

  it('asks before deleting one file and says what happens', async () => {
    serve([file()]);
    render(<GivenToNeo />);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Q3-report.pdf' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Delete Q3-report.pdf from Neo?' });
    expect(within(dialog).getByText(/deletes its copy and the text it read/)).toBeInTheDocument();
    expect(within(dialog).getByText(/The 2 conversations keep their messages/)).toBeInTheDocument();
    expect(within(dialog).getByText(/not touched/)).toBeInTheDocument();
    expect(made('DELETE')).toHaveLength(0);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(made('DELETE')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'Delete Q3-report.pdf' }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }),
    );
    await waitFor(() => expect(made('DELETE /api/v1/uploads/upl_1')).toHaveLength(1));
  });

  it('deletes the selected files, or all of them after confirming', async () => {
    serve([file(), file({ id: 'upl_2', name: 'sales.csv' }), file({ id: 'upl_3', name: 'a.png' })]);
    render(<GivenToNeo />);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select sales.csv' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select a.png' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete selected (2)' }));
    const some = screen.getByRole('alertdialog', { name: 'Delete 2 files from Neo?' });
    fireEvent.click(within(some).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(made('DELETE /api/v1/uploads/')).toHaveLength(2));
    expect(made('DELETE /api/v1/uploads/upl_1')).toHaveLength(0);

    fireEvent.click(await screen.findByRole('button', { name: 'Delete all files given to Neo' }));
    const all = screen.getByRole('alertdialog', { name: 'Delete all 3 files given to Neo?' });
    fireEvent.click(within(all).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(made('DELETE /api/v1/uploads?confirm=all')).toHaveLength(1));
  });

  it('uploads chosen files as form data and opens a copy', async () => {
    serve([file()]);
    render(<GivenToNeo />);
    const input = await screen.findByLabelText('Choose files to give Neo');
    const chosen = new File(['hello'], 'new.txt', { type: 'text/plain' });
    fireEvent.change(input, { target: { files: [chosen] } });
    await waitFor(() => expect(made('POST /api/v1/uploads')).toHaveLength(1));
    const body = made('POST /api/v1/uploads')[0]!.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect((body.get('files') as File).name).toBe('new.txt');

    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    await waitFor(() => expect(made('POST /api/v1/uploads/upl_1/open')).toHaveLength(1));
  });

  it('shows an empty state with the upload button', async () => {
    serve([]);
    render(<GivenToNeo />);
    expect(await screen.findByText('You haven’t given Neo any files')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload…' })).toBeInTheDocument();
  });
});
