const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const ts = require('typescript')

const mod = {}
const source = fs.readFileSync(require.resolve('../src/flowStore.ts'), 'utf8')
new Function('exports', ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(mod)
const { storeCommand } = mod
const hint = 'Search apps & games'
const editor = (text = '', options = {}) => ({
  package: 'com.android.vending', class_name: 'android.widget.EditText', resource_id: '',
  enabled: true, clickable: true, text, content_desc: hint, ...options,
})
const button = text => editor(text, { class_name: 'android.widget.Button', content_desc: '' })
const named = (name, command) => 'await step("' + name + '", async () => {' + command + '; return true })\n'
const locate = named('定位', storeCommand('storeFocus', ''))
const fill = named('填写', storeCommand('storeFill', 'Google Maps'))

// Exercise the same QuickJS/WASM and SDK as the host. Only RPC replies are fixtures.
async function run(script, pages, saved = []) {
  const child = spawn(process.execPath, [require.resolve('../../server/automation-runner.cjs')], { timeout: 5000 })
  const messages = createInterface({ input: child.stdout })
  const send = data => child.stdin.write(JSON.stringify(data) + '\n')
  const writes = [], commits = []
  let current
  try {
    send({ source: script + 'return true', device: { os: 'android' }, params: {} })
    for await (const line of messages) {
      const { op, args: [arg] } = JSON.parse(line)
      if (op === 'failure' || op === 'result') return { op, value: arg, writes, commits }
      let value = null
      switch (op) {
        case 'begin': value = { done: saved.includes(arg), value: true }; break
        case 'commit': commits.push(arg); break
        case 'sleep': break
        case 'page':
          assert.ok(pages.length, 'unexpected page read')
          value = current = pages.shift()
          break
        case 'tap':
          assert.equal(arg.package, 'com.android.vending')
          assert.equal(current.filter(n => Object.entries(arg).every(([k, v]) => n[k] === v)).length, 1)
          writes.push(['tap', arg.class_name])
          break
        case 'input': writes.push(['input', arg]); break
        default: assert.fail('unexpected RPC ' + op)
      }
      send({ value })
    }
    assert.fail('runner exited without result')
  } finally {
    child.stdin.end()
    messages.close()
  }
}

test('ordinary name validation and generated size are bounded at compile time', () => {
  for (const text of ['', ' ', 'x\ny', 'a,b', 'a"; input("x', 'https://example.test', 'a 123-456', '123', 'a'.repeat(49), hint]) {
    assert.throws(() => storeCommand('storeFill', text), /应用名称/)
  }
  assert.throws(() => storeCommand('unknown', 'hello'))
  assert.ok(Buffer.byteLength(locate + named('填写', storeCommand('storeFill', '图'.repeat(48)))) < 10240)
})

test('focus and fill handle a placeholder and SDK v1 without a focused flag', async () => {
  const state = await run(locate + fill, [
    [button(hint)], [editor()], [editor()], [editor()], [editor()], [editor('Google Maps')],
  ])
  assert.deepEqual(state, {
    op: 'result', value: true, commits: ['定位', '填写'], writes: [
      ['tap', 'android.widget.Button'], ['tap', 'android.widget.EditText'],
      ['tap', 'android.widget.EditText'], ['input', 'Google Maps'],
    ],
  })
})

test('fill alone uses a focused Chinese search box and verifies the exact name', async () => {
  const field = editor('', { focused: true, content_desc: '搜索应用和游戏' })
  const result = await run(named('填写', storeCommand('storeFill', '  地图  ')), [[field], [{ ...field, text: '地图' }]])
  assert.equal(result.op, 'result')
  assert.deepEqual(result.writes, [['input', '地图']])
})

test('a retry never appends or clears text, even when focus was already committed', async () => {
  const same = await run(locate + fill, [[editor('Google Maps')], [editor('Google Maps')]])
  assert.equal(same.op, 'result')
  assert.deepEqual(same.writes, [])
  const changed = await run(locate + fill, [[editor('other')]], ['定位'])
  assert.equal(changed.op, 'failure')
  assert.match(changed.value, /已有其他内容/)
  assert.deepEqual(changed.writes, [])
})

test('ambiguous, blocked or unrelated windows never trigger a click', async () => {
  for (const page of [
    [button('Sign in'), editor()], [button('接受'), editor()], [button('Install')],
    [button(hint), button(hint)], [editor(), editor()], [editor('', { package: 'other' })],
    [editor('', { content_desc: '' })], [editor('', { enabled: false })],
  ]) {
    const result = await run(locate, [page])
    assert.equal(result.op, 'failure')
    assert.deepEqual(result.writes, [])
  }
})

test('fill validates the current page, focus and read-back without submitting or retrying', async () => {
  for (const page of [[button(hint)], [button('Agree'), editor()]]) {
    const result = await run(fill, [page])
    assert.equal(result.op, 'failure')
    assert.deepEqual(result.writes, [])
  }
  const lost = await run(fill, [[editor()], [editor('', { focused: false })]])
  assert.equal(lost.op, 'failure')
  assert.match(lost.value, /焦点/)
  assert.deepEqual(lost.writes, [['tap', 'android.widget.EditText']])
  const mismatch = await run(fill, [[editor('', { focused: true })], [editor('partial')]])
  assert.equal(mismatch.op, 'failure')
  assert.match(mismatch.value, /未能确认/)
  assert.deepEqual(mismatch.writes, [['input', 'Google Maps']])
  assert.deepEqual(mismatch.commits, [])
})
