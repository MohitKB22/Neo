/** Small, dependency-free formatting helpers. */

export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const value = bytes / 1024 ** index;
  return `${value >= 10 || index === 0 ? Math.round(value) : value.toFixed(1)} ${units[index]}`;
}

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;
}

export function formatRelative(iso: string | number | null | undefined): string {
  if (!iso) return '';
  const then = typeof iso === 'number' ? iso : Date.parse(iso);
  if (Number.isNaN(then)) return '';
  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 5) return 'just now';
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  if (seconds < 604_800) return `${Math.floor(seconds / 86_400)}d ago`;
  return new Date(then).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

/** Shorten a long path so both ends stay readable. */
export function shortenPath(path: string, max = 52): string {
  if (path.length <= max) return path;
  const separator = path.includes('\\') && !path.includes('/') ? '\\' : '/';
  const parts = path.split(/[\\/]/);
  const file = parts.pop() ?? '';
  const head = parts.slice(0, 2).join(separator);
  return `${head}${separator}…${separator}${file}`.slice(0, max + 8);
}

/** The last path component, for POSIX and Windows paths alike. */
export function basename(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

/** "Good morning" style greeting for the local time of day. */
export function greeting(date = new Date()): string {
  const hour = date.getHours();
  if (hour < 5) return 'Good evening';
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

export function titleCase(value: string): string {
  return value.replace(/[._-]/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export const RISK_STYLES: Record<string, string> = {
  none: 'border-graphite-700 text-graphite-400',
  low: 'border-graphite-700 text-graphite-300',
  medium: 'border-caution/40 text-caution bg-caution-soft',
  high: 'border-caution/50 text-caution bg-caution-soft',
  critical: 'border-danger/50 text-danger bg-danger-soft',
};

export const OUTCOME_STYLES: Record<string, string> = {
  success: 'text-ok',
  failure: 'text-danger',
  denied: 'text-caution',
  pending: 'text-graphite-400',
};

/**
 * A reply as it reads in a caption or aloud: no source list, links, citation
 * numbers or Markdown. The full reply, sources included, stays in the
 * conversation.
 */
export function spokenText(text: string): string {
  let out = text;
  const sources = out.indexOf('Sources:');
  if (sources !== -1) out = out.slice(0, sources);
  return out
    .replace(/\[([^\]]+)\]\(https?:\/\/[^)]+\)/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\s?\[\d{1,2}\]/g, '')
    .replace(/[*_`#>]+/g, '')
    .replace(/^\s*\d+\.\s+/gm, '')
    .replace(/[ \t]+/g, ' ')
    .trim();
}
