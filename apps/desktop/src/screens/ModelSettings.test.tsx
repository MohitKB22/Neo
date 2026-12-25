import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ModelsResponse } from '@/lib/types';
import { ModelSettings } from './Settings';

function models(patch: Partial<ModelsResponse> = {}): ModelsResponse {
  return {
    local_provider: 'ollama',
    ollama_url: 'http://127.0.0.1:11434',
    lmstudio_url: 'http://127.0.0.1:1234',
    local_apps: [
      {
        id: 'ollama',
        label: 'Ollama',
        url: 'http://127.0.0.1:11434',
        running: true,
        models: ['llama3.2:3b'],
        active: true,
      },
      {
        id: 'lmstudio',
        label: 'LM Studio',
        url: 'http://127.0.0.1:1234',
        running: true,
        models: ['qwen2.5-7b-instruct'],
        active: false,
      },
    ],
    local: {
      provider: 'ollama',
      model: 'llama3.2:3b',
      available: true,
      location: 'local',
      detail: '1 model(s) installed',
    } as ModelsResponse['local'],
    installed: ['llama3.2:3b'],
    cloud: null,
    cloud_enabled: false,
    ...patch,
  };
}

const sent: { key: string; body: unknown }[] = [];

function serve(response: ModelsResponse) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation((url: string, init: RequestInit = {}) => {
      const key = `${init.method ?? 'GET'} ${new URL(url, 'http://localhost').pathname}`;
      sent.push({ key, body: init.body ? JSON.parse(String(init.body)) : undefined });
      const reply = key === 'GET /api/v1/models' ? response : { local: response.local };
      return Promise.resolve(new Response(JSON.stringify(reply), { status: 200 }));
    }),
  );
}

afterEach(() => {
  sent.length = 0;
  vi.unstubAllGlobals();
});

describe('Settings › AI model', () => {
  it('offers Ollama and LM Studio and switches app by choosing a model', async () => {
    serve(models());
    render(<ModelSettings />);
    const apps = await screen.findByRole('radiogroup', { name: 'Local app' });
    expect(within(apps).getByRole('radio', { name: /Ollama/ })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(screen.getByText('In use')).toBeInTheDocument();

    fireEvent.click(within(apps).getByRole('radio', { name: /LM Studio/ }));
    expect(screen.getByText('Models in LM Studio')).toBeInTheDocument();
    expect(screen.getByText(/switch Neo to LM Studio/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Use this model' }));
    await waitFor(() =>
      expect(sent.find((s) => s.key === 'PUT /api/v1/models/local')?.body).toEqual({
        model: 'qwen2.5-7b-instruct',
        provider: 'lmstudio',
      }),
    );
  });

  it('explains how to start LM Studio when it is not running', async () => {
    const response = models();
    response.local_apps[1] = { ...response.local_apps[1]!, running: false, models: [] };
    serve(response);
    render(<ModelSettings />);
    fireEvent.click(await screen.findByRole('radio', { name: /LM Studio/ }));
    expect(screen.getByText('Set up LM Studio')).toBeInTheDocument();
    expect(screen.getByText(/lms server start/)).toBeInTheDocument();
    expect(screen.getByText(/\(not running\)/)).toBeInTheDocument();
  });
});
