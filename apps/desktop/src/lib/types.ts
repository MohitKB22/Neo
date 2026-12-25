/** Types mirroring `privia_shared`. Kept in one file so drift is obvious. */

export type RiskLevel = 'none' | 'low' | 'medium' | 'high' | 'critical';
export type RunStatus =
  'pending' | 'running' | 'awaiting_confirmation' | 'completed' | 'failed' | 'denied';
export type ProcessingLocation = 'local' | 'cloud' | 'none';
export type GrantState = 'granted' | 'denied' | 'not_requested' | 'expired';
export type IntegrationStatus =
  'ready' | 'not_configured' | 'unavailable' | 'auth_required' | 'error';

export interface ApiError {
  error: {
    code: string;
    message: string;
    request_id: string | null;
    details: Record<string, unknown>;
  };
}

export interface ToolCall {
  id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  risk_level: RiskLevel;
  justification: string;
  requires_confirmation: boolean;
}

export interface ToolResult {
  call_id: string;
  tool_name: string;
  success: boolean;
  data: unknown;
  error: string | null;
  error_code: string | null;
  duration_ms: number;
  metadata: Record<string, unknown>;
  accessed_resources: string[];
  truncated: boolean;
}

export interface ConfirmationRequest {
  id: string;
  run_id: string;
  tool_name: string;
  title: string;
  summary: string;
  risk_level: RiskLevel;
  details: Record<string, string>;
  target: string | null;
  destructive: boolean;
}

export interface PermissionPrompt {
  tool_name: string;
  missing_scopes: string[];
  resources: string[];
  out_of_scope_resources: string[];
  rationale: string;
}

export interface ChatResponse {
  run_id: string;
  request_id: string;
  session_id: string;
  response: string;
  status: RunStatus;
  intent: string;
  processing_location: ProcessingLocation;
  model_used: string | null;
  tool_calls: ToolCall[];
  tool_results: ToolResult[];
  pending_confirmation: ConfirmationRequest | null;
  accessed_resources: string[];
  permission_prompt: PermissionPrompt | null;
  duration_ms: number;
  audio_base64: string | null;
}

export interface ModelInfo {
  provider: string;
  model: string;
  available: boolean;
  location: string;
  detail: string;
  latency_ms: number | null;
  /** Limits the provider itself reported. Never estimated by Neo. */
  quota?: Record<string, unknown> | null;
}

export type RoutingMode = 'local_first' | 'selected';

export interface RoutingPolicy {
  mode: RoutingMode;
  cloud_provider: string | null;
  fallback: string[];
}

/** A cloud provider as AI Model Hub sees it. Never carries a key. */
export interface CloudProvider {
  id: string;
  label: string;
  location: 'cloud';
  default_model: string;
  env_var: string;
  key_url: string;
  docs_url: string;
  privacy_note: string;
  limits_note: string;
  warning: string;
  tags: string[];
  configured: boolean;
  key_source: 'secret_store' | 'environment' | null;
  model: string;
  selected: boolean;
  fallback: boolean;
}

export interface ModelHubState {
  local: {
    id: 'ollama' | 'lmstudio' | 'heuristic';
    label: string;
    location: 'local';
    provider: string;
    model: string;
    ollama_url: string;
    lmstudio_url?: string;
  };
  providers: CloudProvider[];
  routing: RoutingPolicy;
  cloud_enabled: boolean;
  cloud_permission: boolean;
  data_leaving_device: boolean;
}

export interface ProviderModel {
  id: string;
  free?: boolean;
  context_window?: number;
}

export interface ProviderTest {
  provider: CloudProvider;
  health: ModelInfo;
  models: ProviderModel[];
}

export interface IntegrationInfo {
  name: string;
  family: string;
  provider: string;
  status: IntegrationStatus;
  capabilities: string[];
  detail: string;
  authenticated: boolean;
}

export interface StatusResponse {
  version: string;
  app_env: string;
  uptime_seconds: number;
  python: string;
  platform: string;
  database: { path: string; schema_version: number; size_bytes: number };
  models: {
    local: ModelInfo;
    cloud: ModelInfo | null;
    routing?: RoutingPolicy;
  };
  speech: { stt: IntegrationInfo; tts: IntegrationInfo };
  integrations: IntegrationInfo[];
  privacy: {
    cloud_processing_enabled: boolean;
    telemetry_enabled: boolean;
    data_leaving_device: boolean;
  };
  tools: number;
  warnings: string[];
}

export interface ScopeInfo {
  scope: string;
  family: string;
  description: string;
  state: GrantState;
  resources: string[];
  session_only: boolean;
  expires_at: string | null;
}

export interface AuditEvent {
  id: string;
  timestamp: string;
  action: string;
  session_id: string | null;
  run_id: string | null;
  request_id: string | null;
  actor: string;
  tool_name: string | null;
  target: string | null;
  outcome: 'success' | 'failure' | 'denied' | 'pending';
  detail: Record<string, unknown>;
}

export interface Note {
  id: string;
  title: string;
  body: string;
  tags: string[];
  created_at: string;
  updated_at: string;
  pinned: boolean;
}

export interface FileEntry {
  path: string;
  name: string;
  is_dir: boolean;
  size_bytes: number;
  modified_at: string | null;
  extension: string;
  mime_type: string | null;
}

export interface ToolSpec {
  name: string;
  family: string;
  description: string;
  scopes: string[];
  risk_level: RiskLevel;
  requires_confirmation: boolean;
  timeout_seconds: number;
  returns_untrusted_content: boolean;
  input_schema: Record<string, unknown>;
}

export interface PrivacyState {
  local_processing: boolean;
  cloud_processing: boolean;
  cloud_provider: string | null;
  current_llm: ModelInfo | null;
  stt_available: boolean;
  tts_available: boolean;
  telemetry_enabled: boolean;
  data_leaving_device: boolean;
  allowed_directories: string[];
  terminal_roots: string[];
  integrations: IntegrationInfo[];
  grants: { scope: string; state: string; resources: string[]; granted: boolean }[];
  recent_activity: AuditEvent[];
  database_path: string;
  /** Items left by removed features (memories, email drafts, notebooks). */
  retired_data?: Record<string, number>;
}

export type ChatMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: number;
  runId?: string;
  toolCalls?: ToolCall[];
  toolResults?: ToolResult[];
  accessed?: string[];
  location?: ProcessingLocation;
  model?: string | null;
  durationMs?: number;
  pending?: boolean;
  failed?: boolean;
  /** Tokens are still arriving. */
  streaming?: boolean;
  /** The user pressed Stop before the reply finished. */
  stopped?: boolean;
  /** What the assistant is doing right now, while streaming. */
  activity?: string;
  /** The user message this reply answers, for Regenerate. */
  prompt?: string;
};

/** An app that runs models on this computer (2.2: Ollama or LM Studio). */
export interface LocalApp {
  id: 'ollama' | 'lmstudio';
  label: string;
  url: string;
  running: boolean;
  models: string[];
  active: boolean;
}

export interface ModelsResponse {
  local_provider: 'ollama' | 'lmstudio' | 'heuristic';
  ollama_url: string;
  lmstudio_url: string;
  local_apps: LocalApp[];
  local: ModelInfo;
  installed: string[];
  cloud: ModelInfo | null;
  cloud_enabled: boolean;
}

export interface Preferences {
  onboarding_completed: boolean;
  start_screen: 'home' | 'workspace';
  sidebar_collapsed: boolean;
  reduce_motion: boolean;
  home_news: boolean;
  home_cards: boolean;
}

export interface Session {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
}

/** Events from `/api/v1/chat/stream`. */
export type StreamEvent =
  | { type: 'start'; session_id: string; request_id: string }
  | { type: 'status'; phase: string; message: string }
  | { type: 'tool'; tool: string; justification: string }
  | { type: 'token'; text: string }
  | { type: 'confirmation'; confirmation: ConfirmationRequest }
  | { type: 'error'; code: string; message: string }
  | {
      type: 'done';
      run_id: string;
      status: RunStatus;
      intent: string;
      response: string;
      accessed_resources: string[];
      processing_location: ProcessingLocation;
      model_used: string | null;
      duration_ms: number;
      tool_calls: ToolCall[];
      tool_results: ToolResult[];
      permission_prompt: PermissionPrompt | null;
    };

export interface PendingApproval {
  id: string;
  session_id: string;
  tool_name: string;
  title: string;
  summary: string;
  risk_level: RiskLevel;
  created_at: string;
  expires_at: string;
  confirmation: ConfirmationRequest;
}

export type VoiceMode = 'local' | 'gemini';

export type VoiceServerState =
  | 'idle'
  | 'connecting'
  | 'listening'
  | 'processing'
  | 'speaking'
  | 'interrupted'
  | 'disconnected'
  | 'error';

export interface VoicePreferences {
  mode: VoiceMode;
  live_model: string;
  live_voice: string | null;
  live_tools: boolean;
  live_web: boolean;
}

export interface VoiceAgentStatus {
  preferences: VoicePreferences;
  local: {
    available: boolean;
    detail: string | null;
    speech_output: boolean;
    speech_output_detail: string | null;
  };
  gemini: {
    key_configured: boolean;
    cloud_processing: boolean;
    cloud_inference: boolean;
    allowed: boolean;
    reason: string;
    default_model: string;
    free_tier_models: string[];
    voices: string[];
    notice: string;
    never_offered_tools: string[];
  };
  active: boolean;
}

/** What the backend sends over the voice socket (audio arrives as binary frames). */
export type VoiceEvent =
  | {
      type: 'ready';
      mode: VoiceMode;
      session_id: string;
      processing: string;
      speech_output: boolean;
      model?: string;
      tools?: boolean;
      web?: boolean;
    }
  | { type: 'state'; state: VoiceServerState }
  | { type: 'audio_format'; sample_rate: number }
  | { type: 'transcript'; role: 'user' | 'assistant'; text: string; final: boolean }
  | { type: 'speech_started' }
  | { type: 'interrupted' }
  | { type: 'turn_complete' }
  | {
      type: 'tool';
      name: string;
      status: 'running' | 'done' | 'failed' | 'awaiting_confirmation';
      accessed_resources?: string[];
    }
  | { type: 'activity'; event: { type: string; message?: string; tool?: string } }
  | { type: 'confirmation'; confirmation: ConfirmationRequest }
  | { type: 'confirmation_result'; confirmation_id: string; approved: boolean }
  | { type: 'notice'; message: string }
  | { type: 'error'; code: string; message: string; recoverable: boolean };

// -- Home: system status and news ----------------------------------------------

export interface SystemPerformance {
  cpu_percent: number;
  cpu_count: number;
  memory_percent: number;
  memory_used_gb: number;
  memory_total_gb: number;
  storage: { percent: number | null; used_gb: number | null; total_gb: number | null };
  network_connected: boolean;
  battery: { percent: number; plugged_in: boolean | null } | null;
  uptime_hours: number;
}

export interface Headline {
  title: string;
  url: string;
  source: string;
  topic: string;
  published: string | null;
  summary: string;
}

export interface HeadlinesResult {
  topic: string;
  count: number;
  headlines: Headline[];
  unavailable_sources: string[];
}

export type DatabaseKind = 'postgres' | 'mysql' | 'sqlite';

export interface DatabaseStatus {
  ok?: boolean;
  state: 'connected' | 'error' | 'unknown';
  version?: string;
  tables?: number;
  read_only_session?: boolean;
  detail?: string;
}

/** A database the person connected. The password never comes back. */
export interface DatabaseConnection {
  id: string;
  name: string;
  kind: DatabaseKind;
  label: string;
  host: string | null;
  port: number | null;
  database_name: string | null;
  username: string | null;
  path: string | null;
  ssl_mode: string;
  ssl: string;
  allow_writes: boolean;
  address: string;
  has_password: boolean;
  status: DatabaseStatus;
  tables: number | null;
}

export interface DatabaseFields {
  name?: string;
  kind?: DatabaseKind;
  host?: string | null;
  port?: number | null;
  database_name?: string | null;
  username?: string | null;
  path?: string | null;
  ssl_mode?: string;
  allow_writes?: boolean;
  /** Sent once; stored in the secret store, never returned. Omit to keep, "" to remove. */
  password?: string | null;
}

export interface DatabaseList {
  databases: DatabaseConnection[];
  local_model: { available: boolean; model: string; detail: string };
}

export interface DatabaseTable {
  name: string;
  view: boolean;
  comment: string;
  columns: { name: string; type: string; primary_key: boolean; references: string | null }[];
}

/** What db.query returns: the SQL that ran and the rows it read. */
export interface DatabaseQueryResult {
  database: string;
  kind: DatabaseKind;
  label: string;
  read_only: boolean;
  generated: boolean;
  sql: string;
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  duration_ms: number;
}

/** A file the person gave Neo; Neo keeps its own copy in its uploads folder. */
export interface UploadedFile {
  id: string;
  name: string;
  path: string;
  size_bytes: number;
  media_type: string;
  created_at: string;
  /** Conversations that attached or read it. */
  conversations: number;
  /** Neo's copy is gone from disk (deleted outside Neo). */
  missing: boolean;
}

export interface UploadList {
  uploads: UploadedFile[];
  total_bytes: number;
  folder: string;
  max_bytes: number;
}

export type MemoryKind = 'about_you' | 'preference' | 'data';

/** Something Neo remembers, or a suggestion waiting in Settings › Memory. */
export interface MemoryItem {
  id: string;
  content: string;
  kind: MemoryKind;
  /** restored: from PRIVIA 2.0 · told: asked in chat · suggested: kept from a suggestion · added: in Settings */
  source: 'restored' | 'told' | 'suggested' | 'added';
  status: 'kept' | 'suggested';
  subject: string | null;
  pinned: boolean;
  use_count: number;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
  /** Title of the conversation it came from, if any. */
  conversation: string | null;
}

export interface MemorySettings {
  enabled: boolean;
  suggest: boolean;
  history: boolean;
}

export interface MemoryOverview {
  settings: MemorySettings;
  counts: {
    memories: number;
    restored: number;
    suggestions: number;
    past_conversations: number;
    by_kind: Record<MemoryKind, number>;
  };
  memories: MemoryItem[];
  suggestions: MemoryItem[];
}
