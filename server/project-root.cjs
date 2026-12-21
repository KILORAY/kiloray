'use strict'
// The Linux installer flattens the server directory into the release root.
const {existsSync} = require('node:fs')
const {join, dirname} = require('node:path')
module.exports = existsSync(join(__dirname, 'KILORAY-RELEASE')) ? __dirname : dirname(__dirname)
