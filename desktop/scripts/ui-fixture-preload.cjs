const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('kilorayDesktop', {
  pairRemote: code => ipcRenderer.invoke('ui-test:pair', code),
  downloadLinuxInstaller: () => ipcRenderer.invoke('ui-test:installer'),
  remoteBase: ip => ip === '0123456789abcdef0123456789abcdef.kiloray.invalid' ? 'http://127.0.0.1:58208/fixture-only' : null,
  exportRemoteBackup: (ip, id) => ipcRenderer.invoke('ui-test:backup', ip, id),
  localServices: action => ipcRenderer.invoke('ui-test:local-services', action),
  pickRecipeFiles: async kind => [{ id: kind + '-test', name: { apk: 'Example.apk', wallpaper: 'Photo.jpg', overlay: 'sample.rc' }[kind], size: 800 }],
  openImageRecipe: async () => ({
    recipe: { base: 'example/base:16', android: 16, architecture: 'arm64', tag: 'kiloray/demo:v1', apps: ['editable'], overlays: [] },
    files: [{ id: 'editable', name: 'RemoveMe.apk', size: 123 }]
  }),
  exportImageRecipe: (recipe) => ipcRenderer.invoke('ui-test:recipe', recipe),
  buildImageRecipe: (recipe, host) => ipcRenderer.invoke('ui-test:build', recipe, host),
  onImageBuildProgress: (listener) => {
    const handler = (_event, stage) => listener(stage)
    ipcRenderer.on('ui-test:progress', handler)
    return () => ipcRenderer.removeListener('ui-test:progress', handler)
  },
  getStore: () => ipcRenderer.invoke('ui-test:store'),
  setStore: (data) => ipcRenderer.invoke('ui-test:persist', data),
  onPhoneFocus(cb) {
    const handler = (_event, key) => cb(key)
    ipcRenderer.on('wall:phone-focus', handler)
    return () => ipcRenderer.removeListener('wall:phone-focus', handler)
  },
  onAppCommand: (cb) => {
    const handler = (_event, command) => cb(command)
    ipcRenderer.on('app:command', handler)
    return () => ipcRenderer.removeListener('app:command', handler)
  },
  discoverHosts: async () => [],
  openPhoneWindow: async () => ({ opened: true, reused: false })
})
