const { screen } = require('electron')
const { phoneLayout, videoSize } = require('./phone-layout.cjs')
const phoneLayouts = new WeakMap()

function fitPhoneWindow(win, preset) {
  const state = phoneLayouts.get(win)
  if (!state || state.fitting || win.isDestroyed() || win.isFullScreen() || win.isMaximized() || win.isMinimized()) return
  const reset = ['compact', 'regular', 'fit'].includes(preset)
  if (reset) {
    state.preset = preset
    state.preferred = undefined
  }
  const bounds = win.getBounds()
  const content = win.getContentBounds()
  const display = screen.getDisplayMatching(bounds)
  const zoom = win.webContents.getZoomFactor()
  const layout = phoneLayout({
    ...state, workArea: display.workArea, zoom,
    frame: { width: bounds.width - content.width, height: bounds.height - content.height },
    previous: {
      bounds, side: state.layout.side,
      // Current native bounds include manual resizes. Only reuse their size
      // when the display, decoded aspect and UI scale still agree.
      aspect: !reset && display.id === state.displayId ? state.layout.aspect : undefined,
      zoom: state.zoom
    }
  })
  state.fitting = true
  try {
    state.layout = layout
    state.displayId = display.id
    state.zoom = zoom
    win.setAspectRatio(0)
    win.setMinimumSize(layout.minimum.width, layout.minimum.height)
    win.setBounds(layout.bounds)
    win.setAspectRatio(layout.aspect, layout.extra)
  } finally {
    state.fitting = false
  }
}

function attachPhoneLayout(win, video, layout, preset) {
  const state = { video, layout, preset, drawer: false }
  phoneLayouts.set(win, state)
  fitPhoneWindow(win)
  win.once('ready-to-show', () => fitPhoneWindow(win))
  win.on('resized', () => {
    if (state.fitting || win.isMaximized() || win.isFullScreen()) return
    const [w, h] = win.getContentSize()
    const { extra } = state.layout
    state.preferred = Math.max(w - extra.width, h - extra.height)
  })
  win.on('move', () => {
    if (!state.fitting && screen.getDisplayMatching(win.getBounds()).id !== state.displayId) fitPhoneWindow(win)
  })
  for (const event of ['leave-full-screen', 'unmaximize', 'restore']) win.on(event, () => fitPhoneWindow(win))
  win.webContents.ipc.on('phone:fit', (_ev, input) => {
    if (typeof input?.drawer !== 'boolean') return
    const video = videoSize(input.width, input.height)
    if (!input.preset && video.width === state.video.width && video.height === state.video.height &&
        input.drawer === state.drawer && win.webContents.getZoomFactor() === state.zoom) return
    state.video = video
    state.drawer = input.drawer
    fitPhoneWindow(win, input.preset)
  })
}

function fitChangedDisplay(windows, display, changed) {
  if (!changed.includes('workArea') && !changed.includes('bounds')) return
  for (const win of windows) {
    if (phoneLayouts.get(win)?.displayId === display.id) fitPhoneWindow(win)
  }
}

function revealPhoneWindow(win, preset) {
  if (win.isMinimized()) win.restore()
  if (preset && win.isMaximized() && !win.isFullScreen()) win.unmaximize()
  win.show()
  fitPhoneWindow(win, preset)
  win.focus()
}

module.exports = { attachPhoneLayout, fitChangedDisplay, revealPhoneWindow }
