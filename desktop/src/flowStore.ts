const searchHint = /^(?:search (?:for )?apps (?:&|and) games|搜索应用和游戏|搜索应用与游戏|搜尋應用程式和遊戲|搜尋應用程式與遊戲)$/i

function appName(value: string): string {
  const name = typeof value === 'string' ? value.replace(/^ +| +$/g, '') : ''
  if (!/^[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff +\-]{0,47}$/.test(name) ||
      !/[A-Za-z\u3400-\u9fff]/.test(name) || /\d{6}/.test(name.replace(/[ +-]/g, '')) || searchHint.test(name)) {
    throw Error('请填写一个应用名称，限 48 字，支持中英文、数字、空格、加号和连字符')
  }
  return name
}

// Emit self-contained QuickJS statements. A resumed step must not rely on a
// selector, focus state or page snapshot saved by a previous step.
const controls = String.raw`
check(device.os === 'android', '商店搜索仅支持 Android')
const hint = /${searchHint.source}/i
const blocked = /sign[ -]?in|log[ -]?in|accept|agree|terms of service|verify your|authentication|password|continue as|payment method|登录|登入|同意|接受|服务条款|服務條款|身份验证|驗證身分|密码|密碼|付款方式/i
const edit = 'android.widget.EditText'
const missing = '未确认唯一搜索框，请手动打开 Google Play 的搜索页面'
const empty = f => f.text === '' || hint.test(f.text)
async function page() {
  const nodes = (await readPage()).nodes
  check(nodes.length && nodes.length < 900 && nodes.every(n => n.package === 'com.android.vending'),
    '无法确认当前页面是 Google Play，请检查前台应用')
  check(!nodes.some(n => n.password || blocked.test(n.text) || blocked.test(n.content_desc) ||
    /Dialog|WebView|Password/.test(n.class_name)), '请手动处理商店登录、条款或其他提示')
  return nodes
}
function editor(nodes) {
  const fields = nodes.filter(n => n.class_name === edit)
  check(fields.length === 1, missing)
  const f = fields[0]
  check(f.enabled === true && f.clickable === true &&
    (hint.test(f.text) || hint.test(f.content_desc) ||
    /^com\.android\.vending:id\/search_(?:src_text|edit_text|input|box_text_input)$/.test(f.resource_id)), missing)
  return f
}
async function select(node) {
  const {package: pkg, class_name, text, content_desc, resource_id} = node
  try {
    await tap({package: pkg, class_name, text, content_desc, resource_id, enabled:true, clickable:true})
  } catch {
    throw Error('搜索框已变化或无法点击，请手动核对页面')
  }
  await sleep(300)
  return editor(await page())
}
async function focus(f) {
  if (f.focused === true || !empty(f)) return f
  const current = await select(f)
  check(current.resource_id === f.resource_id && current.focused !== false, '搜索框已变化或失去焦点，请手动核对')
  return current
}
`

const locate = String.raw`
await sleep(500)
const nodes = await page()
let field
if (nodes.some(n => n.class_name === edit)) {
  field = editor(nodes)
} else {
  const bars = nodes.filter(n => n.enabled && n.clickable &&
    ['android.widget.Button','android.widget.TextView','android.view.View'].includes(n.class_name) &&
    (hint.test(n.text) || hint.test(n.content_desc)) &&
    (!n.text || hint.test(n.text)) && (!n.content_desc || hint.test(n.content_desc)))
  check(bars.length === 1, missing)
  field = await select(bars[0])
}
await focus(field)
`

export function storeCommand(kind: 'storeFocus' | 'storeFill', value: string, parameter?: string): string {
  if (kind === 'storeFocus') return controls + locate
  if (kind !== 'storeFill') throw Error('未知商店动作')
  // SDK v1 may omit focused. Explicitly select the unique empty editor again.
  // Input is a single paste. Leave search submission to the user.
  const literal = JSON.stringify(appName(value))
  return controls + String.raw`
const query = ${parameter ? 'params[' + JSON.stringify(parameter) + '].replace(/^ +| +$/g, "")' : literal}
const field = await focus(editor(await page()))
if (field.text !== query) {
  check(empty(field), '搜索框已有其他内容，请手动核对或清空')
  const uncertain = '未能确认预填结果，请先检查搜索框，避免重复输入'
  try {
    await input(query)
    await sleep(350)
    const after = editor(await page())
    check(after.resource_id === field.resource_id && after.text === query, uncertain)
  } catch {
    throw Error(uncertain)
  }
}
`
}
