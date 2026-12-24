const test = require('node:test')
const assert = require('node:assert/strict')
const ts = require('typescript')
const path = require('node:path')
const fs = require('node:fs')
const { popupPhoneMenu, phoneMenu } = require('../electron/phone-menu.cjs')
const picker = {}
const src = fs.readFileSync(path.join(__dirname, '../src/automationPicker.ts'),'utf8')
new Function('exports',ts.transpileModule(src,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText)(picker)

test('hit test chooses the inner label even when the outer node is listed last', () => {
  const label = {bounds:[20,20,56,40],text:'应用'}
  const outer = {bounds:[0,0,480,848],text:'设置'}
  assert.equal(picker.hitNode([label,outer],30,25),label)
  assert.equal(picker.hitNode([outer,label],56,25),outer)
  assert.equal(picker.hitNode([label],1,99),undefined)
})
test('picker never generates a nonunique selector',()=>{
  const n={text:'应用',resource_id:'title'}
  const nodes=[n,{text:'应用',resource_id:'subtitle'},{text:'设置',resource_id:'title'}]
  assert.deepEqual(picker.uniqueSelector(nodes,n),n)
  assert.equal(picker.uniqueSelector([...nodes,n],n),undefined)
  assert.equal(picker.uniqueSelector([{}],{}),undefined)
})
test('native menu distinguishes a secondary click on offline and running cards',async()=>{
  assert.equal(phoneMenu(false).some(item=>item.id==='stop'),false)
  assert.equal(phoneMenu(false)[0].id,'run')
  assert.equal(phoneMenu(true)[0].id,'open')
  const menu = {buildFromTemplate:items=>({popup:({callback})=>{
    items[1].submenu[0].click()
    callback()
  }})}
  assert.equal(await popupPhoneMenu(menu,{},true),'compact')
})
test('iOS native menus only offer supported window and device actions', async () => {
  const nodes = [{ id: 'test', name: 'Test' }]
  const ids = items => items.flatMap(item => item.submenu ? ids(item.submenu) : item.id ? [item.id] : [])
  assert.deepEqual(ids(phoneMenu(false, nodes, 1, undefined, 'ios')), ['run', 'detail'])
  const menu = { buildFromTemplate(items) {
    assert.deepEqual(ids(items), ['open', 'compact', 'regular', 'fit', 'detail', 'reboot', 'stop'])
    return { popup: () => items[0].click() }
  } }
  assert.equal(await popupPhoneMenu(menu, {}, true, nodes, 1, undefined, 'ios'), 'open')
  const android = ids(phoneMenu(true, nodes, 1, undefined, 'android'))
  assert.deepEqual(android, ids(phoneMenu(true, nodes)))
  for (const action of ['apps', 'automation', 'rename', 'proxy:test']) assert.ok(android.includes(action))
})
