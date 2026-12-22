const pkg = 'com.android.settings'

await step('打开系统设置', () => {
  openApp(pkg)
  return true
})

const ready = waitFor({ package: pkg }, params.waitMs)
check(ready, '未检测到系统设置前台界面')

const page = readPage()
const nodeCount = page.nodes.length
log('已读取系统设置界面，节点数 ' + nodeCount)

if (params.returnHome) {
  await step('返回桌面', () => {
    home()
    return true
  })
}

return { ok: true, package: pkg, nodeCount, returnedHome: params.returnHome }
