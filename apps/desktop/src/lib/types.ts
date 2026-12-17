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
  /** Limits the provider itself reported. Never estimated by PRIVIA. */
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
    id: 'ollama';
    label: string;
    location: 'local';
    provider: string;
    model: string;
    ollama_url: string;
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
    embeddings: { model: string; dimensions: number; local: boolean };
  };
  speech: { stt: IntegrationInfo; tts: IntegrationInfo };
  integrations: IntegrationInfo[];
  privacy: {
    cloud_processing_enabled: boolean;
    memory_enabled: boolean;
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

export interface MemoryRecord {
  id: string;
  kind: string;
  content: string;
  tags: string[];
  provenance: string;
  created_at: string;
  updated_at: string;
  use_count: number;
  pinned: boolean;
  score: number | null;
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

export interface CalendarEvent {
  id: string;
  title: string;
  start: string;
  end: string;
  timezone: string;
  all_day: boolean;
  location: string | null;
  description: string | null;
  participants: string[];
  calendar: string;
  cancelled: boolean;
}

export interface EmailDraft {
  id: string;
  to: { address: string; name: string | null }[];
  cc: { address: string; name: string | null }[];
  subject: string;
  body: string;
  status: 'draft' | 'sent' | 'failed';
  created_at: string;
  updated_at: string;
  sent_at: string | null;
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
  current_embedding_model: string;
  stt_available: boolean;
  tts_available: boolean;
  telemetry_enabled: boolean;
  memory_enabled: boolean;
  data_leaving_device: boolean;
  allowed_directories: string[];
  terminal_roots: string[];
  integrations: IntegrationInfo[];
  grants: { scope: string; state: string; resources: string[]; granted: boolean }[];
  recent_activity: AuditEvent[];
  database_path: string;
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

export interface ModelsResponse {
  local_provider: 'ollama' | 'heuristic';
  ollama_url: string;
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

// --- Notebook -------------------------------------------------------------------

export interface Notebook {
  id: string;
  title: string;
  description: string;
  created_at: string;
  updated_at: string;
  source_count: number;
}

export interface NotebookSource {
  id: string;
  notebook_id: string;
  kind: 'file' | 'url' | 'text' | 'path';
  title: string;
  origin: string;
  media_type: string;
  characters: number;
  pages: number | null;
  chunk_count: number;
  sha256: string;
  injection_score: number;
  injection_flags: string[];
  created_at: string;
}

export interface NotebookPassage {
  id: string;
  source_id: string;
  ordinal: number;
  text: string;
  heading: string;
  page: number | null;
}

/** Built by PRIVIA from a stored passage, never from model text. */
export interface Citation {
  label: string;
  source_id: string;
  source_title: string;
  chunk_id: string;
  page: number | null;
  heading: string;
  excerpt: string;
}

export interface NotebookMessage {
  id: string;
  notebook_id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: Citation[];
  grounded: boolean;
  processing_location: string;
  model_used: string | null;
  created_at: string;
}

export interface NotebookDocument {
  id: string;
  notebook_id: string;
  kind: string;
  title: string;
  content: string;
  citations: Citation[];
  source_ids: string[];
  processing_location: string;
  model_used: string | null;
  created_at: string;
}

export interface DocumentType {
  kind: string;
  title: string;
  works_offline: boolean;
  min_sources: number;
}

export interface NotebookDetail {
  notebook: Notebook;
  sources: NotebookSource[];
  messages: NotebookMessage[];
  documents: NotebookDocument[];
}

export type NotebookStreamEvent =
  | { type: 'status'; phase: string; message: string }
  | { type: 'token'; text: string }
  | { type: 'done'; message: NotebookMessage; dropped_citations: number }
  | { type: 'error'; code: string; message: string };

// -- Voice agent -------------------------------------------------------------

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
