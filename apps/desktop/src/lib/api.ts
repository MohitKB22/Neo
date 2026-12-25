/**
 * The single place the client talks to the backend.
 *
 * Every failure becomes an `ApiRequestError` carrying the server's stable error
 * code, so screens can react to `TOOL_PERMISSION_DENIED` or
 * `CONFIRMATION_REQUIRED` without string matching on messages.
 */

import { getConnection } from './connection';
import { readEventStream } from './sse';
import type {
  AuditEvent,
  ChatResponse,
  DatabaseConnection,
  DatabaseFields,
  DatabaseList,
  DatabaseStatus,
  DatabaseTable,
  MemoryItem,
  MemoryKind,
  MemoryOverview,
  MemorySettings,
  UploadList,
  UploadedFile,
  FileEntry,
  ModelHubState,
  ModelsResponse,
  PendingApproval,
  Note,
  Preferences,
  SystemPerformance,
  VoiceAgentStatus,
  VoicePreferences,
  PrivacyState,
  ProviderModel,
  ProviderTest,
  RoutingPolicy,
  ScopeInfo,
  StatusResponse,
  StreamEvent,
  ToolResult,
  ToolSpec,
} from './types';

const OFFLINE_MESSAGE =
  'Neo cannot reach its backend. If you run from source, start it with `make dev-api`.';

export class ApiRequestError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly status: number,
    public readonly details: Record<string, unknown> = {},
    public readonly requestId: string | null = null,
  ) {
    super(message);
    this.name = 'ApiRequestError';
  }

  get isPermission() {
    return this.code === 'TOOL_PERMISSION_DENIED';
  }
  get isConfirmation() {
    return this.code === 'CONFIRMATION_REQUIRED';
  }
  get isOffline() {
    return this.code === 'NETWORK_UNREACHABLE';
  }
}

/** True when an error means "Neo has not been allowed to do this yet". */
export function isPermissionError(error: ApiRequestError | null | undefined): boolean {
  return Boolean(error && (error.code === 'TOOL_PERMISSION_DENIED' || error.isPermission));
}

/** Send a request with the connection's base URL and token. */
async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const connection = await getConnection();
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !(init.body instanceof FormData)) {
    headers.set('content-type', 'application/json');
  }
  if (connection.token) headers.set('authorization', `Bearer ${connection.token}`);
  try {
    return await fetch(`${connection.base}${path}`, { ...init, headers });
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') throw caught;
    throw new ApiRequestError('NETWORK_UNREACHABLE', OFFLINE_MESSAGE, 0);
  }
}

async function failure(response: Response): Promise<ApiRequestError> {
  const text = await response.text();
  let payload: unknown = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = null;
  }
  const envelope = (payload as { error?: Record<string, unknown> } | null)?.error;
  return new ApiRequestError(
    String(envelope?.code ?? 'INTERNAL_ERROR'),
    String(envelope?.message ?? `Request failed with status ${response.status}.`),
    response.status,
    (envelope?.details as Record<string, unknown>) ?? {},
    (envelope?.request_id as string) ?? response.headers.get('x-request-id'),
  );
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, init);

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    const envelope = (payload as { error?: Record<string, unknown> } | null)?.error;
    throw new ApiRequestError(
      String(envelope?.code ?? 'INTERNAL_ERROR'),
      String(envelope?.message ?? `Request failed with status ${response.status}.`),
      response.status,
      (envelope?.details as Record<string, unknown>) ?? {},
      (envelope?.request_id as string) ?? response.headers.get('x-request-id'),
    );
  }
  return payload as T;
}

export interface ChatStreamBody {
  message: string;
  session_id?: string | null;
  confirmation_id?: string | null;
  confirm?: boolean | null;
  prefer?: 'local' | 'cloud' | null;
}

/**
 * Stream one turn. Resolves when the stream ends. Aborting `signal` closes the
 * connection; the backend cancels the run and records it as stopped.
 */
async function chatStream(
  body: ChatStreamBody,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await send('/api/v1/chat/stream', {
    method: 'POST',
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw await failure(response);
  await readEventStream(response, (data) => onEvent(data as unknown as StreamEvent), signal);
}

const get = <T>(path: string) => request<T>(path);
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
const put = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'PATCH', body: JSON.stringify(body) });
const del = <T>(path: string, body?: unknown) =>
  request<T>(path, {
    method: 'DELETE',
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const api = {
  health: () =>
    get<{ status: string; version: string; checks: Record<string, unknown> }>('/health'),
  status: () => get<StatusResponse>('/api/v1/status'),
  metrics: () =>
    get<{ counters: Record<string, number>; timers: Record<string, Record<string, number>> }>(
      '/api/v1/metrics',
    ),

  chat: (body: {
    message: string;
    session_id?: string | null;
    confirmation_id?: string | null;
    confirm?: boolean | null;
    speak?: boolean;
    prefer?: string | null;
  }) => post<ChatResponse>('/api/v1/chat', body),

  chatStream,

  models: () => get<ModelsResponse>('/api/v1/models'),
  setLocalModel: (model: string, provider?: 'ollama' | 'lmstudio') =>
    put<{ local: ModelsResponse['local'] }>('/api/v1/models/local', {
      model,
      ...(provider ? { provider } : {}),
    }),

  // AI Model Hub. A key is sent once, to be stored; no call ever returns one.
  modelHub: () => get<ModelHubState>('/api/v1/models/providers'),
  saveProviderKey: (id: string, apiKey: string) =>
    put<ModelHubState>(`/api/v1/models/providers/${encodeURIComponent(id)}/key`, {
      api_key: apiKey,
    }),
  removeProviderKey: (id: string) =>
    del<ModelHubState>(`/api/v1/models/providers/${encodeURIComponent(id)}/key`),
  testProvider: (id: string) =>
    post<ProviderTest>(`/api/v1/models/providers/${encodeURIComponent(id)}/test`),
  providerModels: (id: string) =>
    get<{ provider: string; models: ProviderModel[]; model: string }>(
      `/api/v1/models/providers/${encodeURIComponent(id)}/models`,
    ),
  setProviderModel: (id: string, model: string) =>
    put<ModelHubState>(`/api/v1/models/providers/${encodeURIComponent(id)}/model`, { model }),
  setActiveModel: (provider: string, model: string) =>
    put<ModelHubState>('/api/v1/models/active', { provider, model }),
  setRouting: (
    patch: Partial<Omit<RoutingPolicy, 'cloud_provider'>> & { cloud_provider?: string },
  ) => put<ModelHubState>('/api/v1/models/routing', patch),

  approvals: () => get<{ count: number; approvals: PendingApproval[] }>('/api/v1/approvals'),

  preferences: () => get<Preferences>('/api/v1/preferences'),
  setPreferences: (patch: Partial<Preferences>) => put<Preferences>('/api/v1/preferences', patch),

  sessions: () => get<{ sessions: Record<string, unknown>[] }>('/api/v1/sessions'),
  createSession: (title = 'New conversation') =>
    post<{ session_id: string }>('/api/v1/sessions', { title }),
  session: (id: string) =>
    get<{ session: Record<string, unknown>; messages: Record<string, unknown>[] }>(
      `/api/v1/sessions/${id}`,
    ),
  deleteSession: (id: string) => del<{ deleted: string }>(`/api/v1/sessions/${id}`),

  tools: () => get<ToolSpec[]>('/api/v1/tools'),
  execute: (tool_name: string, args: Record<string, unknown>, confirmationId?: string) =>
    post<ToolResult>('/api/v1/tools/execute', {
      tool_name,
      arguments: args,
      confirmation_id: confirmationId ?? null,
    }),

  permissions: () =>
    get<{ scopes: ScopeInfo[]; allowed_directories: string[]; terminal_roots: string[] }>(
      '/api/v1/permissions',
    ),
  setPermission: (scope: string, grant: boolean, resources: string[] = []) =>
    post<{ scope: string; state: string }>('/api/v1/permissions', { scope, grant, resources }),
  addDirectory: (path: string) =>
    post<{ allowed_directories: string[] }>('/api/v1/permissions/directories', { path }),
  removeDirectory: (path: string) =>
    del<{ allowed_directories: string[] }>('/api/v1/permissions/directories', { path }),
  resetPermissions: () => post<{ revoked: number }>('/api/v1/permissions/reset'),

  notes: (query = '') =>
    get<{ count: number; notes: Note[] }>(`/api/v1/notes?query=${encodeURIComponent(query)}`),
  createNote: (title: string, body: string, tags: string[] = []) =>
    post<Note>('/api/v1/notes', { title, body, tags }),
  updateNote: (id: string, patch: Partial<Note>) => put<Note>(`/api/v1/notes/${id}`, patch),
  deleteNote: (id: string) => del<{ deleted: string }>(`/api/v1/notes/${id}`),

  fileRoots: () =>
    get<{ roots: { path: string; exists: boolean; name: string }[] }>('/api/v1/files/roots'),
  listDirectory: (path: string) =>
    get<{ path: string; count: number; entries: FileEntry[] }>(
      `/api/v1/files/list?path=${encodeURIComponent(path)}`,
    ),
  searchFiles: (query: string, contents = false) =>
    get<{ count: number; files: FileEntry[] }>(
      `/api/v1/files/search?query=${encodeURIComponent(query)}&contents=${contents}`,
    ),
  readFile: (path: string) =>
    get<{ path: string; text: string; truncated: boolean; bytes_read: number }>(
      `/api/v1/files/read?path=${encodeURIComponent(path)}`,
    ),

  audit: (params: { limit?: number; action?: string; minutes?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.limit) search.set('limit', String(params.limit));
    if (params.action) search.set('action', params.action);
    if (params.minutes) search.set('minutes', String(params.minutes));
    return get<{ count: number; total: number; events: AuditEvent[] }>(
      `/api/v1/audit?${search.toString()}`,
    );
  },
  runs: () => get<{ runs: Record<string, unknown>[] }>('/api/v1/audit/runs'),
  run: (id: string) => get<Record<string, unknown>>(`/api/v1/audit/runs/${id}`),

  privacy: () => get<PrivacyState>('/api/v1/privacy'),
  setPrivacy: (patch: Record<string, unknown>) =>
    post<{ changed: Record<string, unknown> }>('/api/v1/privacy', patch),
  exportData: () => get<Record<string, unknown>>('/api/v1/privacy/export'),
  purge: (options: {
    conversations?: boolean;
    audit_log?: boolean;
    retired?: boolean;
    memories?: boolean;
    uploads?: boolean;
  }) => {
    // Name every category, so a button only ever deletes what its label says.
    const search = new URLSearchParams();
    const all = {
      conversations: false,
      audit_log: false,
      retired: false,
      memories: false,
      uploads: false,
    };
    Object.entries({ ...all, ...options }).forEach(([k, v]) => search.set(k, String(Boolean(v))));
    return post<{ deleted: Record<string, number> }>(`/api/v1/privacy/purge?${search.toString()}`);
  },

  integrations: () => get<{ integrations: IntegrationInfoList }>('/api/v1/integrations'),
  secrets: () =>
    get<{
      backends: string[];
      writable_backend: string;
      stored_keys: string[];
      settable_keys: string[];
    }>('/api/v1/integrations/secrets'),
  setSecret: (key: string, value: string) =>
    post<{ stored: string; backend: string }>('/api/v1/integrations/secrets', { key, value }),
  deleteSecret: (key: string) => del<{ deleted: string }>(`/api/v1/integrations/secrets/${key}`),

  databases: () => get<DatabaseList>('/api/v1/databases'),
  testDatabase: (fields: DatabaseFields) => post<DatabaseStatus>('/api/v1/databases/test', fields),
  addDatabase: (fields: DatabaseFields) =>
    post<{ database: DatabaseConnection }>('/api/v1/databases', fields),
  updateDatabase: (id: string, fields: DatabaseFields) =>
    patch<{ database: DatabaseConnection }>(`/api/v1/databases/${id}`, fields),
  refreshDatabase: (id: string) =>
    post<{ database: DatabaseConnection; test: DatabaseStatus }>(`/api/v1/databases/${id}/refresh`),
  databaseSchema: (id: string) =>
    get<{ database: string; tables: DatabaseTable[] }>(`/api/v1/databases/${id}/schema`),
  removeDatabase: (id: string) => del<{ removed: string }>(`/api/v1/databases/${id}`),

  memory: () => get<MemoryOverview>('/api/v1/memory'),
  setMemorySettings: (changes: Partial<MemorySettings>) =>
    put<{ settings: MemorySettings }>('/api/v1/memory/settings', changes),
  addMemory: (body: { content: string; kind?: MemoryKind }) =>
    post<{ memory: MemoryItem }>('/api/v1/memory', body),
  editMemory: (
    id: string,
    changes: { content?: string; kind?: MemoryKind; pinned?: boolean; subject?: string },
  ) => patch<{ memory: MemoryItem }>(`/api/v1/memory/${id}`, changes),
  keepMemory: (id: string, content?: string) =>
    post<{ memory: MemoryItem }>(`/api/v1/memory/${id}/keep`, content ? { content } : {}),
  dismissMemory: (id: string) => post<{ dismissed: string }>(`/api/v1/memory/${id}/dismiss`),
  deleteMemory: (id: string) => del<{ deleted: string }>(`/api/v1/memory/${id}`),
  deleteAllMemories: () => del<{ deleted: number }>('/api/v1/memory?confirm=all'),
  exportMemories: () =>
    get<{ memories: MemoryItem[]; suggestions: MemoryItem[] }>('/api/v1/memory/export'),

  uploads: () => get<UploadList>('/api/v1/uploads'),
  addUploads: (files: File[]) => {
    const form = new FormData();
    for (const file of files) form.append('files', file, file.name);
    return request<{ uploads: UploadedFile[] }>('/api/v1/uploads', { method: 'POST', body: form });
  },
  openUpload: (id: string) => post<{ opened: string }>(`/api/v1/uploads/${id}/open`),
  deleteUpload: (id: string) =>
    del<{ deleted: { id: string; name: string; conversations: number } }>(`/api/v1/uploads/${id}`),
  deleteAllUploads: () => del<{ deleted: number }>('/api/v1/uploads?confirm=all'),

  voiceStatus: () => get<Record<string, unknown>>('/api/v1/voice/status'),
  voiceAgent: () => get<VoiceAgentStatus>('/api/v1/voice/agent'),
  systemPerformance: () => get<SystemPerformance>('/api/v1/system/performance'),
  updateVoiceAgent: (patch: Partial<VoicePreferences>) =>
    put<VoiceAgentStatus>('/api/v1/voice/agent', patch),
  voiceAgentModels: () =>
    get<{ models: string[]; free_tier_models: string[] }>('/api/v1/voice/agent/models'),
  synthesize: (text: string) =>
    post<{ audio_base64: string; format: string }>('/api/v1/voice/synthesize', { text }),
  transcribe: async (blob: Blob) => {
    const form = new FormData();
    form.append('audio', blob, 'speech.wav');
    return request<{
      text: string;
      speech_detected: boolean;
      message?: string;
      latency_ms: number;
    }>('/api/v1/voice/transcribe', { method: 'POST', body: form });
  },
};

type IntegrationInfoList = import('./types').IntegrationInfo[];

/**
 * Subscribe to the live audit stream. Returns an unsubscribe function.
 * Uses fetch rather than EventSource so the API token can be sent.
 */
export function subscribeToActivity(onEvent: (event: AuditEvent) => void): () => void {
  const controller = new AbortController();
  void (async () => {
    try {
      const response = await send('/api/v1/audit/stream', { signal: controller.signal });
      if (!response.ok) return;
      await readEventStream(
        response,
        (data) => onEvent(data as unknown as AuditEvent),
        controller.signal,
      );
    } catch {
      /* the feed is best effort; the Activity screen also loads history */
    }
  })();
  return () => controller.abort();
}
