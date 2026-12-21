const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { locateProfile } = require('../electron/profile.cjs')

function fixture(t) {
  const appData = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-profile-'))
  t.after(() => fs.rmSync(appData, { force: true, recursive: true }))
  const current = path.join(appData, 'KILORAY')
  const save = (directory, filename) => {
    fs.mkdirSync(directory, { recursive: true })
    const file = path.join(directory, filename)
    fs.writeFileSync(file, JSON.stringify({ hosts: [], groups: [], deviceGroups: {}, proxies: [], backups: [], settings: {} }))
    return file
  }
  return { appData, current, save }
}

test('preserves a previous Chromium profile and keeps the legacy store available on migration', t => {
  const { appData, current, save } = fixture(t)
  const previous = path.join(appData, 'sample-test-desktop')
  const file = save(previous, 'sample-test-desktop-store.json')
  const old = locateProfile(current, appData)
  assert.deepEqual(old, { directory: previous, file: path.join(previous, 'kiloray-store.json'),
    legacy: file, localName: '本机 Sample Test' })
  assert.equal(locateProfile(current).directory, current)
  save(previous, 'kiloray-store.json')
  assert.equal(locateProfile(current, appData).file, old.file)
  assert.ok(fs.existsSync(file))
  save(current, 'kiloray-store.json')
  assert.equal(locateProfile(current, appData).directory, current)
})

test('preserves a prior store under the default product directory and rejects ambiguity', t => {
  const { appData, current, save } = fixture(t)
  assert.equal(locateProfile(current, appData).directory, current)
  const file = save(current, 'sample-test-desktop-store.json')
  assert.equal(locateProfile(current, appData).legacy, file)
  save(current, 'other-test-desktop-store.json')
  assert.throws(() => locateProfile(current, appData), /多个旧配置/)
})
