// Evaluate only the checked-in, dependency-free TypeScript flow modules in Node tests.
const fs = require('node:fs')
const ts = require('typescript')
const cache = new Map()
function load(name) {
  if (!/^(?:flow[A-Z]\w*|creatorFlows|proxyPaste)$/.test(name)) throw Error('Unexpected module ' + name)
  if (cache.has(name)) return cache.get(name)
  const source = fs.readFileSync(require.resolve('../src/' + name + '.ts'), 'utf8')
  const {outputText} = ts.transpileModule(source, {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}
  })
  const exports = {}
  new Function('exports', 'require', outputText)(exports, id => load(id.replace(/^\.\//, '')))
  cache.set(name, exports)
  return exports
}
module.exports = load
