const { contextBridge, ipcRenderer, webFrame } = require('electron')

// Native window buttons keep their size and position when the page zoom changes.
if (process.platform === 'darwin' && !location.hash.startsWith('#/phone')) {
  window.addEventListener('DOMContentLoaded', () => {
    const root = document.documentElement
    root.classList.add('macos')
    const syncPoint = () => root.style.setProperty('--mac-point', `${1 / webFrame.getZoomFactor()}px`)
    syncPoint()
    window.addEventListener('resize', syncPoint)
  }, { once: true })
}

contextBridge.exposeInMainWorld('kilorayDesktop', {
  market: (action, payload) => ipcRenderer.invoke('market:desktop', action, payload),
  pairRemote: (code, discovered) => ipcRenderer.invoke('remote:pair', code, discovered),
  downloadLinuxInstaller: () => ipcRenderer.invoke('remote:installer'),
  remoteBase: ip => ipcRenderer.sendSync('remote:base', ip),
  exportRemoteBackup: (ip, dbId) => ipcRenderer.invoke('remote:backup', ip, dbId),
  localServices: action => ipcRenderer.invoke('services:local', action),
  readLocalClipboard: () => ipcRenderer.invoke('phone:clipboard-read'),
  writeLocalClipboard: text => ipcRenderer.invoke('phone:clipboard-write', text),
  onPhoneFocus: (cb) => {
    const handler = (_ev, key) => cb(key)
    ipcRenderer.on('wall:phone-focus', handler)
    return () => ipcRenderer.removeListener('wall:phone-focus', handler)
  },
  setMenuLanguage: code => ipcRenderer.send('app:language', code),
  onAppCommand: (cb) => {
    const handler = (_ev, command) => cb(command)
    ipcRenderer.on('app:command', handler)
    return () => ipcRenderer.removeListener('app:command', handler)
  },
  exportWorkflowPlugin: (request, mode) => ipcRenderer.invoke('workflow:export-plugin', request, mode),
  pickRecipeFiles: (kind) => ipcRenderer.invoke('image:pick-recipe-files', kind),
  openImageRecipe: mode => ipcRenderer.invoke('image:open-recipe', mode),
  exportImageRecipe: (recipe) => ipcRenderer.invoke('image:export-recipe', recipe),
  buildImageRecipe: (recipe, host) => ipcRenderer.invoke('image:build-recipe', { recipe, host }),
  onImageBuildProgress: (callback) => {
    const handler = (_event, stage) => callback(stage)
    ipcRenderer.on('image:build-progress', handler)
    return () => ipcRenderer.removeListener('image:build-progress', handler)
  },
  workspaceInventory: change => ipcRenderer.invoke('workspace:inventory', change),
  getStore: () => ipcRenderer.invoke('store:get'),
  setStore: (next) => ipcRenderer.invoke('store:set', next),
  discoverHosts: (timeoutMs, secureOnly) => ipcRenderer.invoke('host:discover', timeoutMs, secureOnly),
  phoneMenu: (running, proxyCount, osType) => ipcRenderer.invoke('phone:menu', running, proxyCount, osType),
  openPhoneWindow: (opts) => ipcRenderer.invoke('phone:open', opts),
  fitPhoneWindow: (layout) => ipcRenderer.send('phone:fit', layout),
  setAlwaysOnTop: (flag) => ipcRenderer.invoke('phone:setAlwaysOnTop', flag),
  broadcastControl: (targets, packet) => ipcRenderer.invoke('phone:broadcastControl', { targets, packet }),
  onSyncControl: (cb) => {
    const handler = (_ev, packet) => cb(packet)
    ipcRenderer.on('phone:syncControl', handler)
    return () => ipcRenderer.removeListener('phone:syncControl', handler)
  },
  onSetSyncTargets: (cb) => {
    const handler = (_ev, targets) => cb(targets)
    ipcRenderer.on('phone:setSyncTargets', handler)
    ipcRenderer.send('phone:syncReady')
    return () => ipcRenderer.removeListener('phone:setSyncTargets', handler)
  },
  onSetSyncFollowers: (cb) => {
    const handler = (_ev, followers) => cb(followers)
    ipcRenderer.on('phone:setSyncFollowers', handler)
    ipcRenderer.send('phone:syncReady')
    return () => ipcRenderer.removeListener('phone:setSyncFollowers', handler)
  },
  pickFile: (opts) => ipcRenderer.invoke('dialog:pickFile', opts),
  readFileBase64: (filePath) => ipcRenderer.invoke('fs:readBase64', filePath),
  saveBuffer: (defaultName, base64) => ipcRenderer.invoke('dialog:saveBuffer', { defaultName, base64 }),
  openExternal: (url) => ipcRenderer.invoke('shell:openExternal', url),
  probeTcp: (host, port, timeoutMs) => ipcRenderer.invoke('proxy:probeTcp', { host, port, timeoutMs })
})
