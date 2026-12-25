/**
 * The shell's own preferences: window behaviour and the global shortcut.
 *
 * Kept in a small JSON file in the app's data folder, apart from Neo's
 * database, because the shell needs them before the backend is running.
 */

import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname } from 'node:path';

export interface ShellSettings {
  /** Start with only the menu-bar icon; the window appears on the shortcut. */
  startHidden: boolean;
  /** Closing the window keeps Neo in the menu bar, ready for the shortcut. */
  keepRunning: boolean;
  /** Electron accelerator for "show Neo and talk". */
  shortcut: string;
  /** Start Neo when you log in to the computer. */
  openAtLogin: boolean;
}

export const DEFAULT_SETTINGS: ShellSettings = {
  startHidden: false,
  keepRunning: true,
  shortcut: 'CommandOrControl+Shift+Space',
  openAtLogin: false,
};

const MODIFIERS = new Set([
  'Command',
  'Cmd',
  'Control',
  'Ctrl',
  'CommandOrControl',
  'CmdOrCtrl',
  'Alt',
  'Option',
  'AltGr',
  'Shift',
  'Super',
  'Meta',
]);
const KEY =
  /^(?:[A-Z0-9]|F(?:[1-9]|1[0-9]|2[0-4])|Space|Tab|Enter|Return|Backspace|Delete|Insert|Home|End|PageUp|PageDown|Up|Down|Left|Right|Esc|Escape|Plus|[`\-=[\];',./])$/;

/** A shortcut needs at least one modifier and exactly one known key. */
export function validShortcut(value: unknown): value is string {
  if (typeof value !== 'string' || value.length > 64) return false;
  const parts = value.split('+');
  const key = parts.pop();
  if (!key || !KEY.test(key) || parts.length === 0) return false;
  return parts.every((part) => MODIFIERS.has(part)) && new Set(parts).size === parts.length;
}

/** Keep only well-formed fields; anything else falls back to the default. */
export function sanitise(input: unknown, base: ShellSettings = DEFAULT_SETTINGS): ShellSettings {
  const raw = (input && typeof input === 'object' ? input : {}) as Record<string, unknown>;
  return {
    startHidden: typeof raw.startHidden === 'boolean' ? raw.startHidden : base.startHidden,
    keepRunning: typeof raw.keepRunning === 'boolean' ? raw.keepRunning : base.keepRunning,
    shortcut: validShortcut(raw.shortcut) ? raw.shortcut : base.shortcut,
    openAtLogin: typeof raw.openAtLogin === 'boolean' ? raw.openAtLogin : base.openAtLogin,
  };
}

export function loadSettings(file: string): ShellSettings {
  try {
    return sanitise(JSON.parse(readFileSync(file, 'utf8')));
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveSettings(file: string, settings: ShellSettings): void {
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, JSON.stringify(settings, null, 2), 'utf8');
}
