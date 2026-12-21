import { chooseApp } from './automationApps'
import { snippetCompletion, type CompletionContext } from '@codemirror/autocomplete'
import { syntaxTree } from '@codemirror/language'
import type { EditorState } from '@codemirror/state'

// Keep these examples aligned with sdk() in automation-runner.cjs. Only the
// host runs scripts. Completion and diagnostics never evaluate editor text.
export const commands = [
  ['tap', 'tap(选择器)', '点击唯一且可用的控件', 'tap("${1:应用}")'],
  ['waitFor', 'waitFor(选择器, 超时毫秒 = 8000)', '等待控件出现，返回 true 或 false，最长 60000 毫秒', 'waitFor("${1:应用}", ${2:5000})'],
  ['openApp', 'openApp(应用名或包名)', '输入中文名或包名筛选，选择后插入包名', 'openApp("${1:设置}")'],
  ['readPage', 'readPage()', '读取一次页面，切换页面后重新读取', 'readPage()'],
  ['step', 'step(名称, async 函数)', '保存步骤结果，名称不可重复，不能嵌套', 'step("${1:步骤名}", async () => {\n\t${2:return true}\n})'],
  ['check', 'check(条件, 失败原因)', '条件不成立时终止并报告原因', 'check(${1:true}, "${2:检查失败}")'],
  ['log', 'log(内容)', '写入当前设备的运行日志', 'log(${1:device.name})'],
  ['input', 'input(文字)', '输入到已聚焦的文本框，最多 2000 个字符', 'input("${1:内容}")'],
  ['sleep', 'sleep(毫秒)', '暂停 0 到 60000 毫秒', 'sleep(${1:500})'],
  ['battery', 'battery()', '读取电池信息，level 是电量百分比', 'battery()'],
  ['number', 'number("电量")', '读取电量百分比', 'number("电量")'],
  ['home', 'home()', '回到桌面', 'home()'],
  ['back', 'back()', '返回上一页', 'back()'],
  ['swipeUp', 'swipeUp()', '从屏幕下方向上滑动（Android / iOS）', 'swipeUp()'],
  ['tapPoint', 'tapPoint(x, y)', '按相对坐标 (0–1) 或像素坐标点击（Android / iOS）', 'tapPoint(${1:0.5}, ${2:0.5})'],
  ['swipe', 'swipe(x0, y0, x1, y1, 毫秒 = 250)', '按相对坐标 (0–1) 或像素坐标滑动（Android / iOS）', 'swipe(${1:0.5}, ${2:0.75}, ${3:0.5}, ${4:0.25}, ${5:250})'],
  ['pressKey', 'pressKey(按键名)', '发送系统按键：home / power / volup / voldown / control_center（Android / iOS）', 'pressKey("${1:home}")'],
  ['screenshotHash', 'screenshotHash()', '获取当前画面快照的 SHA-256，用于判断界面变化（Android / iOS）', 'screenshotHash()'],
  ['waitForChange', 'waitForChange(旧哈希, 超时毫秒 = 8000)', '等待画面相对旧哈希发生变化，返回 true 或 false（Android / iOS）', 'waitForChange(${1:before}, ${2:5000})'],
] as const

const pageMethods = [
  ['has', 'page.has(选择器)', '判断当前快照中是否存在控件', 'has("${1:应用}")'],
  ['first', 'page.first(选择器, 备选)', '返回首个能匹配的选择器', 'first("${1:应用}", "${2:应用和通知}")'],
  ['findAll', 'page.findAll(选择器)', '返回所有匹配的控件', 'findAll("${1:应用}")'],
] as const
const methods = [...commands,...pageMethods]
const options = methods.map(([label,signature,detail,example]) => snippetCompletion(example, {
  label, type:'function', boost:20, detail, info:signature + '\n' + example.replace(/\$\{\d+:([^}]+)\}/g,'$1')
}))
const openOption = options.find(o=>o.label==='openApp')!
openOption.apply=chooseApp
const globals = [
  ...options.slice(0,commands.length),
  {label:'params',type:'variable',detail:'本台云机的运行参数'},
  {label:'device',type:'variable',detail:'当前设备，含 name、id 和 os（android / ios）'},
  ...['await','async','return','throw','true','false','const','let','continue','break'].map(label=>({label,type:'keyword'})),
]

export function completion(ctx:CompletionContext) {
  const word = ctx.matchBefore(/[\w$]*/)
  if (!word) return null
  const prefix = ctx.state.sliceDoc(Math.max(0,word.from-80),word.from)
  if (/\.\s*$/.test(prefix)) {
    if (/\bdevice\.$/.test(prefix)) return {from:word.from,options:[{label:'name',detail:'云机名称'},{label:'id',detail:'设备 ID'}]}
    if (/\bpage\.$|readPage\(\)\)?\.$/.test(prefix)) return {from:word.from,options:[...options.slice(commands.length),{label:'nodes',detail:'控件列表'}]}
    return null
  }
  if (!word.text && !ctx.explicit) return null
  return {from:word.from, options:globals, validFor:(text:string)=>text!=='openApp' && /^[\w$]*$/.test(text)}
}

export function signature(state:EditorState) {
  const pos=state.selection.main.head
  for (let node:ReturnType<ReturnType<typeof syntaxTree>['resolveInner']> | null = syntaxTree(state).resolveInner(pos,-1); node; node=node.parent) {
    if (node.name !== 'ArgList' || (node.lastChild?.name === ')' && pos === node.to)) continue
    const callee=node.prevSibling
    if(!callee) continue
    const name = state.sliceDoc(callee.from,callee.to).split('.').pop()
    const entry=methods.find(m=>m[0]===name)
    if(entry) return entry[1]+' · '+entry[2]
  }
  return ''
}
