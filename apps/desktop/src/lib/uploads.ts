/** Giving Neo files, and reading the attachment line of a sent message. */

import { api } from './api';
import { pushToast } from './store';
import type { UploadedFile } from './types';

/** Give Neo files: the shared upload call used here and in the ask bar. */
export async function giveToNeo(files: File[]): Promise<UploadedFile[]> {
  if (!files.length) return [];
  try {
    const { uploads } = await api.addUploads(files);
    pushToast({
      kind: 'success',
      title:
        uploads.length === 1 ? `Gave Neo ${uploads[0]!.name}` : `Gave Neo ${uploads.length} files`,
      detail: 'Neo keeps its own copy. Your original is not changed.',
    });
    return uploads;
  } catch (caught) {
    pushToast({
      kind: 'error',
      title: 'Neo could not take that file',
      detail: (caught as Error).message,
    });
    return [];
  }
}

const ATTACHED = /\n\nAttached file: (.+)$/;

/** Split "…\n\nAttached file: <path>" off a sent message. */
export function splitAttachment(content: string): { text: string; path: string | null } {
  const match = ATTACHED.exec(content);
  return match
    ? { text: content.slice(0, match.index), path: match[1]!.trim() }
    : { text: content, path: null };
}
