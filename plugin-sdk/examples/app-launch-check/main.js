const pkg = params.packageName.trim()
check(/^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$/.test(pkg), '请输入有效的 Android 应用包名')

await step('打开目标应用', () => {
  openApp(pkg)
  return true
})

if (params.settleMs > 0) sleep(params.settleMs)

const ready = waitFor({ package: pkg }, params.waitMs)
const page = readPage()
const permissionDialog = page.findAll({ package: 'com.android.permissioncontroller' }).length > 0
check(!permissionDialog, '检测到系统权限弹窗，请先手动处理')
check(ready, '前台未出现目标应用：' + pkg)

log('前台应用核对通过：' + pkg)

if (params.goBack) {
  await step('返回上一级', () => {
    back()
    return true
  })
}

if (params.returnHome) {
  await step('返回桌面', () => {
    home()
    return true
  })
}

return { ok: true, package: pkg, nodeCount: page.nodes.length }
