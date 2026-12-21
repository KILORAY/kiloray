const test = require('node:test')
const assert = require('node:assert/strict')
const {execFileSync} = require('node:child_process')
const path = require('node:path')
const load = require('./load-flow.cjs')
const {buildCreatorFlow, creatorTemplates} = load('creatorFlows')
const {compile, creatorKinds, flatten} = load('flowPlan')

const packages = {
  'tiktok-album': 'com.zhiliaoapp.musically',
  'instagram-post': 'com.instagram.android',
  'facebook-post': 'com.facebook.katana',
  'post-check': 'com.instagram.android',
  'play-search': 'com.android.vending'
}
const title = '灯光与街巷'
const caption = '试拍第一张 📷\n朋友的展览'
const query = '地图'

// Run the real disk-backed queue, QuickJS worker, SDK, selectors and Android
// coordinate conversion. Only page snapshots and guest I/O are fixtures.
// A click on any final button, including Next in the picker, is a test failure.
const fixture = String.raw`
import json, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from tests.test_automation import A, Devices
from automation import Automation
from automation_device import Device

request = json.load(sys.stdin)
pkg, scenario = request['package'], request['scenario']
store = pkg == 'com.android.vending'
has_title = pkg == 'com.zhiliaoapp.musically'
heading, publish = {
    'com.zhiliaoapp.musically': ('发布设置', '发布'),
    'com.instagram.android': ('New post', 'Share'),
    'com.facebook.katana': ('创建帖子', '发帖'),
}.get(pkg, ('', ''))

def node(y, text, role='TextView', resource='', **extra):
    return dict(package=pkg, class_name='android.widget.' + role,
                text=text, content_desc='', resource_id=pkg + ':id/' + resource if resource else '',
                bounds=[10, y - 12, 70, y + 12], enabled=True, clickable=role != 'TextView') | extra

class Android(Devices):
    stage = 'closed'
    picker_reads = 0
    focus = None

    def target(self, identity):
        return dict(super().target(identity), width=480, height=848)

    def page(self):
        if scenario == 'permission':
            return [node(30, '允许', 'Button', package='com.android.permissioncontroller')]
        if scenario == 'terms':
            return [node(40, '服务条款'), node(60, '接受', 'Button')]
        if scenario == 'login':
            return [node(50, '登录', 'Button'), node(90, '创建帖子', 'Button')]
        if self.stage == 'search':
            return [node(120, '搜索应用和游戏', 'Button')]
        if self.stage == 'query':
            return [node(160, self.values['query'], 'EditText', 'search_src_text', content_desc='搜索应用和游戏')]
        if self.stage == 'home':
            return [node(90, '创建帖子', 'Button', 'create_post')]
        if self.stage == 'picker':
            self.picker_reads += 1
            if self.picker_reads <= 2:
                return [node(100, '相册'), node(700, '下一步', 'Button')]
            # The user has now picked an image. No SDK action selected it.
            self.stage = 'draft'
        assert self.stage == 'draft'
        rows = [node(50, heading), node(240, self.values['caption'], 'EditText', 'caption'),
                node(500, 'Public', 'Button', 'audience_selector'), node(720, publish, 'Button')]
        if has_title:
            rows.append(node(150, self.values['title'], 'EditText', 'post_title'))
        return rows

    def v2(self, identity, op, body, query):
        self.changes.append([op, body])
        if op == 'activity/start':
            assert body == dict(package_name=pkg)
            self.stage = 'search' if store else 'home'
        elif op == 'input/click':
            y = body['y']
            assert body['x'] == 40
            if self.stage == 'home' and y == 90:
                self.stage = 'picker'
            elif self.stage == 'search' and y == 120:
                self.stage = 'query'
            elif self.stage == 'query' and y == 160:
                self.focus = 'query'
            elif self.stage == 'draft' and y in (150, 240):
                self.focus = 'title' if y == 150 else 'caption'
            else:
                raise AssertionError('Unexpected click')
        elif op == 'input/text':
            assert self.focus and not self.values[self.focus] and set(body) == {'text'}
            self.values[self.focus] = body['text']
        else:
            raise AssertionError('Unexpected device operation')
        return True

def read_page(device):
    device.reads += 1
    return device.api.page()

with tempfile.TemporaryDirectory() as tmp, patch.object(Device, 'page', read_page):
    api = Android(Path(tmp))
    api.values = dict(title='', caption='other draft' if scenario == 'existing' else '', query='')
    if scenario == 'opened':
        api.stage = 'draft'
        api.values['caption'] = 'existing text'
    queue = Automation(api, launch=False)
    try:
        key = 'creator-run-test'
        queue.request(dict(op='run', id=key, name='创作流程验证', devices=[A], source=request['source']))
        batch = queue.batches[key]
        job = batch['jobs'][0]
        queue.active[A] = key
        job['status'] = 'running'
        queue.execute(batch, job)
        print(json.dumps(dict(status=job['status'], message=job['message'], logs=job['logs'],
                              reads=job['reads'], dirty=job['dirty'], changes=api.changes,
                              picker=api.picker_reads, values=api.values)))
    finally:
        queue.db.close()
`

function run(id, fields, scenario = 'standard') {
  const source = compile(buildCreatorFlow(id, fields))
  assert.ok(Buffer.byteLength(source) <= 32768)
  return JSON.parse(execFileSync('python3', ['-B', '-c', fixture], {
    cwd: path.resolve(__dirname, '../..'), encoding: 'utf8', timeout: 18000,
    input: JSON.stringify({source, package: packages[id], scenario})
  }))
}

const open = id => ['activity/start', {package_name: packages[id]}]
const click = y => ['input/click', {x: 40, y}]
const fill = text => ['input/text', {text}]

test('all creator templates fit the Android SDK source budget and exclude iOS', () => {
  assert.deepEqual(new Set(creatorTemplates.map(t => t.id)), new Set(Object.keys(packages)))
  const kinds = new Set()
  for (const id of Object.keys(packages)) {
    const fields = id === 'play-search' ? {name: '图'.repeat(48)} :
      id === 'post-check' ? {app: 'Instagram', audience: '好友'} : {
      ...(id === 'tiktok-album' ? {title: '灯'.repeat(80)} : {}), caption: '夜'.repeat(255), audience: '公开'
    }
    const plan = buildCreatorFlow(id, fields)
    for (const node of flatten(plan.steps)) if (creatorKinds.includes(node.kind)) kinds.add(node.kind)
    const source = compile(plan)
    assert.ok(Buffer.byteLength(source) <= 32768)
    assert.throws(() => compile({...plan, targets: [{key: 'host:IOS' + 'A'.repeat(20)}]}), /仅支持 Android/)
  }
  assert.deepEqual(kinds, new Set(creatorKinds))
})

test('album flow waits for manual selection, verifies both fields and never publishes', () => {
  const id = 'tiktok-album'
  const result = run(id, {title, caption, audience: '公开'})
  assert.equal(result.status, 'done', result.message)
  assert.equal(result.dirty, false)
  assert.ok(result.picker >= 3 && result.reads > result.picker)
  assert.deepEqual(result.values, {title, caption, query: ''})
  assert.deepEqual(result.changes, [open(id), click(90), click(150), fill(title), click(240), fill(caption)])
  assert.ok(result.logs.some(line => line.includes('可见范围与预期一致')))
  assert.ok(!result.logs.join('').includes(title) && !result.logs.join('').includes(caption))
})

test('an existing caption is preserved and login screens require human intervention', () => {
  const id = 'instagram-post'
  const existing = run(id, {caption, audience: '公开'}, 'existing')
  assert.equal(existing.status, 'failed')
  assert.match(existing.message, /已有其他内容/)
  assert.equal(existing.values.caption, 'other draft')
  assert.deepEqual(existing.changes, [open(id), click(90)])
  const blocked = run('facebook-post', {caption, audience: '公开'}, 'login')
  assert.deepEqual(blocked.changes, [open('facebook-post')])
  assert.match([blocked.message, ...blocked.logs].join(' '), /登录/)
})

test('the store workflow fills and rereads one query without submitting a search', () => {
  const id = 'play-search'
  const result = run(id, {name: query})
  assert.equal(result.status, 'done', result.message)
  assert.equal(result.dirty, false)
  assert.equal(result.values.query, query)
  assert.deepEqual(result.changes, [open(id), click(120), click(160), click(160), fill(query)])
})

test('the standalone check only reads the active composer and holds on a mismatched audience', () => {
  for (const audience of ['公开', '好友', '']) {
    const result = run('post-check', {app: 'Instagram', audience}, 'opened')
    assert.deepEqual(result.changes, [])
    assert.equal(result.status, audience === '好友' ? 'failed' : 'done')
    if (audience === '好友') assert.match(result.message, /可见范围与预期不一致/)
    assert.ok(result.reads >= 1)
    assert.equal(result.dirty, false)
    assert.ok(!result.logs.join('').includes('existing text'))
  }
})

test('system permissions and store terms require manual action and stop before a tap', () => {
  for (const [id, fields, scenario, message] of [
    ['tiktok-album', {caption}, 'permission', /系统权限/],
    ['play-search', {name: query}, 'terms', /条款/]
  ]) {
    const result = run(id, fields, scenario)
    assert.deepEqual(result.changes, [open(id)])
    assert.match(result.logs.join(' '), message)
    assert.equal(result.dirty, false)
  }
})
