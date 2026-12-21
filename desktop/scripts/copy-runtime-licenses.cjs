'use strict'

// Called before signing, with the staging app's Contents/Resources directory.
// Read only metadata and license texts. No package code or install hooks run.
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')
const root = path.resolve(__dirname, '..')
const destination = process.argv[2]
if (!destination || !fs.statSync(destination).isDirectory()) throw Error('需要指定已存在的资源目录')
const { packages } = JSON.parse(fs.readFileSync(path.join(root, 'package-lock.json'), 'utf8'))
const notice = /^(?:(?:licen[cs]e|notice|copying|copyright)(?:\.(?:txt|md))?|ThirdPartyNoticeText\.txt)$/i

function read(file) {
  const resolved = path.resolve(root, file)
  if (!fs.realpathSync(resolved).startsWith(path.join(root, 'node_modules') + path.sep) ||
      !fs.lstatSync(resolved).isFile()) throw Error('依赖路径异常 ' + file)
  const bytes = fs.readFileSync(resolved)
  if (!bytes.length || bytes.includes(0)) throw Error('缺少有效的许可文本 ' + file)
  return bytes
}

// The npm tarball of @vue/devtools-api 6.6.4 omits LICENSE. Its upstream
// https://github.com/vuejs/devtools-v6/blob/v6.6.4/LICENSE is byte-identical
// to the installed Vue MIT text with the devtools copyright line.
function devtoolsNotice() {
  const text = read('node_modules/vue/LICENSE').toString('utf8')
    .replace(/^Copyright.*$/m, 'Copyright (c) 2014-present Evan You')
  if (createHash('sha256').update(text).digest('hex') !==
      '050bbca6960784db52ff387271bf2ecc5cbed7cf8581b415d528a6ecb6585015') {
    throw Error('请核对 @vue/devtools-api 6.6.4 的许可内容')
  }
  return text
}

const notices = []
for (const [dir, locked] of Object.entries(packages)) {
  if (!dir || locked.dev) continue
  const base = path.resolve(root, dir)
  if ((locked.optional || locked.devOptional) && !fs.existsSync(base)) continue
  const {name, version} = JSON.parse(read(path.join(dir, 'package.json')))
  const label = name + '@' + version
  if (version !== locked.version || !dir.endsWith('node_modules/' + name))
    throw Error('依赖版本与锁文件不符，请先运行 npm ci ' + dir)
  const files = fs.readdirSync(base).filter(file => notice.test(file)).sort()
  const section = ['=== ' + label + ' ===']
  if (name === 'mediabunny') {
    section.push('MPL-2.0 source (src/) https://registry.npmjs.org/mediabunny/-/mediabunny-' + version + '.tgz')
  }
  if (files.length) {
    for (const file of files) section.push(read(path.join(dir, file)).toString('utf8'))
  } else if (label === '@vue/devtools-api@6.6.4' && locked.license === 'MIT') {
    section.push(devtoolsNotice())
  } else {
    throw Error('缺少依赖许可文件 ' + label)
  }
  notices.push(section.join('\n'))
}

const electron = 'node_modules/electron/dist/'
if (read(electron + 'version').toString().trim() !== packages['node_modules/electron'].version)
  throw Error('Electron 版本与锁文件不符，请先运行 npm ci')
const files = {
  'LICENSE.electron.txt': read(electron + 'LICENSE'),
  'LICENSES.chromium.html': read(electron + 'LICENSES.chromium.html'),
  'LICENSES.runtime.txt': notices.join('\n\n')
}
for (const [name, data] of Object.entries(files)) {
  fs.writeFileSync(path.join(destination, name), data, {flag: 'wx', mode: 0o644})
}
