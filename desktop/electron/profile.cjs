'use strict'
const fs = require('node:fs')
const path = require('node:path')

const storeName = 'kiloray-store.json'
function entries(directory) {
  try { return fs.readdirSync(directory, { withFileTypes: true }) }
  catch (error) {
    if (error.code !== 'ENOENT') throw error
    return []
  }
}

// Early builds used <package>-desktop-store.json. Keep the Chromium directory
// intact so encrypted pairings, workflows and Local Storage share the same profile.
function locateProfile(current, appData) {
  const defaults = { directory: current, file: path.join(current, storeName) }
  if (fs.existsSync(defaults.file)) return defaults

  function previous(directory, basename) {
    const legacy = path.join(directory, basename)
    const file = path.join(directory, storeName)
    const candidate = fs.existsSync(file) ? file : legacy
    if (!fs.lstatSync(candidate, { throwIfNoEntry: false })?.isFile()) return
    const saved = JSON.parse(fs.readFileSync(candidate, 'utf8'))
    if (!Array.isArray(saved?.hosts) || !Array.isArray(saved.groups) || !saved.deviceGroups ||
        !Array.isArray(saved.proxies) || !Array.isArray(saved.backups) || !saved.settings) return
    const label = basename.replace(/-desktop-store\.json$/, '').split('-')
      .map(word => word[0].toUpperCase() + word.slice(1)).join(' ')
    return { directory, file, legacy, localName: '本机 ' + label }
  }

  const candidates = entries(current)
    .filter(entry => entry.isFile() && /^[a-z]+-[a-z]+-desktop-store\.json$/.test(entry.name))
    .map(entry => previous(current, entry.name)).filter(Boolean)
  if (!candidates.length && appData) {
    for (const entry of entries(appData)) {
      if (!entry.isDirectory() || !/^[a-z]+-[a-z]+-desktop$/.test(entry.name)) continue
      const directory = path.join(appData, entry.name)
      if (directory === current) continue
      const existing = previous(directory, entry.name + '-store.json')
      if (existing) candidates.push(existing)
    }
  }
  if (candidates.length > 1) throw Error('检测到多个旧配置，请用 --user-data-dir 指定要使用的目录')
  return candidates[0] || defaults
}

module.exports = { locateProfile }
