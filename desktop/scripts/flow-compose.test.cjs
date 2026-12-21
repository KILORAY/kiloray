const test = require('node:test')
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const moduleExports = {}
const code = fs.readFileSync(require.resolve('../src/flowCompose.ts'), 'utf8')
new Function('exports', ts.transpileModule(code, {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}
}).outputText)(moduleExports)
const {composeCommand} = moduleExports
const runner = path.resolve(__dirname, '../../server/automation-runner.cjs')
const caption = '自己的图文 📚\n第一稿'
const packages = {
  instagram: ['com.instagram.android', 'New post', 'Share'],
  facebook: ['com.facebook.katana', '创建帖子', '发帖'],
  tiktok: ['com.zhiliaoapp.musically', '发布设置', '发布']
}
const node = (text, type = 'TextView', attrs = {}, app = 'instagram') => ({
  package: packages[app][0], class_name: 'android.widget.' + type, text,
  content_desc: '', resource_id: '', enabled: true, clickable: type !== 'TextView', ...attrs
})
const create = node('创建帖子', 'Button', {resource_id: 'app:id/create_post'})
const picker = [node('相册'), node('下一步', 'Button')]
function page(text = '', app = 'instagram') {
  const [pkg, heading, send] = packages[app]
  return [
    node(heading, 'TextView', {}, app),
    node(text, 'EditText', {resource_id: pkg + ':id/caption'}, app),
    node('Public', 'Button', {resource_id: pkg + ':id/audience_selector'}, app),
    node(send, 'Button', {}, app)
  ]
}

// The real runner executes one named step. Only the device transport and
// checkpoint store are fixtures. Any unplanned RPC fails the test.
async function* rpcLines(stdout) {
  // Runner framing only splits on LF, not Unicode line separators in a caption.
  let pending = ''
  for await (const data of stdout.setEncoding('utf8')) {
    const lines = (pending + data).split('\n')
    pending = lines.pop()
    yield* lines
  }
  assert.equal(pending, '')
}

async function execute(kind, pages, value = '', app = 'instagram', seconds = 60) {
  const source = 'await step("创作", async()=>{\n' + composeCommand(kind, app, value, seconds) + ';return true})\nreturn true'
  const child = spawn(process.execPath, [runner], {timeout: 6000})
  const lines = rpcLines(child.stdout)
  const send = data => child.stdin.write(JSON.stringify(data) + '\n')
  const result = {writes: [], logs: [], taps: [], sleeps: [], reads: 0, error: '', committed: false}
  send({source, params: {}, device: {os: 'android'}})
  try {
    for await (const line of lines) {
      const {op, args} = JSON.parse(line)
      if (op === 'result' || op === 'failure') {
        if (op === 'failure') {
          result.error = args[0]
          assert.match(result.error, /[一-鿿]/)
          assert.equal(result.committed, false)
        } else {
          assert.deepEqual(args, [true])
          assert.equal(result.committed, true)
        }
        return result
      }
      let answer = true
      switch (op) {
        case 'begin': answer = {done: false}; break
        case 'commit': assert.deepEqual(args, ['创作', true]); result.committed = true; break
        case 'page': answer = pages[Math.min(result.reads++, pages.length - 1)]; break
        case 'log': result.logs.push(args[0]); break
        case 'sleep': result.sleeps.push(args[0]); break
        case 'tap': {
          const screen = pages[Math.min(result.reads - 1, pages.length - 1)]
          const matches = screen.filter(n => Object.entries(args[0]).every(([k, v]) => n[k] === v))
          assert.equal(matches.length, 1)
          const target = matches[0]
          assert.ok(target.enabled && target.clickable)
          assert.ok(target.class_name.endsWith('EditText') || target.text === '创建帖子')
          result.taps.push(target.resource_id)
          result.writes.push(['tap', target.text])
          break
        }
        case 'input': result.writes.push(['input', args[0]]); break
        default: assert.fail('unexpected RPC ' + op)
      }
      send({value: answer})
    }
    assert.fail('runner exited before a terminal message')
  } finally {
    child.stdin.end()
  }
}

test('the three core commands fit the visual plan, and malformed parameters fail at compile time', () => {
  for (const app of Object.keys(packages)) {
    const commands = [composeCommand('composeEntry', app, ''), composeCommand('composeText', app, '\u2028'.repeat(254) + '字'),
      composeCommand('composeCheck', app, '朋友')]
    assert.ok(Buffer.byteLength(commands.join('\n')) < 21000)
    assert.doesNotMatch(commands.join('\n'), /\bstep\s*\(/)
    assert.doesNotMatch(commands[2], /\b(?:tap|input)\s*\(/)
  }
  for (const app of ['__proto__', 'constructor', 'unknown', '"); home()//']) {
    assert.throws(() => composeCommand('composeEntry', app, ''), /平台/)
  }
  for (const text of [' ', '😀'.repeat(128), '\ud800', '\0']) {
    assert.throws(() => composeCommand('composeText', 'instagram', text), /文案/)
  }
  assert.throws(() => composeCommand('composeCheck', 'instagram', 'home()'), /可见范围/)
  assert.throws(() => composeCommand('unknown', 'instagram', ''), /操作/)
})

test('entry selects one explicit create action and recognizes existing composer or picker', async () => {
  const result = await execute('composeEntry', [[create], picker])
  assert.equal(result.error, '')
  assert.deepEqual(result.writes, [['tap', '创建帖子']])
  for (const screen of [picker, page()]) {
    const current = await execute('composeEntry', [screen])
    assert.equal(current.error, '')
    assert.deepEqual(current.writes, [])
  }
  const stuck = await execute('composeEntry', [[create]])
  assert.match(stuck.error, /未确认/)
  assert.deepEqual(stuck.writes, [['tap', '创建帖子']])
})

test('no ambiguous or final action is used as an entry point', async () => {
  for (const screen of [[create, create], [{...create, enabled: false}], [{...create, content_desc: 'Share'}],
    [{...create, resource_id: 'app:id/send'}], [create, node('分享', 'Button')],
    [node('发布', 'Button')], [node('Send', 'Button')], [node('Post', 'Button')], [{...create, package: 'other'}]]) {
    const result = await execute('composeEntry', [screen])
    assert.ok(result.error)
    assert.deepEqual(result.writes, [])
  }
})

test('empty captions are filled once and read back on each supported platform', async () => {
  for (const app of Object.keys(packages)) {
    const blank = page('', app), complete = page(caption, app)
    const filled = await execute('composeText', [blank, blank, complete], caption, app)
    assert.equal(filled.error, '')
    assert.equal(filled.reads, 3)
    assert.deepEqual(filled.writes, [['tap', ''], ['input', caption]])
    assert.ok(!filled.logs.join('').includes(caption))
    const again = await execute('composeText', [complete], caption, app)
    assert.equal(again.error, '')
    assert.deepEqual(again.writes, [])
  }
})

test('caption content remains literal, and an unverifiable write is not repeated', async () => {
  const text = '"); await home(); //\n`x` ${log("secret")}\u2028\\'
  const result = await execute('composeText', [page(), page(), page('different')], text)
  assert.match(result.error, /读回不一致/)
  assert.deepEqual(result.writes, [['tap', ''], ['input', text]])
  assert.ok(!JSON.stringify([result.error, result.logs]).includes('secret'))
})

test('wrong or blocked surfaces and nonempty drafts never receive a tap or input', async () => {
  const blank = page()
  for (const screen of [page('private draft'), page('', 'facebook'), blank.slice(1), blank.slice(0, -1),
    [...blank, node('登录')], [...blank, node('提示', 'Dialog')], [...blank, node('网页', 'WebView')],
    [...blank, ...Array(896).fill(node(''))], [...blank, node('Allow')], [...blank, node('私信')], [...blank, node('评论')],
    [...blank, node('other', 'TextView', {package: 'com.android.permissioncontroller'})],
    [...blank, node('', 'EditText')], [blank[0], {...blank[1], resource_id: 'app:id/comment_caption'}, ...blank.slice(2)],
    [blank[0], {...blank[1], content_desc: 'Write a comment...'}, ...blank.slice(2)]]) {
    const result = await execute('composeText', [screen], caption)
    assert.ok(result.error)
    assert.ok(!result.error.includes('private draft'))
    assert.deepEqual(result.writes, [])
  }
})

test('recheck after focus protects against changing pages and asynchronous draft restoration', async () => {
  const lost = page()
  lost[1].focused = false
  for (const screen of [page('someone else'), lost, picker, page('', 'facebook')]) {
    const result = await execute('composeText', [page(), screen], caption)
    assert.ok(result.error)
    assert.deepEqual(result.writes, [['tap', '']])
  }
  const restored = await execute('composeText', [page(), page(caption)], caption)
  assert.equal(restored.error, '')
  assert.deepEqual(restored.writes, [['tap', '']])
})

test('audience verification is read-only and returns no caption or account content', async () => {
  const content = page('private draft')
  const ambiguous = [...content, node('', 'Button', {content_desc: '受众：好友'})]
  const unknown = content.map(n => n.text === 'Public' ? {...n, resource_id: ''} : n)
  for (const [screen, scope, error] of [[content, '公开', ''], [content, '好友', '不一致'],
    [ambiguous, '公开', '无法唯一'], [unknown, '公开', '无法唯一'], [unknown, '', ''], [picker, '', '无法确认']]) {
    const result = await execute('composeCheck', [screen], scope)
    assert.deepEqual(result.writes, [])
    assert.equal(result.reads, 1)
    if (error) assert.ok(result.error.includes(error), result.error)
    else assert.equal(result.error, '')
    assert.ok(!JSON.stringify(result).includes('private draft'))
  }
})

function dual(title = '', body = '', titleId = 'post_title') {
  const draft = page(body, 'tiktok')
  draft.splice(1, 0, node(title, 'EditText', {resource_id: 'post:id/' + titleId}, 'tiktok'))
  return draft
}

test('TikTok title and body are separate actions and the five commands fit one plan', async () => {
  const command = (kind, value) => composeCommand(kind, 'tiktok', value)
  const all = [command('composeEntry', ''), command('composeWait', ''), command('composeTitle', '书'.repeat(80)),
    command('composeText', '图'.repeat(255)), command('composeCheck', '好友')]
  assert.ok(Buffer.byteLength(all.join('\n')) < 30000)
  assert.equal(moduleExports.profiles.tiktok.packages[0], packages.tiktok[0])
  for (const value of ['', 'a'.repeat(81), '\r\n标题', '😃'.repeat(41)]) {
    assert.throws(() => command('composeTitle', value), /标题/)
  }
  assert.throws(() => composeCommand('composeTitle', 'instagram', 'title'), /TikTok/)
  const title = '一本书'
  const filled = await execute('composeTitle', [dual(), dual(), dual(title)], title, 'tiktok')
  assert.equal(filled.error, '')
  assert.deepEqual(filled.taps, ['post:id/post_title'])
  assert.deepEqual(filled.writes, [['tap', ''], ['input', title]])
  const text = await execute('composeText', [dual(title), dual(title), dual(title, caption)], caption, 'tiktok')
  assert.equal(text.error, '')
  assert.deepEqual(text.taps, [packages.tiktok[0] + ':id/caption'])
  assert.deepEqual(text.writes, [['tap', ''], ['input', caption]])
  const again = await execute('composeTitle', [dual(title, caption)], title, 'tiktok')
  assert.deepEqual(again.writes, [])
  assert.equal(again.error, '')
})

test('title ambiguity, unexpected focus or existing content never results in a replacement', async () => {
  for (const screen of [page('', 'tiktok'), dual('existing'), dual('', '', 'subtitle'), dual('', '', 'caption_title'),
    [...dual(), dual()[1]], dual().filter(n => !n.resource_id.endsWith('/caption'))]) {
    const result = await execute('composeTitle', [screen], '标题', 'tiktok')
    assert.ok(result.error)
    assert.deepEqual(result.writes, [])
  }
  const focus = dual()
  focus[2].focused = true
  const lost = await execute('composeTitle', [dual(), focus], '标题', 'tiktok')
  assert.match(lost.error, /焦点/)
  assert.deepEqual(lost.writes, [['tap', '']])
  const unequal = await execute('composeTitle', [dual(), dual(), dual('changed')], '标题', 'tiktok')
  assert.match(unequal.error, /标题读回/)
  assert.equal(unequal.writes.length, 2)
})

test('manual picker wait is read-only, time limited and stops on blockers', async () => {
  for (const duration of [0, 61, NaN, Infinity, '0.3']) {
    assert.throws(() => composeCommand('composeWait', 'tiktok', '', duration), /等待时间/)
  }
  const arrived = await execute('composeWait', [picker, picker, page()])
  assert.equal(arrived.error, '')
  assert.equal(arrived.reads, 3)
  assert.deepEqual(arrived.sleeps, [700, 700])
  assert.deepEqual(arrived.writes, [])
  const blocked = await execute('composeWait', [picker, [node('请先登录后继续')], page()])
  assert.match(blocked.error, /登录/)
  assert.equal(blocked.reads, 2)
  assert.deepEqual(blocked.writes, [])
  const timed = await execute('composeWait', [picker], '', 'instagram', 0.1)
  assert.match(timed.error, /超时/)
  assert.ok(timed.sleeps.reduce((sum, ms) => sum + ms, 0) <= 100)
  assert.deepEqual(timed.writes, [])
})
