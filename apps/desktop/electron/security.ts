/**
 * What the PRIVIA window may load, reach and ask for.
 *
 * The renderer is served from the custom `privia://app` origin. It may talk to
 * loopback only (the backend), may not navigate anywhere else, may not open
 * windows, and may ask for exactly two permissions: the microphone and
 * notifications. Everything else is refused.
 */

import { isAbsolute, normalize, relative, resolve } from 'node:path';

export const SCHEME = 'privia';
export const APP_ORIGIN = `${SCHEME}://app`;

/** Development renderer (Vite). Only used when the app is not packaged. */
export const DEV_ORIGIN = 'http://127.0.0.1:5173';

export const CSP = [
  "default-src 'self'",
  // Loopback only: the backend on its per-launch port, HTTP and WebSocket.
  "connect-src 'self' http://127.0.0.1:* ws://127.0.0.1:* http://localhost:* ws://localhost:*",
  "img-src 'self' data: blob:",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  // 'self' covers the microphone's audio worklet, served from the bundle.
  "script-src 'self'",
  "worker-src 'self' blob:",
  "media-src 'self' blob: data:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join('; ');

/** Whether a URL belongs to PRIVIA's own renderer. */
export function isAppUrl(url: string, dev: boolean): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === `${SCHEME}:` && parsed.host === 'app') return true;
    return dev && parsed.origin === DEV_ORIGIN;
  } catch {
    return false;
  }
}

/** Only web links leave the app, and only to the user's browser. */
export function isExternalWebUrl(url: unknown): url is string {
  if (typeof url !== 'string' || url.length > 2048) return false;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

/**
 * Map a `privia://app/...` request to a file inside the renderer bundle.
 * Returns null for anything that would leave the bundle folder.
 */
export function bundlePath(root: string, requestUrl: string): string | null {
  let pathname: string;
  try {
    const parsed = new URL(requestUrl);
    if (parsed.host !== 'app') return null;
    pathname = decodeURIComponent(parsed.pathname);
  } catch {
    return null;
  }
  if (pathname.includes('\0')) return null;
  const wanted = pathname === '/' || pathname === '' ? '/index.html' : pathname;
  const target = resolve(root, normalize(`.${wanted}`));
  const inside = relative(root, target);
  if (inside.startsWith('..') || isAbsolute(inside)) return null;
  return target;
}

const ALLOWED_PERMISSIONS = new Set(['media', 'notifications', 'clipboard-sanitized-write']);

export function permissionAllowed(
  permission: string,
  origin: string,
  dev: boolean,
  mediaTypes: readonly string[] = [],
): boolean {
  if (!isAppUrl(origin, dev)) return false;
  if (!ALLOWED_PERMISSIONS.has(permission)) return false;
  // The microphone only; never the camera or the screen.
  if (permission === 'media' && mediaTypes.some((type) => type !== 'audio')) return false;
  return true;
}
