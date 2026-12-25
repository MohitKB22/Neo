// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { join } from 'node:path';
import { bundlePath, isAppUrl, isExternalWebUrl, permissionAllowed } from './security';
import { sanitise, validShortcut, DEFAULT_SETTINGS } from './settings';

const ROOT = join('/', 'opt', 'privia', 'dist');

describe('the renderer bundle', () => {
  it('serves files inside the bundle only', () => {
    expect(bundlePath(ROOT, 'privia://app/')).toBe(join(ROOT, 'index.html'));
    expect(bundlePath(ROOT, 'privia://app/assets/index.js')).toBe(join(ROOT, 'assets', 'index.js'));
    // The URL parser folds dot segments, so these stay inside the bundle.
    expect(bundlePath(ROOT, 'privia://app/../../etc/passwd')).toBe(join(ROOT, 'etc', 'passwd'));
    expect(bundlePath(ROOT, 'privia://app/%2e%2e/%2e%2e/etc/passwd')).toBe(
      join(ROOT, 'etc', 'passwd'),
    );
    // Encoded slashes survive parsing and would escape: refused.
    expect(bundlePath(ROOT, 'privia://app/..%2f..%2fetc%2fpasswd')).toBeNull();
    expect(bundlePath(ROOT, 'privia://app/..%5c..%5cwindows')).toBeNull();
    expect(bundlePath(ROOT, 'privia://app/a%00b')).toBeNull();
    expect(bundlePath(ROOT, 'privia://other/index.html')).toBeNull();
  });

  it('knows its own origin and nothing else', () => {
    expect(isAppUrl('privia://app/index.html', false)).toBe(true);
    expect(isAppUrl('http://127.0.0.1:5173/', false)).toBe(false);
    expect(isAppUrl('http://127.0.0.1:5173/', true)).toBe(true);
    expect(isAppUrl('https://evil.example/', true)).toBe(false);
    expect(isAppUrl('file:///etc/passwd', true)).toBe(false);
  });

  it('opens only web links in the browser', () => {
    expect(isExternalWebUrl('https://example.com/a')).toBe(true);
    expect(isExternalWebUrl('file:///Applications/Calculator.app')).toBe(false);
    expect(isExternalWebUrl('javascript:alert(1)')).toBe(false);
    expect(isExternalWebUrl(42)).toBe(false);
  });

  it('grants the microphone and notifications, never the camera or the screen', () => {
    const app = 'privia://app/index.html';
    expect(permissionAllowed('media', app, false, ['audio'])).toBe(true);
    expect(permissionAllowed('media', app, false, ['audio', 'video'])).toBe(false);
    expect(permissionAllowed('notifications', app, false)).toBe(true);
    expect(permissionAllowed('geolocation', app, false)).toBe(false);
    expect(permissionAllowed('display-capture', app, false)).toBe(false);
    expect(permissionAllowed('media', 'https://evil.example/', false, ['audio'])).toBe(false);
  });
});

describe('shell settings', () => {
  it('accepts a shortcut with a modifier and one key', () => {
    expect(validShortcut('CommandOrControl+Shift+Space')).toBe(true);
    expect(validShortcut('Alt+P')).toBe(true);
    expect(validShortcut('Space')).toBe(false);
    expect(validShortcut('Shift+Shift+P')).toBe(false);
    expect(validShortcut('Ctrl+Hyper+P')).toBe(false);
  });

  it('keeps only well-formed fields', () => {
    expect(sanitise({ shortcut: 'rm -rf', keepRunning: 'yes', startHidden: true })).toEqual({
      ...DEFAULT_SETTINGS,
      startHidden: true,
    });
    expect(sanitise(null)).toEqual(DEFAULT_SETTINGS);
  });

  it('does not open at login unless asked', () => {
    expect(DEFAULT_SETTINGS.openAtLogin).toBe(false);
    expect(sanitise({ openAtLogin: 'yes' }).openAtLogin).toBe(false);
    expect(sanitise({ openAtLogin: true }).openAtLogin).toBe(true);
  });
});
