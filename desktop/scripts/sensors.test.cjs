const test = require('node:test')
const assert = require('node:assert/strict')
const ts = require('typescript')
const fs = require('node:fs')
const path = require('node:path')
const source = fs.readFileSync(path.join(__dirname, '../src/sensors.ts'), 'utf8')
const api = {}
new Function('exports', ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
} }).outputText)(api)

test('HAL sensor inputs use the device dimensions and reject missing values', () => {
  for (const [count, types] of [[1,[5,6,8,12,13,19,36]], [3,[1,2,3,4,9,10,11,15,20]], [6,[14,16]]]) {
    for (const type of types) {
      const sensor = { type, maximum_range: 100 }
      assert.equal(api.sensorFields(type).length, count)
      assert.equal(api.sensorError(sensor, Array(count).fill(0)), '')
      for (const bad of ['', NaN, Infinity, 101]) assert.ok(api.sensorError(sensor, Array(count).fill(bad)))
      assert.ok(api.sensorError(sensor, []))
    }
  }
  assert.ok(api.sensorError({type: 19}, [1.5]))
  assert.ok(api.sensorError({type: 20}, [1,1,1]))
  assert.ok(api.sensorError({type: 99}, [1]))
})
test('accept sensor float noise and computed quaternion fields, reject different readings', () => {
  assert.ok(api.matchesReading([0.1,0.2,0.3],[0.10000001,0.2,0.3,0.927,-1]))
  assert.equal(api.matchesReading([1], []), false)
  assert.equal(api.matchesReading([21], [20]), false)
})
