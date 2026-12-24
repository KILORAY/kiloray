const { BrowserWindow, nativeTheme, screen } = require('electron')
const { phoneLayout, videoSize } = require('./phone-layout.cjs')
const { attachPhoneLayout, revealPhoneWindow } = require('./phone-window.cjs')
const path = require('node:path')

async function openPhoneWindow(opts, {
  mainWindow, phoneWindows, assignGroup, detachWindow, appUrl, iconPath, protectLocalWindow
}) {
  const { hostIp, port = 18182, dbId, name = dbId, width = 480, height = 854, syncTargets, syncFollowers } = opts
  const key = [hostIp, ...(Number(port) === 18182 ? [] : [port]), dbId].join(':')
  const existing = phoneWindows.get(key)
  if (existing && !existing.isDestroyed()) {
    assignGroup(existing, syncTargets, syncFollowers)
    if (existing.webContents.isCrashed()) existing.webContents.reload()
    revealPhoneWindow(existing, opts.preset)
    return { opened: true, reused: true }
  }
  const display = mainWindow && !mainWindow.isDestroyed()
    ? screen.getDisplayMatching(mainWindow.getBounds()) : screen.getPrimaryDisplay()
  const video = videoSize(width, height)
  const layout = phoneLayout({ video, workArea: display.workArea, preset: opts.preset })
  // Avoid stacking equal-sized windows exactly on top of one another.
  const { bounds } = layout
  const occupied = [...phoneWindows.values()].filter(w => !w.isDestroyed() && w.isVisible()).map(w => w.getBounds())
  const center = bounds.x
  for (const offset of [0, 38, -38, 76, -76, 114, -114]) {
    const x = center + offset
    if (x >= display.workArea.x && x + bounds.width <= display.workArea.x + display.workArea.width &&
        occupied.every(b => Math.abs(b.x - x) > 20)) { bounds.x = x; break }
  }
  const win = new BrowserWindow({
    icon: iconPath,
    ...layout.bounds,
    show: false,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#1c1c1b' : '#f6f5f3',
    title: `${name} (${dbId}) — KILORAY`,
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    trafficLightPosition: { x: 12, y: 16 },
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: false
    }
  })
  attachPhoneLayout(win, video, layout, opts.preset)
  const params = new URLSearchParams({
    hostIp,
    port: String(port),
    dbId,
    name,
    width: String(video.width),
    height: String(video.height)
  })
  if (opts.osType === 'ios' || opts.osType === 'android') params.set('osType', opts.osType)
  win.on('page-title-updated', event => event.preventDefault())
  protectLocalWindow(win)
  phoneWindows.set(key, win)
  assignGroup(win, syncTargets, syncFollowers)
  win.on('closed', () => { detachWindow(win); if (phoneWindows.get(key) === win) phoneWindows.delete(key) })
  try {
    await win.loadURL(appUrl(`/phone?${params.toString()}`))
    if (!win.isDestroyed()) revealPhoneWindow(win)
  } catch (err) {
    if (!win.isDestroyed()) win.destroy()
    throw err
  }
  return { opened: true, reused: false }
}

module.exports = { openPhoneWindow }
