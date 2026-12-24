const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { createHash } = require('node:crypto')
const { createLocalInventory, registerWorkspaceInventory } = require('../electron/local-inventory.cjs')

const a = { phone: '+00 (123)-45', apiUrl: 'https://A.invalid:443/private?a=b#one', group: 'Alpha', country: 'CA' }
const b = { phone: '23456', apiUrl: 'https://b.invalid/' }
const emails = [{ email: 'one@example.invalid', group: 'Beta' }]
function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-inventory-'))
  t.after(() => fs.rmSync(dir, {recursive: true, force: true}))
  const file = path.join(dir, 'local.bin')
  // Exercise the safeStorage boundary without consulting an actual OS keychain.
  const safeStorage = {
    isEncryptionAvailable: () => true,
    getSelectedStorageBackend: () => 'gnome_libsecret',
    encryptString: text => Buffer.from(Buffer.from(text).toString('base64')),
    decryptString: bytes => Buffer.from(bytes.toString(), 'base64').toString()
  }
  const open = () => createLocalInventory({ file, safeStorage })
  return { dir, file, safeStorage, open, call: open() }
}

test('empty reads do not create files, writes use private encrypted storage and project safe fields', t => {
  const { call, open, file, safeStorage } = fixture(t)
  assert.deepEqual(call(null), { code: 200, data: { numbers: [], emails: [], numberApiVersion: 1 } })
  assert.equal(fs.existsSync(file), false)
  const initial = call({ numberImports: [a] })
  assert.equal(initial.code, 200)
  const row = initial.data.numbers[0]
  assert.ok(row.id)
  assert.deepEqual(row, {
    id: row.id, phone: '+0012345', group: 'Alpha', country: 'CA', status: 'idle',
    apiHost: 'a.invalid', apiHint: createHash('sha256').update(a.apiUrl).digest('hex').slice(0, 8)
  })
  const bytes = fs.readFileSync(file)
  if (process.platform !== 'win32') assert.equal(fs.statSync(file).mode & 0o777, 0o600)
  assert.equal(bytes.includes(a.apiUrl), false)
  assert.equal(JSON.parse(safeStorage.decryptString(bytes)).numbers[0].apiUrl, a.apiUrl)
  assert.deepEqual(open()(), initial)
})

test('normalized duplicate pairs keep the first ID, group and literal address', t => {
  const { call, safeStorage } = fixture(t)
  const duplicate = { phone: '0012345', apiUrl: 'https://a.invalid/private?a=b#two', group: 'changed' }
  const result = call({ numberImports: [a, duplicate] })
  assert.equal(result.data.numbers.length, 1)
  assert.equal(result.data.numbers[0].group, a.group)
  safeStorage.encryptString = () => { throw Error('duplicate imports need no write') }
  assert.deepEqual(call({ numberImports: [duplicate] }), result)
})

test('conflicts in either direction abort the entire batch, including earlier valid lines', t => {
  const { call, file } = fixture(t)
  assert.equal(call({numberImports: [a]}).code, 200)
  const bytes = fs.readFileSync(file)
  for (const conflict of [
    { ...a, apiUrl: 'http://other.invalid/test' },
    { phone: '99999', apiUrl: 'https://a.invalid./private?a=b' },
    { ...b, phone: '99999' }
  ]) {
    const result = call({ numberImports: [b, conflict] })
    assert.equal(result.code, 409)
    assert.match(result.msg, /^第 2 行/)
    assert.doesNotMatch(result.msg, /private|invalid|99999/)
    assert.deepEqual(fs.readFileSync(file), bytes)
  }
})

test('malformed, ambiguous and oversized inputs never modify storage', t => {
  const { call, file } = fixture(t)
  const invalid = [
    {numberImports: []}, {numberImports: Array(1)}, {emails: Array(1)}, {numbers: [a]}, {numberImports: [a], emails}, {numberRemoveId: ''},
    {emails: [{email: 'invalid'}]}, {emails: [{ email: 'one@example.invalid:extra' }]},
    {numberImports: [{ ...a, group: 'X'.repeat(1024 * 1024) }]},
    ...[null, '1234', '12+345', '1234567890123456'].map(phone => ({numberImports: [{ ...a, phone }]})),
    ...['ftp://private.invalid', 'https://@private.invalid/', 'https://name:pass@private.invalid', 'https://invalid:/',
      'https://private.invalid:0', 'https://private.invalid:99999', 'https:///private.invalid', 'https://a_b.invalid',
      'https://a.invalid/a b', 'https://private.invalid/%xy', 'https://a.invalid/\\path', 'http://[bad'].map(apiUrl => ({
      numberImports: [b, { ...a, apiUrl }]
    }))
  ]
  for (const body of invalid) {
    const result = call(body)
    assert.equal(result.code, 400)
    assert.doesNotMatch(result.msg, /private|invalid|example/)
  }
  assert.equal(fs.existsSync(file), false)
})

test('email updates and deleting one ID preserve all unrelated data', t => {
  const { call, open } = fixture(t)
  const id = call({ numberImports: [a] }).data.numbers[0].id
  const earlier = open()
  const second = call({ numberImports: [b] }).data.numbers[1]
  assert.equal(call({ emails }).code, 200)
  assert.deepEqual(earlier({ numberRemoveId: id }).data, { numberApiVersion: 1, numbers: [second], emails })
  assert.equal(call({ numberRemoveId: id }).code, 409)
  assert.deepEqual(call({ emails: [] }).data, { numberApiVersion: 1, numbers: [second], emails: [] })
})

test('refuses unavailable or plaintext storage and preserves previously encrypted data', t => {
  const { call, file, safeStorage } = fixture(t)
  safeStorage.isEncryptionAvailable = () => false
  assert.equal(call({ numberImports: [a] }).code, 503)
  assert.equal(fs.existsSync(file), false)
  safeStorage.isEncryptionAvailable = () => true
  assert.equal(call({ numberImports: [a] }).code, 200)
  const bytes = fs.readFileSync(file)
  for (const backend of ['basic_text', 'unknown']) {
    safeStorage.getSelectedStorageBackend = () => backend
    assert.equal(call().code, 503)
    assert.equal(call({ emails }).code, 503)
    assert.deepEqual(fs.readFileSync(file), bytes)
  }
})

test('damaged or incompatible files are never overwritten, even by independent edits', t => {
  const { call, file, safeStorage } = fixture(t)
  for (const invalid of ['', '{', '{}', '{"version":2,"numbers":[],"emails":[]}', '{"version":1,"numbers":[{}],"emails":[]}']) {
    const bytes = safeStorage.encryptString(invalid)
    fs.writeFileSync(file, bytes)
    assert.equal(call().code, 500)
    assert.equal(call({ emails }).code, 500)
    assert.deepEqual(fs.readFileSync(file), bytes)
  }
})

test('failed atomic replacement leaves the previous file intact and no temporary file', t => {
  const { call, file, dir } = fixture(t)
  const baseline = call({ emails })
  const rename = t.mock.method(fs, 'renameSync', () => { throw Error('private cause') })
  const result = call({ numberImports: [a] })
  rename.mock.restore()
  assert.equal(result.code, 500)
  assert.doesNotMatch(result.msg, /private/)
  assert.deepEqual(call(), baseline)
  assert.deepEqual(fs.readdirSync(dir), [path.basename(file)])
})

test('the main frame may open either resource route spelling, not an adjacent route', t => {
  const { file, safeStorage } = fixture(t)
  const url = 'file:///workspace/index.html#/resources'
  const senderFrame = { url }
  const sender = { mainFrame: senderFrame }
  const handlers = new Map()
  registerWorkspaceInventory({
    ipcMain: { handle: (key, handler) => handlers.set(key, handler) },
    getMainWindow: () => ({ isDestroyed: () => false, webContents: sender }),
    url, file, safeStorage
  })
  const list = () => handlers.get('workspace:inventory')({ senderFrame, sender })
  for (const suffix of ['', '/', '?host=previous', '/?host=previous']) {
    senderFrame.url = url + suffix
    assert.equal(list().code, 200)
  }
  for (const suffix of ['/extra', '-other', '/../../host']) {
    senderFrame.url = url + suffix
    assert.throws(list, /仅资源池/)
  }
})
