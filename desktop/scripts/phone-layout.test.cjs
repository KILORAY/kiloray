const test = require('node:test')
const assert = require('node:assert/strict')
const { phoneLayout, videoSize } = require('../electron/phone-layout.cjs')

const video = videoSize(480, 848)
const workArea = { x: 0, y: 30, width: 1420, height: 846 }

function checkFit(layout, area, frame = { width: 0, height: 0 }) {
  const { bounds, minimum, extra, aspect } = layout
  assert.ok(bounds.x >= area.x && bounds.x + bounds.width <= area.x + area.width)
  assert.ok(bounds.y >= area.y && bounds.y + bounds.height <= area.y + area.height)
  assert.ok(bounds.width >= minimum.width && bounds.height >= minimum.height)
  const width = bounds.width - extra.width - frame.width
  const height = bounds.height - extra.height - frame.height
  assert.ok(Math.abs(width - height * aspect) <= 1, 'one pixel rounding tolerance')
}

test('default window is compact, independent of guest resolution', () => {
  for (const v of [video,videoSize(720,1280)]) {
    const compact = phoneLayout({ video:v,workArea })
    assert.equal(compact.bounds.height,572)
    assert.ok(compact.bounds.width <= 288)
    checkFit(compact,workArea)
    const regular = phoneLayout({ video:v,workArea,preset:'regular' })
    assert.equal(regular.bounds.height,712)
    checkFit(regular,workArea)
  }
})

test('fit mode uses the vertical space without square side margins', () => {
  const layout = phoneLayout({ video, workArea, preset:'fit' })
  checkFit(layout, workArea)
  assert.equal(layout.bounds.width, 425)
  assert.equal(layout.bounds.height, 814)
  assert.deepEqual(layout.extra, { width: 16, height: 92 })
})

test('tool drawer opens beside the stream and closes without moving or shrinking it', () => {
  const initial = phoneLayout({ video, workArea })
  const opened = phoneLayout({ video, workArea, previous: initial, drawer: true })
  const closed = phoneLayout({ video, workArea, previous: opened })
  checkFit(opened, workArea)
  assert.equal(opened.bounds.x, initial.bounds.x)
  assert.equal(opened.bounds.width - initial.bounds.width, 320)
  assert.equal(opened.bounds.height, initial.bounds.height)
  assert.deepEqual(closed.bounds, initial.bounds)
})

test('inspector keeps the exact 425 × 815 frame when the macOS work area changes from 847 to 849', () => {
  const area = { x: 0, y: 33, width: 1470, height: 847 }
  const initial = phoneLayout({ video, workArea: area, preset:'fit' })
  assert.equal(initial.bounds.width, 425)
  assert.equal(initial.bounds.height, 815)
  let previous = initial
  for (const height of [849, 846, 847, 849]) {
    const drawer = !previous.side
    previous = phoneLayout({ video, workArea: { ...area, height }, previous, drawer })
    assert.deepEqual(previous.bounds, { ...initial.bounds, width: drawer ? 745 : 425 })
  }
})

test('preservation never exceeds available space or overrides a zoom change', () => {
  const initial = phoneLayout({ video, workArea, preset:'fit' })
  const small = { ...workArea, width: 680, height: 700 }
  const squeezed = phoneLayout({ video, workArea: small, drawer: true, previous: initial })
  checkFit(squeezed, small)
  assert.ok(squeezed.bounds.width < initial.bounds.width + 320)
  const zoomed = phoneLayout({ video, workArea, zoom: 1.25, drawer: true, previous: initial })
  checkFit(zoomed, workArea)
  assert.equal(zoomed.side, 400)
})

test('a rotation from a manually resized portrait stream preserves its long edge', () => {
  const previous = phoneLayout({ video, workArea, preferred: 600 })
  const rotated = phoneLayout({ video: videoSize(848, 480), workArea, previous, preferred: 600 })
  checkFit(rotated, workArea)
  assert.equal(rotated.bounds.width - rotated.extra.width, 600)
  assert.equal(rotated.bounds.height - rotated.extra.height, previous.bounds.width - previous.extra.width)
})

test('off-center rotated streams stay on a secondary display with zoom and native frame', () => {
  const area = { x: -1600, y: -220, width: 1600, height: 920 }
  const frame = { width: 16, height: 38 }
  const previous = { bounds: { x: -120, y: 484, width: 400, height: 500 }, side: 0 }
  const layout = phoneLayout({
    video: videoSize(1920, 1080), workArea: area, frame, previous, drawer: true, zoom: 1.25
  })
  checkFit(layout, area, frame)
  assert.equal(layout.side, 400)
  assert.equal(layout.bounds.x + layout.bounds.width, 0)
})

test('on a narrow display the drawer overlays the video without taking its width', () => {
  const area = { ...workArea, width: 540, height: 750 }
  const before = phoneLayout({ video, workArea: area })
  const after = phoneLayout({ video, workArea: area, drawer: true, previous: before })
  checkFit(after, area)
  assert.equal(after.side, 0)
  assert.deepEqual(after.bounds, before.bounds)
})

test('invalid metadata never yields zero, infinite or excessively large startup bounds', () => {
  for (const width of [0, -3, NaN, Infinity, 90.1, '480', 9000]) {
    assert.deepEqual(videoSize(width, 1200), { width: 480, height: 854 })
  }
})
