// This entry is bundled for the main process, never imported by the renderer.
// The SDK CLI can also use this exact compiler after a desktop build.
const { flowPlugin } = require('../src/flowPlugin.ts')
const { signBundle, verifyBundle, MAX_KEY } = require('../../plugin-sdk/signature.cjs')
module.exports = { flowPlugin, signBundle, verifyBundle, MAX_KEY }
