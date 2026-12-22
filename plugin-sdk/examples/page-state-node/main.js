const expectPkg = params.expectPackage.trim()
const expectText = params.expectText.trim()
if (expectPkg) {
  check(/^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$/.test(expectPkg), '期望前台包名格式无效')
}

const page = readPage()
const packages = [...new Set(page.nodes.map((n) => n.package).filter(Boolean))]
const permissionDialog = packages.includes('com.android.permissioncontroller')
const matchedPackage = !expectPkg || packages.includes(expectPkg)
const matchedText = !expectText || page.has(expectText)

return {
  ok: !permissionDialog && matchedPackage && matchedText,
  packages: packages.slice(0, 8),
  nodeCount: page.nodes.length,
  permissionDialog,
  matchedPackage,
  matchedText,
}
