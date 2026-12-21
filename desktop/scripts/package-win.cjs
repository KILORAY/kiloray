#!/usr/bin/env node
// Assemble an unsigned Windows x64 NSIS installer for KILORAY using local cached Electron and NSIS toolchains.
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { createHash } = require('node:crypto')
const { execFileSync } = require('node:child_process')

const DESKTOP_ROOT = path.resolve(__dirname, '..')

// Optional packaging tools. Install them in desktop after npm ci.
// npm install --no-save --package-lock=false electron-builder@25.1.8 resedit@1.7.2 @electron/asar@3.4.1 @electron/fuses@2.1.3
function loadTool(name) {
  try {
    return require(name)
  } catch (error) {
    if (error.code !== 'MODULE_NOT_FOUND') throw error
    throw Error('Windows 打包工具缺失，请在 desktop 目录运行 npm install --no-save --package-lock=false ' +
      'electron-builder@25.1.8 resedit@1.7.2 @electron/asar@3.4.1 @electron/fuses@2.1.3', { cause: error })
  }
}

function sha256File(filePath) {
  const hash = createHash('sha256')
  hash.update(fs.readFileSync(filePath))
  return hash.digest('hex')
}

function findCachedElectronWinZip(electronVersion) {
  const cacheBase = path.join(os.homedir(), 'Library', 'Caches', 'electron')
  const expectedName = `electron-v${electronVersion}-win32-x64.zip`
  if (fs.existsSync(cacheBase)) {
    for (const entry of fs.readdirSync(cacheBase, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue
      const candidate = path.join(cacheBase, entry.name, expectedName)
      if (fs.existsSync(candidate)) return candidate
    }
  }
  return null
}

function createIcoFromPng(pngPath, outIcoPath, tempDir) {
  const sizes = [16, 24, 32, 48, 64, 128, 256]
  const pngBuffers = sizes.map((size) => {
    const resized = path.join(tempDir, `icon-${size}.png`)
    execFileSync('sips', ['-z', String(size), String(size), pngPath, '--out', resized], {
      stdio: 'ignore'
    })
    return { size, data: fs.readFileSync(resized) }
  })

  const header = Buffer.alloc(6)
  header.writeUInt16LE(0, 0) // reserved
  header.writeUInt16LE(1, 2) // type: ICO
  header.writeUInt16LE(pngBuffers.length, 4)

  const dirEntries = []
  let offset = 6 + pngBuffers.length * 16
  for (const { size, data } of pngBuffers) {
    const entry = Buffer.alloc(16)
    entry.writeUInt8(size === 256 ? 0 : size, 0) // width (0 = 256)
    entry.writeUInt8(size === 256 ? 0 : size, 1) // height (0 = 256)
    entry.writeUInt8(0, 2) // color count
    entry.writeUInt8(0, 3) // reserved
    entry.writeUInt16LE(1, 4) // color planes
    entry.writeUInt16LE(32, 6) // bits per pixel
    entry.writeUInt32LE(data.length, 8) // bytes in resource
    entry.writeUInt32LE(offset, 12) // offset
    dirEntries.push(entry)
    offset += data.length
  }

  fs.writeFileSync(
    outIcoPath,
    Buffer.concat([header, ...dirEntries, ...pngBuffers.map((item) => item.data)])
  )
}

function updateWindowsResources(binary, options, resedit) {
  const match = /^(\d+)\.(\d+)\.(\d+)(?:-[A-Za-z0-9.-]+)?$/.exec(options.version)
  if (!match) throw Error(`Invalid Windows version: ${options.version}`)
  const numbers = match.slice(1).map(Number)
  const executable = resedit.NtExecutable.from(fs.readFileSync(binary))
  const resources = resedit.NtExecutableResource.from(executable)
  const versions = resedit.Resource.VersionInfo.fromEntries(resources.entries)
  if (!versions.length) versions.push(resedit.Resource.VersionInfo.createEmpty())
  for (const version of versions) {
    version.setFileVersion(...numbers, 0, 1033)
    version.setProductVersion(...numbers, 0, 1033)
    const languages = version.getAllLanguagesForStringValues()
    for (const language of languages.length ? languages : [{ lang: 1033, codepage: 1200 }]) {
      version.setStringValues(language, {
        FileVersion: options.version,
        ProductVersion: options.version,
        FileDescription: options.description || options.productName,
        ProductName: options.productName,
        CompanyName: options.companyName || 'KILORAY',
        LegalCopyright: options.copyright || 'KILORAY',
        InternalName: options.executableName,
        OriginalFilename: `${options.executableName}.exe`
      })
    }
    version.outputToResourceEntries(resources.entries)
  }
  if (options.icon && fs.existsSync(options.icon)) {
    const icon = resedit.Data.IconFile.from(fs.readFileSync(options.icon))
    if (icon.icons.length) {
      const groups = resedit.Resource.IconGroupEntry.fromEntries(resources.entries)
      const targets = groups.length ? groups : [{ id: 1, lang: 1033 }]
      for (const group of targets) {
        resedit.Resource.IconGroupEntry.replaceIconsForResource(
          resources.entries,
          group.id,
          group.lang,
          icon.icons.map((item) => item.data)
        )
      }
    }
  }
  resources.outputResource(executable)
  fs.writeFileSync(binary, Buffer.from(executable.generate()))
}

async function writeWindowsAsarIntegrity(binary, resourcesDir, asar, resedit) {
  const archives = fs.readdirSync(resourcesDir).filter((name) => name.endsWith('.asar')).sort()
  const integrity = archives.map((name) => ({
    file: path.win32.join('resources', name),
    alg: 'sha256',
    value: createHash('sha256')
      .update(asar.getRawHeader(path.join(resourcesDir, name)).headerString)
      .digest('hex')
  }))
  const executable = resedit.NtExecutable.from(fs.readFileSync(binary))
  const resource = resedit.NtExecutableResource.from(executable)
  const existing = resource.entries.find(
    (entry) =>
      String(entry.type).toUpperCase() === 'INTEGRITY' &&
      String(entry.id).toUpperCase() === 'ELECTRONASAR'
  )
  resource.entries = resource.entries.filter(
    (entry) =>
      String(entry.type).toUpperCase() !== 'INTEGRITY' ||
      String(entry.id).toUpperCase() !== 'ELECTRONASAR'
  )
  resource.entries.push({
    type: 'INTEGRITY',
    id: 'ELECTRONASAR',
    lang: existing?.lang ?? 1033,
    codepage: existing?.codepage ?? 1200,
    bin: Buffer.from(JSON.stringify(integrity))
  })
  resource.outputResource(executable)
  fs.writeFileSync(binary, Buffer.from(executable.generate()))
}

async function main() {
  const pkg = JSON.parse(fs.readFileSync(path.join(DESKTOP_ROOT, 'package.json'), 'utf8'))
  const electronPkg = JSON.parse(
    fs.readFileSync(path.join(DESKTOP_ROOT, 'node_modules/electron/package.json'), 'utf8')
  )
  const electronVersion = electronPkg.version
  const electronZip = findCachedElectronWinZip(electronVersion)
  if (!electronZip) {
    throw Error(
      `Cached Windows Electron zip not found for v${electronVersion}. Expected electron-v${electronVersion}-win32-x64.zip in ~/Library/Caches/electron.`
    )
  }

  const distDir = path.join(DESKTOP_ROOT, 'dist')
  if (!fs.existsSync(path.join(distDir, 'index.html'))) {
    throw Error('dist/index.html not found. Run `npm run build` first.')
  }

  const { build, Platform, Arch } = loadTool('electron-builder')
  const resedit = loadTool('resedit')
  const asar = loadTool('@electron/asar')
  const { flipFuses, FuseVersion, FuseV1Options } = loadTool('@electron/fuses')

  const stage = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-win-build-'))
  const keepStage = process.argv.includes('--keep-stage')
  try {
    const iconDir = path.join(stage, 'build')
    fs.mkdirSync(iconDir, { recursive: true })
    const icoPath = path.join(iconDir, 'kiloray.ico')
    createIcoFromPng(
      path.join(DESKTOP_ROOT, 'public/brand/kiloray-icon.png'),
      icoPath,
      iconDir
    )

    const stagePkg = {
      name: pkg.name,
      productName: pkg.productName || 'KILORAY',
      version: pkg.version,
      description: pkg.description || 'KILORAY',
      author: 'KILORAY',
      main: pkg.main
    }
    fs.writeFileSync(path.join(stage, 'package.json'), `${JSON.stringify(stagePkg, null, 2)}\n`)
    fs.cpSync(distDir, path.join(stage, 'dist'), { recursive: true })
    fs.cpSync(path.join(DESKTOP_ROOT, 'electron'), path.join(stage, 'electron'), { recursive: true })

    fs.copyFileSync(path.join(DESKTOP_ROOT, '../resources/redroid-images.json'), path.join(stage, 'electron/redroid-images.json'))
    const extraResources = ['LICENSE', 'NOTICE', 'THIRD_PARTY.md'].map(
      name => ({ from: path.join(DESKTOP_ROOT, '..', name), to: name })
    )
    // Electron already ships its own notices alongside the Windows executable.
    execFileSync(process.execPath, [path.join(__dirname, 'copy-runtime-licenses.cjs'), iconDir])
    extraResources.push({ from: path.join(iconDir, 'LICENSES.runtime.txt'), to: 'LICENSES.runtime.txt' })
    const linuxInstaller = path.join(DESKTOP_ROOT, 'artifacts/linux/kiloray-linux.run')
    if (fs.existsSync(linuxInstaller)) {
      extraResources.push({ from: linuxInstaller, to: 'kiloray-linux.run' })
    }

    const stageOut = path.join(stage, 'out')
    const config = {
      appId: 'app.kiloray.desktop',
      productName: 'KILORAY',
      asar: true,
      compression: 'normal',
      npmRebuild: false,
      nodeGypRebuild: false,
      electronVersion,
      electronDist: path.dirname(electronZip),
      directories: {
        buildResources: iconDir,
        output: stageOut
      },
      files: ['package.json', 'dist/**/*', 'electron/**/*'],
      extraResources,
      win: {
        executableName: 'KILORAY',
        icon: icoPath,
        target: [{ target: 'nsis', arch: ['x64'] }],
        signAndEditExecutable: process.platform === 'win32'
      },
      nsis: {
        oneClick: false,
        allowToChangeInstallationDirectory: true,
        createDesktopShortcut: 'always',
        shortcutName: 'KILORAY',
        uninstallDisplayName: 'KILORAY',
        artifactName: 'KILORAY-${version}-win-x64-setup.${ext}',
        installerLanguages: ['zh_CN', 'en_US'],
        installerIcon: icoPath,
        uninstallerIcon: icoPath
      },
      afterPack: async (context) => {
        if (context.electronPlatformName !== 'win32') return
        const binary = path.join(context.appOutDir, `${context.packager.appInfo.productFilename}.exe`)
        const resourcesDir = path.join(context.appOutDir, 'resources')
        updateWindowsResources(
          binary,
          {
            version: pkg.version,
            productName: 'KILORAY',
            description: pkg.description || 'KILORAY',
            companyName: 'KILORAY',
            copyright: 'KILORAY',
            executableName: 'KILORAY',
            icon: icoPath
          },
          resedit
        )
        await writeWindowsAsarIntegrity(binary, resourcesDir, asar, resedit)
        await flipFuses(binary, {
          version: FuseVersion.V1,
          [FuseV1Options.RunAsNode]: false,
          [FuseV1Options.EnableCookieEncryption]: true,
          [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
          [FuseV1Options.EnableNodeCliInspectArguments]: false,
          [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
          [FuseV1Options.OnlyLoadAppFromAsar]: true
        })
      }
    }

    process.env.CSC_IDENTITY_AUTO_DISCOVERY = 'false'
    await build({
      projectDir: stage,
      targets: Platform.WINDOWS.createTarget(['nsis'], Arch.x64),
      config,
      publish: 'never'
    })

    const installers = fs
      .readdirSync(stageOut)
      .filter((file) => file.endsWith('-setup.exe'))
    if (installers.length !== 1) {
      throw Error(`Expected exactly one installer, found: ${installers.join(', ')}`)
    }

    const installerName = installers[0]
    const outputDir = path.join(DESKTOP_ROOT, 'artifacts/windows')
    fs.mkdirSync(outputDir, { recursive: true })
    const finalPath = path.join(outputDir, installerName)
    fs.copyFileSync(path.join(stageOut, installerName), finalPath)
    const digest = sha256File(finalPath)
    fs.writeFileSync(path.join(outputDir, 'SHA256SUMS.txt'), `${digest}  ${installerName}\n`)

    console.log(`INSTALLER_PATH=${finalPath}`)
    console.log(`INSTALLER_SHA256=${digest}`)
    console.log(`STAGE_DIR=${stage}`)
  } finally {
    if (!keepStage) {
      fs.rmSync(stage, { recursive: true, force: true })
    }
  }
}

main().catch((err) => {
  console.error(err.stack || err.message)
  process.exitCode = 1
})
