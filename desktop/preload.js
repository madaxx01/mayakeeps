'use strict';

const { clipboard, contextBridge, ipcRenderer } = require('electron');

const HOTKEY_LABEL = process.platform === 'darwin' ? '⌘⇧M' : 'Ctrl+Shift+M';

contextBridge.exposeInMainWorld('mayaDesktop', {
  isDesktop: true,
  platform: process.platform,
  hotkey: process.env.MAYAKEEPS_WIDGET_HOTKEY || HOTKEY_LABEL,

  readClipboard() {
    try {
      return clipboard.readText() || '';
    } catch (_) {
      return '';
    }
  },

  setIgnoreMouse(ignore) {
    ipcRenderer.send('widget:set-ignore-mouse', Boolean(ignore));
  },

  moveWindow(dx, dy) {
    ipcRenderer.send('widget:move-by', { dx: Math.round(dx), dy: Math.round(dy) });
  },

  setDrawerOpen(open) {
    ipcRenderer.send('widget:drawer-state', Boolean(open));
  },

  openExternal(url) {
    ipcRenderer.send('widget:open-external', String(url || ''));
  },

  hideWidget() {
    ipcRenderer.send('widget:hide');
  },

  quit() {
    ipcRenderer.send('widget:quit');
  },

  onToggleDrawer(callback) {
    ipcRenderer.on('widget:toggle-drawer', () => callback());
  },

  onToggleVoice(callback) {
    ipcRenderer.on('widget:toggle-voice', () => callback());
  },
});
