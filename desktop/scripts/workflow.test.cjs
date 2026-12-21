const assert = require('node:assert/strict')
const test = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')
const source = fs.readFileSync(path.join(__dirname, '../src/workflow.ts'), 'utf8')
const library = {}
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
new Function('exports', compiled.outputText)(library)
const { appendStep, example, fromSeconds, makeAction, pixelAt, renameStep, validateStep, visualWorkflow } = library
const roundTrip = doc => visualWorkflow(JSON.stringify(doc))

test('Templates and grouped actions remain valid on a small portrait display', () => {
  for (const key of ['', 'settings_shot', 'click_input', 'clipboard_check']) {
    const doc = example(key, 320, 480)
    assert.deepEqual(roundTrip(doc), doc)
    for (const id of doc.flow) validateStep(doc.steps[id])
  }
  const grouped = example('click_input', 320, 480)
  assert.equal(grouped.steps.tap_box.actions.length, 2)
  assert.deepEqual(grouped.steps.tap_box.actions[0].params, { x: 160, y: 240 })
})
test('Step numbering does not silently overwrite following steps after a deletion', () => {
  const doc = example('blank')
  appendStep(doc, makeAction('base/sleep'))
  appendStep(doc, makeAction('screenshot/data_url'))
  delete doc.steps.step_1
  doc.flow.shift()
  appendStep(doc, makeAction('input/text'))
  assert.deepEqual(doc.flow, ['step_2', 'step_1'])
  assert.equal(doc.steps.step_2.actions[0].path, 'screenshot/data_url')
  assert.throws(() => renameStep(doc, 'step_1', 'step_2'))
  assert.throws(() => renameStep(doc, 'step_1', '__proto__'))
  renameStep(doc, 'step_1', 'next')
  assert.deepEqual(doc.flow, ['step_2', 'next'])
})
test('Advanced fields survive edits and unsupported structures stay in JSON', () => {
  const doc = example('blank')
  appendStep(doc, makeAction('accessibility/node'))
  const step = doc.steps.step_1
  step.loop = { max_count: 4, interval: 800 }
  step.actions[0].params.selector = { text: '设置', index: 0 }
  doc.exception_handlers = [{ selector: { text: '取消' } }]
  assert.deepEqual(roundTrip(doc), doc)
  step.actions[0].params.action = 'find'
  assert.equal(roundTrip(doc).steps.step_1.actions[0].params.action, undefined)
  step.actions.push({ path: 'custom/action', params: {} })
  assert.throws(() => roundTrip(doc))
  step.actions.pop()
  doc.flow.push('step_1')
  assert.throws(() => roundTrip(doc))
})
test('Seconds and coordinates map to exact bounded host values', () => {
  assert.equal(fromSeconds('0.499'), 499)
  assert.equal(fromSeconds('1.001'), 1001)
  assert.equal(fromSeconds(''), '')
  const step = { actions: [makeAction('base/sleep')] }
  step.actions[0].params.duration = fromSeconds('60')
  validateStep(step)
  step.actions[0].params.duration = fromSeconds('60.01')
  assert.throws(() => validateStep(step))
  assert.equal(pixelAt(0.5, 854), 427)
  assert.equal(pixelAt(1, 480), 479)
  assert.equal(pixelAt(-0.1, 480), 0)
})
test('Swipe direction presets use the selected resolution', () => {
  assert.deepEqual(library.swipePoints('up', 360, 640), { start_x: 180, start_y: 480, end_x: 180, end_y: 160 })
  assert.deepEqual(library.swipePoints('right', 640, 360), { start_x: 160, start_y: 180, end_x: 480, end_y: 180 })
})
