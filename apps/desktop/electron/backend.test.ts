import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { backendBinary } from './backend';

const made: string[] = [];
afterEach(() => {
  for (const dir of made.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe('backendBinary', () => {
  it('finds the backend inside its own folder, where its libraries load in place', () => {
    expect(backendBinary('/Neo.app/Contents/Resources', true, '/src', 'darwin')).toBe(
      join('/Neo.app/Contents/Resources', 'backend', 'privia-backend', 'privia-backend'),
    );
    expect(backendBinary('C:/Neo/resources', true, '/src', 'win32')).toBe(
      join('C:/Neo/resources', 'backend', 'privia-backend', 'privia-backend.exe'),
    );
  });

  it('still runs a one-file build from an older checkout in development', () => {
    const root = mkdtempSync(join(tmpdir(), 'neo-backend-'));
    made.push(root);
    expect(backendBinary('/unused', false, root, 'darwin')).toBe(
      join(root, 'resources', 'backend', 'privia-backend', 'privia-backend'),
    );
    mkdirSync(join(root, 'resources', 'backend'), { recursive: true });
    writeFileSync(join(root, 'resources', 'backend', 'privia-backend'), '');
    expect(backendBinary('/unused', false, root, 'darwin')).toBe(
      join(root, 'resources', 'backend', 'privia-backend'),
    );
  });
});
