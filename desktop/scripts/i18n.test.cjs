const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const root = path.resolve(__dirname, '..')
const source = path.join(root, 'src')
const directory = path.join(source, 'i18n')
const menu = require('../electron/languages.json')

test('every desktop and native menu label has six translations with matching placeholders', () => {
  const all = new Map()
  const tokens = text => (text.match(/\{\w+\}/g) || []).sort()
  function register(key, row, file) {
    assert.ok(!all.has(key), key + ' duplicated in ' + all.get(key) + ' and ' + file)
    all.set(key, file)
    assert.equal(row.length, 6, key)
    for (const text of row) {
      assert.ok(text?.trim(), key)
      assert.deepEqual(tokens(text), tokens(key), key + ' → ' + text)
    }
  }
  for (const [key, row] of Object.entries(menu)) register(key, row, 'native menu')
  for (const name of fs.readdirSync(directory)) {
    if (name === 'index.ts' || !name.endsWith('.ts')) continue
    const code = fs.readFileSync(path.join(directory, name), 'utf8')
    const file = ts.createSourceFile(name, code, ts.ScriptTarget.Latest)
    const object = file.statements.find(ts.isExportAssignment).expression
    for (const entry of object.properties) {
      register(entry.name.text, entry.initializer.elements.map(element => element.text), name)
    }
  }
  const missing = new Set()
  for (const file of fs.readdirSync(source, { recursive: true })) {
    if (!/\.(ts|vue)$/.test(file) || file.startsWith('i18n' + path.sep)) continue
    const code = fs.readFileSync(path.join(source, file), 'utf8')
    for (const [, , key] of code.matchAll(/(?:\$|\b)t\(\s*(['"])([^'"\n]+)\1\s*[,)]/g)) {
      if (/\p{Script=Han}/u.test(key) && !all.has(key)) missing.add(key)
    }
  }
  assert.deepEqual([...missing], [])
})

test('automatic language selection, fallback and interpolation use the bundled dictionaries', async () => {
  const { createServer } = await import('vite')
  const server = await createServer({ root, configFile: false, appType: 'custom',
    server: { middlewareMode: true, watch: null, hmr: false },
    optimizeDeps: { noDiscovery: true } })
  try {
    const { detectLanguage, languages, locale, t } = await server.ssrLoadModule('/src/i18n/index.ts')
    for (const [tag] of languages) assert.equal(detectLanguage([tag]), tag)
    assert.equal(detectLanguage(['invalid!', 'de', 'zh-HK']), 'zh-TW')
    assert.equal(detectLanguage(['zh-Hant']), 'zh-TW')
    assert.equal(detectLanguage(['zh-Hans-HK']), 'zh-CN')
    assert.equal(detectLanguage(['pt-PT']), 'pt-BR')
    assert.equal(detectLanguage(['es-MX']), 'es')
    assert.equal(detectLanguage(['fr']), 'en')
    assert.equal(detectLanguage([]), 'en')
    locale.value = 'en'
    assert.equal(t('主机管理'), 'Hosts')
    assert.equal(t('custom {host}', { host: '$&{host}' }), 'custom $&{host}')
    assert.equal(t('constructor'), 'constructor')
    assert.equal(t('Unrecognized message'), 'Unrecognized message')
  } finally { await server.close() }
})
