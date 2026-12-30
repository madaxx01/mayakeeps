'use strict';

const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  globalShortcut,
  ipcMain,
  nativeImage,
  screen,
  session,
  shell,
} = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');
const zlib = require('zlib');

const REPO_ROOT = path.resolve(__dirname, '..');
const HOST = process.env.MAYAKEEPS_HOST || '127.0.0.1';
const PORT = Number(process.env.MAYAKEEPS_PORT || '8765');
const BASE_URL = (process.env.MAYAKEEPS_WIDGET_URL || `http://${HOST}:${PORT}`).replace(/\/+$/, '');
const BASE_ORIGIN = new URL(BASE_URL).origin;
const HOTKEY = process.env.MAYAKEEPS_WIDGET_HOTKEY || 'CommandOrControl+Shift+M';

function isLocalOrigin(url) {
  try {
    return new URL(String(url || '')).origin === BASE_ORIGIN;
  } catch (_) {
    return false;
  }
}

const WINDOW_WIDTH = 480;
const WINDOW_HEIGHT = 660;

let mainWindow = null;
let tray = null;
let backendProc = null;
let widgetVisible = true;
let savePosTimer = null;

// --- Single-instance lock ---
if (process.platform === 'linux') {
  app.commandLine.appendSwitch('enable-transparent-visuals');
}
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
}

// --- Pure-JS crisp PNG generator for cross-platform Tray icon ---
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c ^= buf[i];
    for (let k = 0; k < 8; k++) {
      c = (c >>> 1) ^ (0xedb88320 & -(c & 1));
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crcBuf]);
}

function createTrayIcon() {
  const size = 22;
  const raw = Buffer.alloc(size * (1 + size * 4));
  const cx = (size - 1) / 2;
  const cy = (size - 1) / 2;
  const rOuter = 8.4;

  // macOS template icons use black + alpha; Windows/Linux use MayaKeeps blue orb
  const isMac = process.platform === 'darwin';
  const fillR = isMac ? 0 : 122;
  const fillG = isMac ? 0 : 162;
  const fillB = isMac ? 0 : 247;

  for (let y = 0; y < size; y++) {
    const rowStart = y * (1 + size * 4);
    raw[rowStart] = 0; // filter type 0
    for (let x = 0; x < size; x++) {
      const idx = rowStart + 1 + x * 4;
      const dist = Math.hypot(x - cx, y - cy);
      // Cut out two cute eyes in the orb
      const leftEye = Math.hypot((x - (cx - 2.6)) / 1.2, (y - (cy - 0.6)) / 2.0) <= 1.0;
      const rightEye = Math.hypot((x - (cx + 2.6)) / 1.2, (y - (cy - 0.6)) / 2.0) <= 1.0;

      if (dist <= rOuter && !leftEye && !rightEye) {
        const edgeAlpha = Math.max(0, Math.min(1, rOuter - dist + 0.6));
        raw[idx] = fillR;
        raw[idx + 1] = fillG;
        raw[idx + 2] = fillB;
        raw[idx + 3] = Math.round(edgeAlpha * 255);
      }
    }
  }

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const idat = zlib.deflateSync(raw);
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const png = Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
  const img = nativeImage.createFromBuffer(png);
  if (isMac) img.setTemplateImage(true);
  return img;
}

// --- Window Position Persistence ---
function stateFilePath() {
  return path.join(app.getPath('userData'), 'widget-state.json');
}

function defaultPosition() {
  const { workArea } = screen.getPrimaryDisplay();
  return {
    x: workArea.x + workArea.width - WINDOW_WIDTH - 12,
    y: workArea.y + workArea.height - WINDOW_HEIGHT - 12,
  };
}

function clampToDisplays(x, y) {
  const displays = screen.getAllDisplays();
  const center = { x: x + WINDOW_WIDTH / 2, y: y + WINDOW_HEIGHT / 2 };
  const target = screen.getDisplayNearestPoint(center) || displays[0];
  const wa = target.workArea;
  return {
    x: Math.max(wa.x - WINDOW_WIDTH + 96, Math.min(wa.x + wa.width - 96, Math.round(x))),
    y: Math.max(wa.y - WINDOW_HEIGHT + 96, Math.min(wa.y + wa.height - 96, Math.round(y))),
  };
}

function loadSavedPosition() {
  try {
    const data = JSON.parse(fs.readFileSync(stateFilePath(), 'utf8'));
    if (typeof data.x === 'number' && typeof data.y === 'number') {
      return clampToDisplays(data.x, data.y);
    }
  } catch (_) {}
  return defaultPosition();
}

function scheduleSavePosition() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  clearTimeout(savePosTimer);
  savePosTimer = setTimeout(() => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const [x, y] = mainWindow.getPosition();
    try {
      fs.writeFileSync(stateFilePath(), JSON.stringify({ x, y }, null, 2));
    } catch (_) {}
  }, 300);
}

// --- Backend Health Check & Auto-Spawn ---
function checkHealth() {
  return new Promise(resolve => {
    const req = http.get(`${BASE_URL}/health`, { timeout: 1200 }, res => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

function findBackendCommand() {
  const isWin = process.platform === 'win32';
  const venvBin = isWin
    ? path.join(REPO_ROOT, '.venv', 'Scripts', 'mayakeeps-web.exe')
    : path.join(REPO_ROOT, '.venv', 'bin', 'mayakeeps-web');
  if (fs.existsSync(venvBin)) {
    return { cmd: venvBin, args: [] };
  }
  const venvPy = isWin
    ? path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe')
    : path.join(REPO_ROOT, '.venv', 'bin', 'python');
  if (fs.existsSync(venvPy)) {
    return { cmd: venvPy, args: ['-m', 'uvicorn', 'mayakeeps.web:app', '--host', HOST, '--port', String(PORT)] };
  }
  return { cmd: 'mayakeeps-web', args: [] };
}

async function ensureBackendRunning() {
  if (await checkHealth()) return true;

  const { cmd, args } = findBackendCommand();
  backendProc = spawn(cmd, args, {
    cwd: REPO_ROOT,
    env: { ...process.env, MAYAKEEPS_HOST: HOST, MAYAKEEPS_PORT: String(PORT) },
    stdio: 'ignore',
    windowsHide: true,
  });
  backendProc.on('exit', () => {
    backendProc = null;
  });

  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    if (await checkHealth()) return true;
    await new Promise(r => setTimeout(r, 350));
  }
  return false;
}

// --- Window Creation ---
function createWindow() {
  const pos = loadSavedPosition();
  mainWindow = new BrowserWindow({
    x: pos.x,
    y: pos.y,
    width: WINDOW_WIDTH,
    height: WINDOW_HEIGHT,
    transparent: true,
    frame: false,
    hasShadow: false,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    backgroundColor: '#00000000',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: true,
    },
  });

  if (process.platform === 'darwin') {
    mainWindow.setAlwaysOnTop(true, 'floating');
    mainWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  } else {
    mainWindow.setAlwaysOnTop(true, 'screen-saver');
  }

  // Click-through by default until pointer hovers over an interactive widget element
  mainWindow.setIgnoreMouseEvents(true, { forward: true });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    try {
      const parsed = new URL(url);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        shell.openExternal(parsed.toString());
      }
    } catch (_) {}
    return { action: 'deny' };
  });

  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!isLocalOrigin(url)) {
      event.preventDefault();
      try {
        const parsed = new URL(url);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
          shell.openExternal(parsed.toString());
        }
      } catch (_) {}
    }
  });

  mainWindow.loadURL(`${BASE_URL}/widget`);

  mainWindow.on('closed', () => {
    clearTimeout(savePosTimer);
    savePosTimer = null;
    mainWindow = null;
  });
}

function showAndToggleDrawer() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!mainWindow.isVisible()) {
    mainWindow.show();
    widgetVisible = true;
    updateTrayMenu();
  }
  mainWindow.focus();
  mainWindow.webContents.send('widget:toggle-drawer');
}

function toggleWidgetVisibility() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isVisible()) {
    mainWindow.hide();
    widgetVisible = false;
  } else {
    mainWindow.show();
    widgetVisible = true;
  }
  updateTrayMenu();
}

function resetWidgetPosition() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const pos = defaultPosition();
  mainWindow.setPosition(pos.x, pos.y);
  scheduleSavePosition();
}

function isLaunchAtLoginSupported() {
  return process.platform === 'darwin' || process.platform === 'win32';
}

function getLaunchAtLogin() {
  if (!isLaunchAtLoginSupported()) return false;
  try {
    return Boolean(app.getLoginItemSettings().openAtLogin);
  } catch (_) {
    return false;
  }
}

function setLaunchAtLogin(enabled) {
  if (!isLaunchAtLoginSupported()) return;
  try {
    app.setLoginItemSettings({
      openAtLogin: Boolean(enabled),
      openAsHidden: true,
    });
  } catch (_) {}
  updateTrayMenu();
}

function updateTrayMenu() {
  if (!tray) return;
  const hotkeyHint = process.platform === 'darwin' ? 'Cmd+Shift+M' : 'Ctrl+Shift+M';
  const menu = Menu.buildFromTemplate([
    {
      label: `Toggle Maya Chat (${hotkeyHint})`,
      click: () => showAndToggleDrawer(),
    },
    {
      label: 'Toggle Realtime Voice (Dots)',
      click: () => {
        if (!mainWindow || mainWindow.isDestroyed()) return;
        if (!mainWindow.isVisible()) {
          mainWindow.show();
          widgetVisible = true;
          updateTrayMenu();
        }
        mainWindow.webContents.send('widget:toggle-voice');
      },
    },
    {
      label: widgetVisible ? 'Hide Floating Orb' : 'Show Floating Orb',
      click: () => toggleWidgetVisibility(),
    },
    { type: 'separator' },
    {
      label: 'Open Full MayaKeeps Web App',
      click: () => shell.openExternal(`${BASE_URL}/`),
    },
    {
      label: 'Open Keepsake Scrapbook',
      click: () => shell.openExternal(`${BASE_URL}/scrapbook/`),
    },
    { type: 'separator' },
    ...(isLaunchAtLoginSupported()
      ? [
          {
            label: 'Launch at Login',
            type: 'checkbox',
            checked: getLaunchAtLogin(),
            click: item => setLaunchAtLogin(item.checked),
          },
        ]
      : []),
    {
      label: 'Reset Widget Position',
      click: () => resetWidgetPosition(),
    },
    {
      label: 'Quit MayaKeeps Widget',
      click: () => app.quit(),
    },
  ]);
  tray.setContextMenu(menu);
}

function createTray() {
  tray = new Tray(createTrayIcon());
  tray.setToolTip('MayaKeeps — Desktop Companion');
  updateTrayMenu();
  if (process.platform !== 'darwin') {
    tray.on('click', () => showAndToggleDrawer());
  }
}

// --- IPC Handlers ---
ipcMain.on('widget:set-ignore-mouse', (_event, ignore) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.setIgnoreMouseEvents(Boolean(ignore), { forward: true });
});

ipcMain.on('widget:move-by', (_event, { dx, dy }) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const [x, y] = mainWindow.getPosition();
  const next = clampToDisplays(x + dx, y + dy);
  mainWindow.setPosition(next.x, next.y);
  scheduleSavePosition();
});

ipcMain.on('widget:drawer-state', (_event, open) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (open) {
    mainWindow.setIgnoreMouseEvents(false);
    mainWindow.focus();
  }
});

ipcMain.on('widget:open-external', (_event, url) => {
  if (typeof url !== 'string') return;
  try {
    const parsed = new URL(url);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      shell.openExternal(parsed.toString());
    }
  } catch (_) {}
});

ipcMain.on('widget:hide', () => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.hide();
    widgetVisible = false;
    updateTrayMenu();
  }
});

ipcMain.on('widget:quit', () => app.quit());

// --- App Lifecycle ---
app.on('second-instance', () => {
  showAndToggleDrawer();
});

app.whenReady().then(async () => {
  if (process.platform === 'darwin' && app.dock) {
    app.dock.hide();
  }

  // Allow microphone access ONLY for our local MayaKeeps origin (Realtime Voice & Push-to-Talk)
  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback) => {
    const pageUrl = (webContents && webContents.getURL && webContents.getURL()) || '';
    const isLocalApp = isLocalOrigin(pageUrl);
    if (isLocalApp && (permission === 'media' || permission === 'audioCapture' || permission === 'microphone')) {
      return callback(true);
    }
    return callback(false);
  });

  await ensureBackendRunning();
  createWindow();
  createTray();

  globalShortcut.register(HOTKEY, () => {
    showAndToggleDrawer();
  });
});

app.on('will-quit', () => {
  clearTimeout(savePosTimer);
  savePosTimer = null;
  globalShortcut.unregisterAll();
  if (backendProc && !backendProc.killed) {
    try {
      backendProc.kill();
    } catch (_) {}
  }
});

app.on('window-all-closed', e => {
  // Keep running in the tray/menu bar
  e.preventDefault();
});
