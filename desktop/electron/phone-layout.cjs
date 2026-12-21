// All rectangles are in display-independent pixels, except video, which comes
// from the decoder. Match .phone-bar, .nav-strip and .stage in PhoneWindowView.
const barHeight = 46
const stagePadding = 8
const drawerWidth = 320
const minStageWidth = 272
const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

function videoSize(width, height) {
  const valid = n => Number.isInteger(n) && n > 0 && n <= 8192
  return valid(width) && valid(height) ? { width, height } : { width: 480, height: 854 }
}

function phoneLayout({ video, workArea, drawer = false, zoom = 1, frame = { width: 0, height: 0 }, preferred, previous, preset }) {
  const aspect = video.width / video.height
  const availableWidth = Math.max(1, workArea.width - frame.width)
  const availableHeight = Math.max(1, workArea.height - frame.height)
  // On exceptionally narrow displays the inspector overlays the stage.
  const side = drawer && availableWidth >= Math.ceil((drawerWidth + minStageWidth) * zoom)
    ? Math.round(drawerWidth * zoom) : 0
  const extra = {
    width: side + Math.round(stagePadding * 2 * zoom),
    height: Math.round(barHeight * 2 * zoom)
  }
  const minWidth = Math.min(availableWidth, Math.ceil(minStageWidth * zoom) + side)
  const minHeight = Math.min(availableHeight, Math.ceil(236 * zoom))
  const longest = Math.max(video.width, video.height)
  const desired = preferred ?? (preset === 'fit' ? Infinity : preset === 'regular' ? 620 : 480)
  const minScale = Math.max((minWidth - extra.width) / video.width, (minHeight - extra.height) / video.height)
  const maxScale = Math.min((availableWidth - extra.width) / video.width, (availableHeight - extra.height) / video.height)
  // Leave a small margin on first open, even if the device is larger than the display.
  const margin = preferred ? 0 : 32
  const fitScale = Math.min((availableWidth - extra.width - margin) / video.width, (availableHeight - extra.height - margin) / video.height)
  const scale = clamp(Math.min(desired / longest, fitScale), minScale, maxScale)
  let width = clamp(Math.round(video.width * scale) + extra.width, minWidth, availableWidth) + frame.width
  let height = clamp(Math.round(video.height * scale) + extra.height, minHeight, availableHeight) + frame.height
  // The macOS work area can vary by a few points while the Dock animates.
  // Preserve both rounded dimensions, including after a manual resize, instead
  // of fitting a new video to the changed area when only the tools toggle.
  if (previous?.aspect === aspect && previous.zoom === zoom) {
    const w = previous.bounds.width - frame.width - previous.side + side
    const h = previous.bounds.height - frame.height
    const roundingError = Math.abs(w - extra.width - (h - extra.height) * aspect)
    if (w >= minWidth && w <= availableWidth && h >= minHeight && h <= availableHeight &&
        roundingError <= Math.max(1, aspect)) {
      width = w + frame.width
      height = h + frame.height
    }
  }
  // Anchor the video during rotations and inspector changes, not the new outer frame.
  const centerX = previous
    ? previous.bounds.x + (previous.bounds.width - previous.side) / 2
    : workArea.x + workArea.width / 2
  const centerY = previous
    ? previous.bounds.y + previous.bounds.height / 2
    : workArea.y + workArea.height / 2
  const x = clamp(Math.round(centerX - (width - side) / 2), workArea.x, workArea.x + workArea.width - width)
  const y = clamp(Math.round(centerY - height / 2), workArea.y, workArea.y + workArea.height - height)
  return {
    bounds: { x, y, width, height },
    minimum: { width: minWidth + frame.width, height: minHeight + frame.height },
    aspect, extra, side, zoom
  }
}

module.exports = { phoneLayout, videoSize }
