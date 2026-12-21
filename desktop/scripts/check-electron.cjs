// The Electron dependency may exit successfully with only a partially extracted dist/.
if (!process.env.ELECTRON_SKIP_BINARY_DOWNLOAD) {
  const fs = require('node:fs')
  try {
    const binary = require('electron')
    if (!fs.statSync(binary).isFile()) throw new Error('Missing Electron executable')
    fs.accessSync(binary, process.platform === 'win32' ? fs.constants.F_OK : fs.constants.X_OK)
  } catch (error) {
    console.error('Electron installation incomplete. Use Node.js 22 or 24, then rerun npm --prefix desktop ci from the repository root.')
    console.error(error.message)
    process.exitCode = 1
  }
}
