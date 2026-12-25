/**
 * Neo desktop shell (Electron).
 *
 * One window: Home is the agent (the orb, news, activity and system status)
 * and every other section (Workspace, Files, Notes, Settings...) is a
 * click away in the sidebar. A menu-bar icon and a global shortcut
 * (Cmd/Ctrl+Shift+Space) bring Neo forward and start listening from any app.
 *
 * The shell owns what a web page cannot do safely: the backend's lifecycle,
 * the menu-bar icon, the global shortcut, a native folder picker, and opening
 * web links in the user's browser. The renderer is sandboxed (context
 * isolation, no Node.js) and reaches the shell only through preload.ts.
 */

import {
  BrowserWindow,
  Menu,
  Tray,
  app,
  dialog,
  globalShortcut,
  ipcMain,
  nativeImage,
  net,
  protocol,
  session,
  shell,
  systemPreferences,
  type IpcMainInvokeEvent,
  type MenuItemConstructorOptions,
} from 'electron';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

import { Backend, backendBinary } from './backend';
import {
  APP_ORIGIN,
  CSP,
  DEV_ORIGIN,
  SCHEME,
  bundlePath,
  isAppUrl,
  isExternalWebUrl,
  permissionAllowed,
} from './security';
import {
  DEFAULT_SETTINGS,
  loadSettings,
  sanitise,
  saveSettings,
  validShortcut,
  type ShellSettings,
} from './settings';

// The app is called Neo now (it was PRIVIA). Electron names its own storage
// folder after the product; keep the old folder so settings such as the global
// shortcut and start-at-login carry over. Must run before the app is ready.
app.setPath('userData', join(app.getPath('appData'), 'PRIVIA'));

const DEV = !app.isPackaged && process.env.PRIVIA_RENDERER !== 'dist';
const APP_ROOT = join(__dirname, '..');
const RENDERER_DIR = join(APP_ROOT, 'dist');
const SCREENS = new Set(['home', 'privacy', 'voice', 'models', 'settings', 'activity']);

protocol.registerSchemesAsPrivileged([
  {
    scheme: SCHEME,
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);

let backend: Backend;
let settings: ShellSettings = { ...DEFAULT_SETTINGS };
let main: BrowserWindow | null = null;
let tray: Tray | null = null;
let quitting = false;

const settingsFile = () => join(app.getPath('userData'), 'shell-settings.json');

function rendererUrl(query: Record<string, string> = {}): string {
  const search = new URLSearchParams(query).toString();
  const base = DEV ? `${DEV_ORIGIN}/` : `${APP_ORIGIN}/index.html`;
  return search ? `${base}?${search}` : base;
}

function iconPath(name: string): string {
  return app.isPackaged
    ? join(process.resourcesPath, 'icons', name)
    : join(APP_ROOT, 'assets', name);
}

// -- windows -----------------------------------------------------------------

const webPreferences = {
  preload: join(__dirname, 'preload.js'),
  contextIsolation: true,
  sandbox: true,
  nodeIntegration: false,
  webSecurity: true,
  spellcheck: false,
  backgroundThrottling: true,
};

function createWindow(show: boolean): BrowserWindow {
  const window = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 1024,
    minHeight: 680,
    show: false,
    title: 'Neo',
    backgroundColor: '#06080C',
    icon: iconPath('icon.png'),
    autoHideMenuBar: true,
    ...(process.platform === 'darwin'
      ? { titleBarStyle: 'hiddenInset' as const, trafficLightPosition: { x: 18, y: 18 } }
      : {}),
    webPreferences,
  });
  window.loadURL(rendererUrl());
  window.once('ready-to-show', () => {
    if (show) window.show();
  });
  // Closing the window keeps Neo in the menu bar, ready for the shortcut.
  window.on('close', (event) => {
    if (!quitting && tray && settings.keepRunning) {
      event.preventDefault();
      window.hide();
    }
  });
  window.on('closed', () => {
    main = null;
  });
  return window;
}

function showWindow(screen?: string): BrowserWindow {
  if (!main || main.isDestroyed()) main = createWindow(true);
  else {
    if (main.isMinimized()) main.restore();
    main.show();
    main.focus();
  }
  const window = main;
  if (screen && SCREENS.has(screen))
    whenLoaded(window, () => window.webContents.send('privia:navigate', screen));
  return window;
}

function whenLoaded(window: BrowserWindow, run: () => void): void {
  if (window.webContents.isLoading()) window.webContents.once('did-finish-load', run);
  else run();
}

/** The shortcut and "Talk now": bring Neo forward on Home and start listening. */
function talk(): void {
  const window = showWindow();
  whenLoaded(window, () => window.webContents.send('privia:talk'));
}

// -- menu-bar icon and shortcut ------------------------------------------------

function trayMenu(): Menu {
  const accelerator = settings.shortcut;
  return Menu.buildFromTemplate([
    { label: 'Show Neo', click: () => showWindow() },
    { label: 'Talk now', accelerator, click: () => talk() },
    { label: 'Mute microphone', click: () => main?.webContents.send('privia:mute') },
    { type: 'separator' },
    { label: 'Privacy & permissions', click: () => showWindow('privacy') },
    { type: 'separator' },
    {
      label: 'Open Neo at login',
      type: 'checkbox',
      checked: settings.openAtLogin,
      click: (item) => {
        // Starting at login means waiting in the menu bar, not opening a window.
        changeSettings(
          item.checked ? { openAtLogin: true, startHidden: true } : { openAtLogin: false },
        );
      },
    },
    { type: 'separator' },
    { label: 'Quit Neo', role: 'quit' },
  ]);
}

function createTray(): void {
  const file = process.platform === 'darwin' ? iconPath('trayTemplate.png') : iconPath('tray.png');
  const image = nativeImage.createFromPath(file);
  if (process.platform === 'darwin') image.setTemplateImage(true);
  try {
    tray = new Tray(image);
  } catch {
    tray = null; // some Linux desktops have no tray; the windows still work
    return;
  }
  tray.setToolTip('Neo');
  tray.setContextMenu(trayMenu());
  tray.on('click', () => (main?.isVisible() && main.isFocused() ? main.hide() : showWindow()));
}

function registerShortcut(accelerator: string): boolean {
  globalShortcut.unregisterAll();
  try {
    return globalShortcut.register(accelerator, talk);
  } catch {
    return false;
  }
}

function applicationMenu(): void {
  const template: MenuItemConstructorOptions[] = [
    ...(process.platform === 'darwin'
      ? [
          {
            label: 'Neo',
            submenu: [
              { role: 'about' as const },
              { type: 'separator' as const },
              { role: 'hide' as const },
              { role: 'hideOthers' as const },
              { role: 'unhide' as const },
              { type: 'separator' as const },
              { role: 'quit' as const },
            ],
          },
        ]
      : []),
    { role: 'editMenu' },
    {
      label: 'View',
      submenu: DEV
        ? [{ role: 'reload' }, { role: 'toggleDevTools' }]
        : [{ role: 'togglefullscreen' }],
    },
    { role: 'windowMenu' },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// -- security ------------------------------------------------------------------

function lockDown(): void {
  const ses = session.defaultSession;

  ses.webRequest.onHeadersReceived((details, callback) => {
    const headers = { ...details.responseHeaders };
    if (details.resourceType === 'mainFrame' && isAppUrl(details.url, DEV)) {
      headers['Content-Security-Policy'] = [CSP];
    }
    callback({ responseHeaders: headers });
  });

  ses.setPermissionRequestHandler((contents, permission, callback, details) => {
    const origin = details.requestingUrl || contents.getURL();
    const media = 'mediaTypes' in details ? (details.mediaTypes ?? []) : [];
    if (!permissionAllowed(permission, origin, DEV, media)) {
      callback(false);
      return;
    }
    if (permission === 'media' && process.platform === 'darwin') {
      // macOS asks the person once; after that the system remembers.
      systemPreferences
        .askForMediaAccess('microphone')
        .then(callback)
        .catch(() => callback(false));
      return;
    }
    callback(true);
  });
  ses.setPermissionCheckHandler((_contents, permission, origin, details) => {
    const media = details.mediaType ? [details.mediaType] : [];
    return permissionAllowed(permission, origin, DEV, media);
  });

  app.on('web-contents-created', (_event, contents) => {
    contents.on('will-navigate', (event, url) => {
      if (!isAppUrl(url, DEV)) {
        event.preventDefault();
        if (isExternalWebUrl(url)) void shell.openExternal(url);
      }
    });
    contents.on('will-redirect', (event, url) => {
      if (!isAppUrl(url, DEV)) event.preventDefault();
    });
    contents.setWindowOpenHandler(({ url }) => {
      if (isExternalWebUrl(url)) void shell.openExternal(url);
      return { action: 'deny' };
    });
    contents.on('will-attach-webview', (event) => event.preventDefault());
  });
}

function serveBundle(): void {
  protocol.handle(SCHEME, async (request) => {
    const file = bundlePath(RENDERER_DIR, request.url);
    if (!file) return new Response('Not found', { status: 404 });
    const response = await net.fetch(pathToFileURL(file).toString());
    if (!response.ok) return new Response('Not found', { status: 404 });
    const headers = new Headers(response.headers);
    if (file.endsWith('.html')) headers.set('Content-Security-Policy', CSP);
    headers.set('X-Content-Type-Options', 'nosniff');
    return new Response(response.body, { status: 200, headers });
  });
}

// -- IPC -----------------------------------------------------------------------

/** Every call must come from Neo's own page in one of its own windows. */
function trusted(event: IpcMainInvokeEvent): boolean {
  const frame = event.senderFrame;
  return Boolean(frame && frame.parent === null && isAppUrl(frame.url, DEV));
}

function handle(channel: string, fn: (event: IpcMainInvokeEvent, ...args: unknown[]) => unknown) {
  ipcMain.handle(channel, (event, ...args) => {
    if (!trusted(event)) throw new Error('Refused: not Neo’s own window.');
    return fn(event, ...args);
  });
}

function registerIpc(): void {
  handle('privia:app-info', () => ({
    version: app.getVersion(),
    api_base: backend.apiBase,
    token: backend.token,
    platform: process.platform,
    managed_backend: backend.managed,
  }));
  handle('privia:backend-status', () => backend.status());
  handle('privia:backend-restart', () => backend.restart());
  handle('privia:pick-folder', async (event) => {
    const owner = BrowserWindow.fromWebContents(event.sender) ?? undefined;
    const options = {
      title: 'Choose a folder Neo may read',
      properties: ['openDirectory' as const],
    };
    const result = owner
      ? await dialog.showOpenDialog(owner, options)
      : await dialog.showOpenDialog(options);
    return result.canceled ? null : (result.filePaths[0] ?? null);
  });
  handle('privia:pick-database-file', async (event) => {
    const owner = BrowserWindow.fromWebContents(event.sender) ?? undefined;
    const options = {
      title: 'Choose a SQLite database file',
      properties: ['openFile' as const],
      filters: [
        { name: 'SQLite databases', extensions: ['sqlite', 'sqlite3', 'db', 'db3', 's3db'] },
        { name: 'All files', extensions: ['*'] },
      ],
    };
    const result = owner
      ? await dialog.showOpenDialog(owner, options)
      : await dialog.showOpenDialog(options);
    return result.canceled ? null : (result.filePaths[0] ?? null);
  });
  handle('privia:open-external', async (_event, url) => {
    if (!isExternalWebUrl(url)) throw new Error('Only web links can be opened.');
    await shell.openExternal(url.trim());
  });
  handle('privia:window', (event, action) => {
    const own = BrowserWindow.fromWebContents(event.sender);
    switch (action) {
      case 'hide':
        own?.hide();
        return;
      case 'minimize':
        own?.minimize();
        return;
      default:
        throw new Error('Unknown window action.');
    }
  });
  handle('privia:shell-settings:get', () => ({ ...settings, openAtLogin: loginItemOn() }));
  handle('privia:shell-settings:set', (_event, patch) => {
    if (!patch || typeof patch !== 'object') throw new Error('Settings must be an object.');
    return changeSettings(patch as Record<string, unknown>);
  });
}

function changeSettings(raw: Record<string, unknown>): ShellSettings {
  if ('shortcut' in raw && !validShortcut(raw.shortcut)) {
    throw new Error('That shortcut is not valid. Use a modifier and one key.');
  }
  const next = sanitise({ ...settings, ...raw }, settings);
  if (next.shortcut !== settings.shortcut && !registerShortcut(next.shortcut)) {
    registerShortcut(settings.shortcut);
    throw new Error('Another app is using that shortcut. Choose a different one.');
  }
  if (next.openAtLogin !== loginItemOn()) setLoginItem(next.openAtLogin);
  settings = next;
  saveSettings(settingsFile(), settings);
  tray?.setContextMenu(trayMenu());
  return { ...settings };
}

// -- open at login -------------------------------------------------------------

// Windows hands these to Neo when it starts at login. macOS passes nothing, so
// there Neo starts in the menu bar because "Start in the menu bar" is on.
const LOGIN_ARGS = ['--hidden'];

/** Whether the system starts Neo at login. The system's answer wins: someone may
 * have removed Neo from Login Items in System Settings. */
function loginItemOn(): boolean {
  if (!app.isPackaged) return settings.openAtLogin;
  return app.getLoginItemSettings({ args: LOGIN_ARGS }).openAtLogin;
}

function setLoginItem(open: boolean): void {
  // A development build never registers itself to start at login.
  if (!app.isPackaged) return;
  app.setLoginItemSettings({ openAtLogin: open, args: LOGIN_ARGS });
}

/** This launch came from logging in, so Neo waits in the menu bar. */
function openedAtLogin(): boolean {
  if (process.argv.includes('--hidden')) return true;
  return app.isPackaged && app.getLoginItemSettings().wasOpenedAtLogin === true;
}

// -- lifecycle -----------------------------------------------------------------

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());

  // Start the backend straight away, while Electron is still getting ready: it
  // is the slowest part of opening Neo, so it should not wait for the window.
  const starting = Backend.create({
    binary: backendBinary(process.resourcesPath, app.isPackaged, APP_ROOT),
    externalUrl: app.isPackaged ? undefined : process.env.PRIVIA_API_URL,
    externalToken: process.env.PRIVIA_API_TOKEN,
  }).then((created) => {
    created.start();
    return created;
  });

  app.whenReady().then(async () => {
    settings = loadSettings(settingsFile());
    backend = await starting;

    lockDown();
    serveBundle();
    registerIpc();
    applicationMenu();
    createTray();
    registerShortcut(settings.shortcut);

    settings.openAtLogin = loginItemOn();
    main = createWindow(!(settings.startHidden || openedAtLogin()) || !tray);

    app.on('activate', () => showWindow());
  });

  app.on('before-quit', () => {
    quitting = true;
  });
  // With a menu-bar icon Neo keeps running when its window closes.
  app.on('window-all-closed', () => {
    if (!tray || !settings.keepRunning) app.quit();
  });
  app.on('will-quit', () => {
    globalShortcut.unregisterAll();
    if (backend) backend.stop();
    else void starting.then((created) => created.stop());
  });
}
