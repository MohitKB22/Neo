/**
 * Where the backend is, and how to prove we are Neo's own client.
 *
 * In the desktop app the Electron shell starts the backend on a free loopback
 * port with a per-launch token, and hands both over through the preload bridge
 * (`window.privia`). In a browser during development, requests go to the Vite
 * dev server, which proxies `/api` and `/health` to `make dev-api`.
 *
 * Nothing here is baked in at build time, so one build works on every machine.
 */

export interface Connection {
  base: string;
  token: string;
  desktop: boolean;
  managedBackend: boolean;
  version: string;
  platform: string;
}

export type BackendProcessState =
  | { state: 'running' }
  | { state: 'external' }
  | { state: 'exited'; code: number | null }
  | { state: 'failed'; message: string };

export interface BackendProcessStatus {
  state: BackendProcessState;
  log_tail: string[];
}

interface AppInfo {
  version: string;
  api_base: string;
  token: string;
  platform: string;
  managed_backend: boolean;
}

export interface ShellSettings {
  startHidden: boolean;
  keepRunning: boolean;
  shortcut: string;
  openAtLogin: boolean;
}

export type WindowAction = 'hide' | 'minimize';

/** What the Electron preload script exposes. Nothing else reaches the OS. */
export interface PriviaBridge {
  platform: string;
  appInfo(): Promise<AppInfo>;
  backendStatus(): Promise<BackendProcessStatus>;
  restartBackend(): Promise<void>;
  pickFolder(): Promise<string | null>;
  pickDatabaseFile?(): Promise<string | null>;
  openExternal(url: string): Promise<void>;
  windowAction(action: WindowAction): Promise<void>;
  getShellSettings(): Promise<ShellSettings>;
  setShellSettings(patch: Partial<ShellSettings>): Promise<ShellSettings>;
  onTalk(listener: () => void): () => void;
  onMute(listener: () => void): () => void;
  onNavigate(listener: (screen: string) => void): () => void;
}

declare global {
  interface Window {
    privia?: PriviaBridge;
  }
}

export function bridge(): PriviaBridge | null {
  return typeof window !== 'undefined' && window.privia ? window.privia : null;
}

export function isDesktop(): boolean {
  return bridge() !== null;
}

let pending: Promise<Connection> | null = null;

/** Resolve once and reuse. Every API call awaits this. */
export function getConnection(): Promise<Connection> {
  if (!pending) {
    pending = (async () => {
      const desktop = bridge();
      if (desktop) {
        const info = await desktop.appInfo();
        return {
          base: info.api_base.replace(/\/$/, ''),
          token: info.token,
          desktop: true,
          managedBackend: info.managed_backend,
          version: info.version,
          platform: info.platform,
        };
      }
      return {
        base: (import.meta.env.VITE_PRIVIA_API ?? '').replace(/\/$/, ''),
        token: import.meta.env.VITE_PRIVIA_TOKEN ?? '',
        desktop: false,
        managedBackend: false,
        version: '',
        platform: 'browser',
      };
    })();
    pending.catch(() => {
      pending = null;
    });
  }
  return pending;
}

/** Test hook: forget the cached connection. */
export function resetConnection() {
  pending = null;
}

export async function backendProcessStatus(): Promise<BackendProcessStatus | null> {
  return bridge()?.backendStatus() ?? null;
}

export async function restartBackend(): Promise<void> {
  await bridge()?.restartBackend();
}

/** Native folder picker. Returns null in a browser or when cancelled. */
export async function pickFolder(): Promise<string | null> {
  return bridge()?.pickFolder() ?? null;
}

/** Native picker for a SQLite file. Returns null in a browser or when cancelled. */
export async function pickDatabaseFile(): Promise<string | null> {
  return bridge()?.pickDatabaseFile?.() ?? null;
}

/** Open an http(s) link in the user's browser, never inside the app window. */
export async function openExternal(url: string): Promise<void> {
  if (!/^https?:\/\//i.test(url)) return;
  const desktop = bridge();
  if (desktop) {
    await desktop.openExternal(url);
  } else {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

/** The operating system, as the shell reports it ('darwin', 'win32', 'linux'). */
export function shellPlatform(): string | null {
  return bridge()?.platform ?? null;
}

/** Shell preferences (shortcut, background behaviour). Null in a browser. */
export async function shellSettings(): Promise<ShellSettings | null> {
  return bridge()?.getShellSettings() ?? null;
}

export async function updateShellSettings(patch: Partial<ShellSettings>): Promise<ShellSettings> {
  const desktop = bridge();
  if (!desktop) throw new Error('Only the desktop app has these settings.');
  return desktop.setShellSettings(patch);
}

/**
 * Open the voice agent's WebSocket.
 *
 * A WebSocket cannot carry an Authorization header, so the per-launch token is
 * offered as a second subprotocol. The backend only ever selects `privia.v1`,
 * so the token is not echoed back.
 */
export async function openVoiceSocket(): Promise<WebSocket> {
  const connection = await getConnection();
  const base = connection.base || window.location.origin;
  const url = `${base.replace(/^http/, 'ws')}/api/v1/voice/live`;
  const protocols = ['privia.v1'];
  if (connection.token) protocols.push(`privia-token.${connection.token}`);
  const socket = new WebSocket(url, protocols);
  socket.binaryType = 'arraybuffer';
  return socket;
}
