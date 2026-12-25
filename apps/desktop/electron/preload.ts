/**
 * The only bridge between Neo's window and the operating system.
 *
 * The renderer runs sandboxed with context isolation and no Node.js. It gets
 * this small, fixed API and nothing else: no filesystem, no shell, no
 * arbitrary IPC. The main process checks every call again (see main.ts).
 */

import { contextBridge, ipcRenderer, type IpcRendererEvent } from 'electron';

type Listener<T> = (payload: T) => void;

function subscribe<T>(channel: string) {
  return (listener: Listener<T>): (() => void) => {
    const handler = (_event: IpcRendererEvent, payload: T) => listener(payload);
    ipcRenderer.on(channel, handler);
    return () => {
      ipcRenderer.removeListener(channel, handler);
    };
  };
}

contextBridge.exposeInMainWorld('privia', {
  platform: process.platform,
  appInfo: () => ipcRenderer.invoke('privia:app-info'),
  backendStatus: () => ipcRenderer.invoke('privia:backend-status'),
  restartBackend: () => ipcRenderer.invoke('privia:backend-restart'),
  pickFolder: () => ipcRenderer.invoke('privia:pick-folder'),
  pickDatabaseFile: () => ipcRenderer.invoke('privia:pick-database-file'),
  openExternal: (url: string) => ipcRenderer.invoke('privia:open-external', url),
  windowAction: (action: string) => ipcRenderer.invoke('privia:window', action),
  getShellSettings: () => ipcRenderer.invoke('privia:shell-settings:get'),
  setShellSettings: (patch: Record<string, unknown>) =>
    ipcRenderer.invoke('privia:shell-settings:set', patch),
  onTalk: subscribe<void>('privia:talk'),
  onMute: subscribe<void>('privia:mute'),
  onNavigate: subscribe<string>('privia:navigate'),
});
