const test = require('node:test')
const assert = require('node:assert/strict')
const load = require('./load-flow.cjs')
const plan = load('flowPlan')
const {flowTemplates} = load('flowTemplates')
const compile = template => plan.compile({...plan.newPlan(), ...template})
const settings = 'com.android.settings'
const gallery = 'com.android.gallery3d'
const camera = 'com.android.camera2'
const permissions = 'com.android.permissioncontroller'
const title = text => ({package: settings, text})
const row = text => ({...title(text), enabled: true, resource_id: 'android:id/title'})

// Execute the compiled template against a changing accessibility tree. No device I/O.
async function run(name, pages, level = 80) {
  const template = flowTemplates.find(t => t.title === name)
  const actions = [], logs = []
  let page = 0
  const matches = (n, s) => Object.entries(s).every(([key, value]) => n[key] === value)
  function readPage() {
    const nodes = pages[page] || []
    return {nodes, has: selector => nodes.some(n => matches(n, selector))}
  }
  const sdk = {
    device: {os: 'android'}, step: (_, body) => body(), log: message => logs.push(message),
    openApp: pkg => actions.push(pkg), battery: () => ({level}), sleep: () => {},
    readPage,
    tap(selector) {
      assert.equal(readPage().nodes.filter(n => matches(n, selector)).length, 1)
      assert.deepEqual(selector, row(selector.text))
      actions.push(selector.text)
      page++
    },
    swipeUp() { actions.push('上滑'); page++ }
  }
  const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor
  await new AsyncFunction(...Object.keys(sdk), compile(template))(...Object.values(sdk))
  return {actions, log: logs.join('\n')}
}

test('stock Android templates compile with independent nodes and only read or navigate', () => {
  assert.equal(flowTemplates.length, 6)
  assert.equal(new Set(flowTemplates.map(t => t.title)).size, flowTemplates.length)
  const ids = new Set()
  for (const template of flowTemplates) {
    assert.ok(template.description)
    assert.match(compile(template), /仅支持 Android/)
    for (const node of plan.flatten(template.steps)) {
      assert.ok(!ids.has(node.id))
      ids.add(node.id)
      assert.ok(['open','sleep','log','branch','end','battery','tap','swipe'].includes(node.kind))
      if (node.kind === 'branch') assert.ok(Array.isArray(node.yes) && Array.isArray(node.no))
      if (node.kind === 'open') assert.ok([settings, gallery, camera].includes(node.value))
      if (node.kind === 'tap') {
        assert.ok(['存储空间','网络和互联网','互联网','权限'].includes(node.value))
        assert.deepEqual(node.selector, row(node.value))
      }
    }
  }
})

test('photo workflows stop at permission prompts, startup errors and empty albums', async () => {
  for (const [name, pkg] of [['相册素材预检',gallery],['相机启动检查',camera]]) {
    const blocked = await run(name, [[{package: permissions}]])
    assert.deepEqual(blocked.actions, [pkg])
    assert.match(blocked.log, /手动处理/)
    assert.doesNotMatch(blocked.log, /已检测到相册|请手动确认预览/)
    assert.match((await run(name, [[]])).log, /未检测到/)
  }
  for (const text of ['没有可用的相册。','没有图片/视频。']) {
    const result = await run('相册素材预检', [[{package: gallery, text}]])
    assert.match(result.log, /没有可用|相册为空/)
    assert.doesNotMatch(result.log, /核对素材、顺序/)
  }
  const album = await run('相册素材预检', [[{package: gallery, text: 'private-file'}]])
  assert.match(album.log, /手动核对素材/)
  assert.doesNotMatch(album.log, /private-file/)
  const shutter = {package: camera, resource_id: camera + ':id/shutter_button', enabled: true}
  assert.match((await run('相机启动检查', [[shutter]])).log, /手动确认预览/)
  assert.match((await run('相机启动检查', [[{...shutter, enabled: false}]])).log, /未检测到可用的快门/)
})

test('storage checks handle a low battery, a small display and unknown pages', async () => {
  const name = '发布前电量与存储'
  const low = await run(name, [[row('网络和互联网')], [row('存储空间')], [title('释放空间')]], 29)
  assert.deepEqual(low.actions, [settings, '上滑', '存储空间'])
  assert.match(low.log, /低于 30%/)
  assert.match(low.log, /手动核对剩余容量/)
  const normal = await run(name, [[row('存储空间')], []], 30)
  assert.deepEqual(normal.actions, [settings, '存储空间'])
  assert.match(normal.log, /达到 30%/)
  assert.match(normal.log, /未识别到存储详情/)
  const other = await run(name, [[{...row('存储空间'), package: 'other'}]])
  assert.deepEqual(other.actions, [settings])
  assert.match(other.log, /未找到「存储空间」/)
})

test('network navigation never operates the Wi-Fi switch or logs the network name', async () => {
  const name = '网络与 Wi-Fi 检查'
  const network = [row('网络和互联网')]
  const result = await run(name, [network, [row('互联网')], [row('WLAN'), title('private-network')]])
  assert.deepEqual(result.actions, [settings, '网络和互联网', '互联网'])
  assert.match(result.log, /手动核对开关/)
  assert.doesNotMatch(result.log, /private-network/)
  const missing = await run(name, [network, [row('WLAN')]])
  assert.deepEqual(missing.actions, [settings, '网络和互联网'])
  assert.match(missing.log, /未找到「互联网」/)
})

test('app checks require the selected app information page and stop before granting access', async () => {
  for (const name of ['应用权限核对', '应用版本核对']) {
    const other = await run(name, [[row('权限'), {package: 'other', text: '应用信息'}]])
    assert.deepEqual(other.actions, [])
    assert.match(other.log, /长按目标应用图标/)
  }
  const info = title('应用信息')
  const access = await run('应用权限核对', [[info, row('权限')], [{package: permissions, text: '允许'}]])
  assert.deepEqual(access.actions, ['权限'])
  assert.match(access.log, /核对允许与拒绝/)
  const version = [info, title('版本 1.2.3')]
  const visible = await run('应用版本核对', [version])
  assert.deepEqual(visible.actions, [])
  assert.match(visible.log, /手动与目标版本比对/)
  assert.doesNotMatch(visible.log, /1\.2\.3/)
  const scrolled = await run('应用版本核对', [[info], version])
  assert.deepEqual(scrolled.actions, ['上滑'])
  assert.match(scrolled.log, /手动与目标版本比对/)
  const missing = await run('应用版本核对', [[info], [info]])
  assert.match(missing.log, /未找到版本文字/)
})
