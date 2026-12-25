/** Helpers for Settings › Databases: the form, URL parsing and name suggestions. */

import type { DatabaseKind } from './types';

export const DEFAULT_PORTS: Record<DatabaseKind, number | null> = {
  postgres: 5432,
  mysql: 3306,
  sqlite: null,
};

/** The form's state: strings, so half-typed values are allowed. */
export interface DatabaseForm {
  name: string;
  kind: DatabaseKind;
  host: string;
  port: string;
  database_name: string;
  username: string;
  password: string;
  path: string;
  ssl_mode: string;
  allow_writes: boolean;
}

/** A name Neo accepts, suggested from the database or file name. */
export function suggestName(text: string): string {
  const base = (text.split(/[\\/]/).pop() ?? '').replace(/\.(sqlite3?|db3?|s3db)$/i, '');
  const cleaned = base
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '');
  return (/^[a-z]/.test(cleaned) ? cleaned : cleaned ? `db_${cleaned}` : '').slice(0, 40);
}

const SSL_FROM_URL: Record<string, string> = {
  disable: 'off',
  allow: 'auto',
  prefer: 'auto',
  require: 'require',
  'verify-ca': 'verify',
  'verify-full': 'verify',
  true: 'require',
  false: 'off',
};

/**
 * Read a connection URL into the form: postgres://user:pass@host:5432/db,
 * mysql://user@host/db or sqlite:///path/to/file.db. Returns null if it is not one.
 */
export function parseConnectionUrl(raw: string): Partial<DatabaseForm> | null {
  const text = raw.trim();
  const sqlite = /^sqlite:\/\/\/?(.+)$/i.exec(text);
  if (sqlite) {
    const path = decodeURIComponent(sqlite[1]!);
    return {
      kind: 'sqlite',
      path: path.startsWith('/') || /^[a-z]:/i.test(path) ? path : `/${path}`,
    };
  }
  const match = /^(postgres(?:ql)?|mysql|mariadb)(?:\+\w+)?:\/\/(.+)$/i.exec(text);
  if (!match) return null;
  const kind: DatabaseKind = match[1]!.toLowerCase().startsWith('postgres') ? 'postgres' : 'mysql';
  let url: URL;
  try {
    url = new URL(`http://${match[2]}`);
  } catch {
    return null;
  }
  const sslParam =
    url.searchParams.get('sslmode') ??
    url.searchParams.get('ssl-mode') ??
    url.searchParams.get('ssl');
  const result: Partial<DatabaseForm> = {
    kind,
    host: url.hostname.replace(/^\[|\]$/g, ''),
    port: url.port || String(DEFAULT_PORTS[kind]),
    database_name: decodeURIComponent(url.pathname.replace(/^\//, '')),
    username: decodeURIComponent(url.username),
  };
  if (url.password) result.password = decodeURIComponent(url.password);
  if (sslParam) result.ssl_mode = SSL_FROM_URL[sslParam.toLowerCase()] ?? 'auto';
  return result;
}

export function cell(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** One CSV field, quoted when it needs to be. Leading = + - @ are neutralised for spreadsheets. */
function csvField(value: unknown): string {
  let text = cell(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function toCsv(columns: string[], rows: unknown[][]): string {
  return [columns, ...rows].map((row) => row.map(csvField).join(',')).join('\r\n');
}

export function toTsv(columns: string[], rows: unknown[][]): string {
  return [columns, ...rows]
    .map((row) => row.map((value) => cell(value).replace(/[\t\n\r]+/g, ' ')).join('\t'))
    .join('\n');
}
