/**
 * The bundled backend's lifecycle.
 *
 * The shell starts the backend on a free loopback port with a fresh 256-bit
 * token, keeps the last lines of its output for the troubleshooting screen,
 * and stops it on quit. The backend also exits by itself if this process dies:
 * it watches its stdin (PRIVIA_EXIT_ON_STDIN_EOF).
 */

import { spawn, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, statSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';

export type BackendState =
  | { state: 'running' }
  | { state: 'exited'; code: number | null }
  | { state: 'failed'; message: string }
  | { state: 'external' };

export interface BackendOptions {
  /** The backend executable, or null when a developer runs it separately. */
  binary: string | null;
  /** A backend a developer started themselves (`make dev-api`). */
  externalUrl?: string;
  externalToken?: string;
}

const LOG_LINES = 80;

export function newToken(): string {
  return randomBytes(32).toString('hex');
}

export function freePort(): Promise<number> {
  return new Promise((resolve) => {
    const server = createServer();
    server.unref();
    server.on('error', () => resolve(8756));
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : 8756;
      server.close(() => resolve(port));
    });
  });
}

/**
 * The backend executable. It sits in its own folder (a PyInstaller --onedir
 * build) next to the libraries it loads in place, which is what makes start-up
 * quick. A one-file build from an older checkout still works in development.
 */
export function backendBinary(
  resourcesPath: string,
  packaged: boolean,
  appRoot: string,
  platform: string = process.platform,
): string {
  const name = platform === 'win32' ? 'privia-backend.exe' : 'privia-backend';
  const base = packaged ? join(resourcesPath, 'backend') : join(appRoot, 'resources', 'backend');
  const single = join(base, name);
  if (!packaged && isFile(single)) return single;
  return join(base, 'privia-backend', name);
}

function isFile(path: string): boolean {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

export class Backend {
  readonly apiBase: string;
  readonly token: string;
  readonly managed: boolean;
  private readonly port: number;
  private child: ChildProcess | null = null;
  private current: BackendState;
  private readonly lines: string[] = [];
  private stopping = false;

  private constructor(
    private readonly options: BackendOptions,
    port: number,
  ) {
    if (options.externalUrl) {
      this.apiBase = options.externalUrl.replace(/\/$/, '');
      this.token = options.externalToken ?? '';
      this.managed = false;
      this.port = 0;
      this.current = { state: 'external' };
    } else {
      this.port = port;
      this.apiBase = `http://127.0.0.1:${port}`;
      this.token = newToken();
      this.managed = true;
      this.current = { state: 'running' };
    }
  }

  static async create(options: BackendOptions): Promise<Backend> {
    return new Backend(options, options.externalUrl ? 0 : await freePort());
  }

  status(): { state: BackendState; log_tail: string[] } {
    return { state: this.current, log_tail: [...this.lines] };
  }

  private remember(text: string) {
    for (const line of text.split(/\r?\n/)) {
      if (!line.trim()) continue;
      if (this.lines.length >= LOG_LINES) this.lines.shift();
      this.lines.push(line);
    }
  }

  start(): void {
    if (!this.managed) return;
    const binary = this.options.binary;
    if (!binary || !existsSync(binary)) {
      this.current = {
        state: 'failed',
        message: `The bundled backend is missing${binary ? ` (${binary})` : ''}.`,
      };
      return;
    }
    this.stopping = false;
    let child: ChildProcess;
    try {
      child = spawn(binary, ['--host', '127.0.0.1', '--port', String(this.port)], {
        env: {
          ...process.env,
          PRIVIA_API_TOKEN: this.token,
          PRIVIA_EXIT_ON_STDIN_EOF: '1',
          APP_ENV: 'production',
        },
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
      });
    } catch (error) {
      this.current = {
        state: 'failed',
        message: `The backend could not be started: ${String(error)}`,
      };
      return;
    }
    this.child = child;
    this.current = { state: 'running' };
    child.stdout?.on('data', (chunk: Buffer) => this.remember(chunk.toString('utf8')));
    child.stderr?.on('data', (chunk: Buffer) => this.remember(chunk.toString('utf8')));
    child.on('error', (error) => {
      this.remember(String(error));
      this.current = {
        state: 'failed',
        message: `The backend could not be started: ${error.message}`,
      };
    });
    child.on('exit', (code) => {
      if (this.child === child) this.child = null;
      if (!this.stopping) this.current = { state: 'exited', code };
    });
  }

  stop(): void {
    this.stopping = true;
    const child = this.child;
    this.child = null;
    if (!child) return;
    try {
      child.stdin?.end();
    } catch {
      // already gone
    }
    if (!child.killed) child.kill();
  }

  restart(): void {
    this.stop();
    this.start();
  }
}
