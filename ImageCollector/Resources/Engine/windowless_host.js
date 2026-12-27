'use strict';
const {app, BaseWindow, WebContentsView, session, Menu} = require('electron');
// A helper failure must exit instead of Electron's default native error dialog.
process.on('uncaughtException', () => app.exit(1));
process.on('unhandledRejection', () => app.exit(1));
const fs = require('node:fs');
const net = require('node:net');
const crypto = require('node:crypto');
const path = require('node:path');

const socketPath = process.env.IMAGE_COLLECTOR_WINDOWLESS_SOCKET;
const token = process.env.IMAGE_COLLECTOR_WINDOWLESS_TOKEN;
const profile = process.argv.find(arg => arg.startsWith('--user-data-dir='));
if (!socketPath || !token || !profile) throw new Error('missing_windowless_configuration');
delete process.env.IMAGE_COLLECTOR_WINDOWLESS_TOKEN;
delete process.env.IMAGE_COLLECTOR_WINDOWLESS_SOCKET;
const profilePath = fs.realpathSync(profile.slice('--user-data-dir='.length));
const logsPath = path.join(profilePath, 'logs');
const crashPath = path.join(profilePath, 'crashes');
fs.mkdirSync(logsPath, {recursive: true, mode: 0o700});
fs.mkdirSync(crashPath, {recursive: true, mode: 0o700});
app.setPath('userData', profilePath);
app.setPath('sessionData', profilePath);
app.setPath('crashDumps', crashPath);
app.setAppLogsPath(logsPath);
if (process.platform === 'darwin') app.setActivationPolicy('accessory');
if (!app.requestSingleInstanceLock()) app.exit(1);
app.enableSandbox();
app.commandLine.appendSwitch('enable-automation');

const pages = new Map();
let window = null;
let active = null;
let windowBounds = null;
let server = null;
let quitting = false;
const size = {width: 1440, height: 900};

function updateTitle(view) {
  if (!window || window.isDestroyed() || active !== view) return;
  let origin = '';
  try { origin = new URL(view.webContents.getURL()).origin; } catch (_) {}
  window.setTitle((process.env.IMAGE_COLLECTOR_BROWSER_TITLE || '') + (origin && origin !== 'null' ? ' — ' + origin : ''));
}

async function createPage(id) {
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(id) || pages.has(id)) throw new Error('invalid_page');
  const view = new WebContentsView({webPreferences: {
    nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true,
    backgroundThrottling: false, spellcheck: false, disableDialogs: true
  }});
  view.setBounds({x: 0, y: 0, ...size});
  pages.set(id, view);
  view.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  view.webContents.on('before-input-event', (event, input) => {
    if (!input.meta || input.control || input.alt || input.shift || input.type !== 'keyDown' || active !== view) return;
    const history = view.webContents.navigationHistory;
    if (input.key === '[' || input.key === 'ArrowLeft') {
      event.preventDefault();
      if (history.canGoBack()) history.goBack();
    } else if (input.key === ']' || input.key === 'ArrowRight') {
      event.preventDefault();
      if (history.canGoForward()) history.goForward();
    } else if (input.key.toLowerCase() === 'w') {
      event.preventDefault();
      if (window) window.close();
    }
  });
  view.webContents.on('will-navigate', (event, url) => {
    if (!/^https?:\/\//i.test(url) && !/^about:blank(?:#|$)/.test(url)) event.preventDefault();
  });
  view.webContents.on('destroyed', () => pages.delete(id));
  view.webContents.on('did-navigate', () => updateTitle(view));
  view.webContents.on('did-navigate-in-page', () => updateTitle(view));
  await view.webContents.loadURL('about:blank#' + id);
}

function hide() {
  if (window && !window.isDestroyed()) {
    const previous = window;
    const view = active;
    windowBounds = previous.getBounds();
    window = null;
    active = null;
    if (view) previous.contentView.removeChildView(view);
    // The WebContentsView remains in pages. Only the presentation window is destroyed.
    previous.destroy();
  }
  return status();
}

function status() {
  return {pid: process.pid, hidden: !window || window.isDestroyed() || !window.isVisible(),
    windows: BaseWindow.getAllWindows().length, pages: pages.size,
    isolated_storage: app.getPath('userData') === profilePath && app.getPath('sessionData') === profilePath &&
      app.getPath('logs') === logsPath && app.getPath('crashDumps') === crashPath};
}

function show(id) {
  const view = pages.get(id);
  if (!view || view.webContents.isDestroyed()) throw new Error('closed_page');
  if (!window || window.isDestroyed()) {
    window = new BaseWindow({show: false, width: 1442, height: 980,
      ...windowBounds, title: process.env.IMAGE_COLLECTOR_BROWSER_TITLE || ''});
    const created = window;
    created.on('resize', () => {
      if (window !== created) return;
      const bounds = created.getContentBounds();
      if (active) active.setBounds({x: 0, y: 0, width: bounds.width, height: bounds.height});
    });
    created.on('close', event => {
      if (quitting) return;
      // A user closing the presentation has the same semantics as hiding it.
      event.preventDefault();
      if (window === created) hide();
    });
  }
  if (active && active !== view) window.contentView.removeChildView(active);
  active = view;
  window.contentView.addChildView(view);
  const bounds = window.getContentBounds();
  view.setBounds({x: 0, y: 0, width: bounds.width, height: bounds.height});
  if (window.isMinimized()) window.restore();
  window.show();
  updateTitle(view);
  view.webContents.focus();
  return status();
}

app.whenReady().then(async () => {
  // Keep editing/closing available without Electron's default Quit/DevTools menu.
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {role: 'editMenu'}, {role: 'windowMenu', submenu: [{role: 'minimize'}, {role: 'zoom'}, {role: 'close'}]}
  ]));
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
  session.defaultSession.setDevicePermissionHandler(() => false);
  session.defaultSession.on('will-download', event => event.preventDefault());
  await createPage('initial');
  server = net.createServer(connection => {
    let buffer = '';
    let answered = false;
    connection.setEncoding('utf8');
    connection.setTimeout(5000, () => connection.destroy());
    connection.on('error', () => {});
    connection.on('data', async chunk => {
      if (answered) return;
      buffer += chunk;
      if (buffer.length > 8192) { connection.destroy(); return; }
      if (!buffer.includes('\n')) return;
      answered = true;
      try {
        const request = JSON.parse(buffer.slice(0, buffer.indexOf('\n')));
        if (typeof request.token !== 'string' || request.token.length !== token.length ||
            !crypto.timingSafeEqual(Buffer.from(request.token), Buffer.from(token))) throw new Error('unauthorized');
        let result;
        switch (request.command) {
          case 'status': result = status(); break;
          case 'new_page': await createPage(request.id); result = status(); break;
          case 'show': result = show(request.id); break;
          case 'hide': result = hide(); break;
          case 'quit': connection.end(JSON.stringify({ok: true}) + '\n'); app.quit(); return;
          default: throw new Error('invalid_command');
        }
        connection.end(JSON.stringify({ok: true, ...result}) + '\n');
      } catch (_) {
        connection.end(JSON.stringify({ok: false}) + '\n');
      }
    });
  });
  server.on('error', () => app.quit());
  server.listen(socketPath, () => fs.chmodSync(socketPath, 0o600));
}).catch(() => app.quit());
app.on('window-all-closed', () => {});
app.on('before-quit', () => { quitting = true; if (server) server.close(); });
