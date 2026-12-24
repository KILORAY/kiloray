// Use the native menu so secondary click, Control-click and keyboard navigation
// behave like the other macOS menus. Only a fixed action ID goes to the renderer.
function proxyItems(nodes, count, t) {
  if (!count || !nodes.length) return []
  const items = nodes.map((node, index) => {
    const name = String(node.name || '').replace(/[\r\n\t]/g, ' ').trim()
    const masked = name.includes('@') || [node.username, node.password].some(s => s && name.includes(s))
    const label = masked || !name ? t('代理节点') : name.slice(0, 64).replaceAll('&', '&&')
    return { id: 'proxy:' + node.id, label: (index + 1) + '. ' + label }
  })
  const submenu = []
  if (items.length <= 12) submenu.push(...items)
  else for (let i = 0; i < items.length; i += 12) {
    submenu.push({ label: (i + 1) + ' – ' + Math.min(i + 12, items.length), submenu: items.slice(i, i + 12) })
  }
  submenu.push({ type: 'separator' }, { id: 'proxy:off', label: t('关闭代理') })
  return [{ label: count > 1 ? t('设置代理 · {n} 台').replace('{n}', String(count)) : t('设置代理'), submenu }]
}

function phoneMenu(running, nodes = [], count = 1, t = key => key, osType = 'android') {
  const isIos = osType === 'ios'
  return [
    ...(running ? [
      { id: 'open', label: t('打开独立窗口') },
      { label: t('窗口大小'), submenu: [
        { id: 'compact', label: t('紧凑') },
        { id: 'regular', label: t('标准') },
        { id: 'fit', label: t('适合屏幕') },
      ] },
      ...(isIos ? [] : [
        { id: 'apps', label: t('应用管理') },
        ...proxyItems(nodes, count, t),
        { id: 'automation', label: t('编辑自动化脚本') },
      ]),
    ] : [{ id: 'run', label: t('启动云机') }]),
    { type: 'separator' },
    ...(isIos ? [] : [{ id: 'rename', label: t('重命名…') }]),
    { id: 'detail', label: t('设备详情') },
    ...(running ? [
      { type: 'separator' },
      { id: 'reboot', label: t('重启云机…') },
      { id: 'stop', label: t('关闭云机…') },
    ] : []),
  ]
}

function popupPhoneMenu(Menu, window, running, nodes, count, t, osType) {
  return new Promise(resolve => {
    const bind = item => item.submenu ? { ...item, submenu: item.submenu.map(bind) }
      : item.id ? { ...item, click: () => resolve(item.id) } : item
    const menu = Menu.buildFromTemplate(phoneMenu(running, nodes, count, t, osType).map(bind))
    menu.popup({ window, callback: () => setImmediate(() => resolve(null)) })
  })
}

module.exports = { phoneMenu, popupPhoneMenu }
