import { action, type Action, type Selector } from './flowPlan'

const settings = 'com.android.settings'
const gallery = 'com.android.gallery3d'
const camera = 'com.android.camera2'
const permissions = 'com.android.permissioncontroller'

const log = (message: string) => action('log', message)
const pause = (seconds = 1): Action => ({ ...action('sleep'), seconds })
const open = (pkg: string, label: string): Action => ({ ...action('open', pkg), label })
const title = (text: string): Selector => ({ package: settings, text })
const row = (text: string): Selector => ({ ...title(text), resource_id: 'android:id/title', enabled: true })

function seen(value: string, selector: Selector, yes: Action[], no: Action[]): Action {
  return { ...action('branch', value), selector, yes, no }
}

// A missing control must stop this path before any navigation or gesture.
function requireControl(value: string, selector: Selector, hint: string): Action {
  return { ...seen(value, selector, [log(hint), action('end')], []), rule: 'absent' }
}

function visit(text: string): Action[] {
  return [
    requireControl(text, row(text), '未找到「' + text + '」。请打开简体中文设置页，确认该项可见后重试。'),
    { ...action('tap', text), selector: row(text) },
    pause()
  ]
}

function mediaApp(pkg: string, label: string): Action[] {
  return [
    log('若' + label + '无法启动，请在「打开应用」节点重新选择已安装的系统' + label + '。'),
    open(pkg, label), pause(2),
    seen('系统权限窗口', { package: permissions }, [log('系统正在询问权限，请手动处理后重试。'), action('end')], []),
    requireControl(label + '界面', { package: pkg }, '未检测到' + label + '界面，请检查启动报错或首次使用提示。')
  ]
}

function appInfo(): Action {
  return requireControl('应用信息', title('应用信息'), '请长按目标应用图标，打开「应用信息」后重试。')
}

function versionVisible(yes: Action[], no: Action[]): Action {
  return { ...action('branch', '版本 '), rule: 'contains', yes, no }
}

export const flowTemplates: { title: string; description: string; steps: Action[] }[] = [
  {
    title: '相册素材预检',
    description: '打开系统相册，识别权限弹窗和空相册提示，留在当前页供你核对素材。',
    steps: [
      ...mediaApp(gallery, '相册'),
      seen('没有可用的相册。', { package: gallery, text: '没有可用的相册。' },
        [log('相册提示没有可用的相册，请检查素材是否已导入。')],
        [seen('没有图片/视频。', { package: gallery, text: '没有图片/视频。' },
          [log('当前相册为空，请手动切换相册或检查素材。')],
          [log('已检测到相册界面，请手动核对素材、顺序和清晰度。')])])
    ]
  },
  {
    title: '相机启动检查',
    description: '检查系统相机是否显示可用的快门，预览画面由你确认，不拍照。',
    steps: [
      ...mediaApp(camera, '相机'),
      seen('可用的快门', { package: camera, resource_id: camera + ':id/shutter_button', enabled: true },
        [log('检测到可用的快门，请手动确认预览画面。')],
        [log('未检测到可用的快门，请检查相机模式、权限或启动提示。')])
    ]
  },
  {
    title: '发布前电量与存储',
    description: '按 30% 提醒低电量，再进入存储空间页，供你核对剩余容量。',
    steps: [
      action('battery'),
      { ...action('branch', '30'), rule: 'power', yes: [log('电量达到 30% 门槛。')], no: [log('电量低于 30%，请先确认供电。')] },
      open(settings, '设置'), pause(),
      // On small displays Storage can start below the fold. Only scroll the settings list.
      { ...action('branch', '存储空间'), rule: 'absent', selector: row('存储空间'),
        yes: [seen('网络和互联网', row('网络和互联网'), [action('swipe'), pause()], [])], no: [] },
      ...visit('存储空间'),
      seen('释放空间', title('释放空间'),
        [log('已显示「释放空间」入口，请手动核对剩余容量。')],
        [log('未识别到存储详情，请在「设置 → 存储空间」手动核对剩余容量。')])
    ]
  },
  {
    title: '网络与 Wi-Fi 检查',
    description: '进入系统互联网设置，定位 WLAN 入口，连接状态由你确认。',
    steps: [
      open(settings, '设置'), pause(),
      ...visit('网络和互联网'), ...visit('互联网'),
      seen('WLAN', title('WLAN'),
        [log('已找到 WLAN 入口，请手动核对开关和连接状态。')],
        [log('未发现 WLAN 入口，请确认系统镜像是否支持 Wi-Fi。')])
    ]
  },
  {
    title: '应用权限核对',
    description: '先打开目标应用的「应用信息」，再运行此流程进入权限页，手动核对授权范围。',
    steps: [
      appInfo(), ...visit('权限'),
      seen('系统权限管理界面', { package: permissions },
        [log('检测到系统权限管理界面，请核对允许与拒绝的权限。')],
        [log('未识别到权限管理界面，请在「应用信息 → 权限」手动核对。')])
    ]
  },
  {
    title: '应用版本核对',
    description: '先打开目标应用的「应用信息」，流程会查找版本文字，必要时上滑一次。',
    steps: [
      appInfo(),
      versionVisible([], [action('swipe'), pause(), appInfo()]),
      versionVisible([log('检测到版本文字，请手动与目标版本比对。')],
        [log('未找到版本文字，请手动查看「应用信息」页底部。')])
    ]
  }
]
