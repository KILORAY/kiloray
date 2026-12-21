# KILORAY 多机 JavaScript 自动化

## 从第一次试跑到批量执行

1. 在「云机管理」里用 Mac 触控板双指点按云机，选择「编辑自动化脚本」。也可进入「自动化 → 脚本编辑」，在右上角选择试跑云机。「单机流程」保留原有可视化编辑和 JSON。
2. 在「实时操作」中直接点击、滚动或拖动云机。切到「拾取控件」后画面定格，点击画面或用列表选控件。选择「插入点击」「等待出现」或「条件判断」后，编辑器会在光标处写入代码并恢复实时画面。只有实时操作和运行脚本会向云机发送输入。页面变化后请重新拾取。
3. 脚本在服务端 QuickJS 中执行。条件、循环、函数及 async/await 使用 JavaScript 语法。KILORAY 提供 tap、waitFor、battery 等云机接口。没有 Node.js 的 require、文件系统和浏览器 DOM。输入命令前缀或按 Control + 空格查看补全，回车或 Tab 接受。参数说明见编辑器底部。语法提示只在本地解析文本。
4. 用「新建 / 示例」载入电池巡检，点「单机试跑」。若选择了部分代码，按钮会显示「试跑选区」，只执行选区，务必带上 return。通过「脚本库」选择保存主机，再点「保存版本」。脚本保存在主机上，离开页面前请保存。
5. 点「参数」填写公共参数 `{"min":30}`。「批量运行」或 ⌘ Enter 打开设备选择，核对目标后点「运行所选」。可给第二台填写 `{"min":90}`，按顶层字段覆盖。建议从并发 2 开始。各台主机分别保存脚本版本和执行历史。
6. 查看每台设备的步骤、日志和返回值。若提示「未确认回执」，用「核对原批次」请求原 ID。再次运行会创建新批次。客户端重开后从「运行记录」查看任务。

## 打开已安装的应用

选好试跑云机，在空行输入 `openApp`，用方向键和回车选择应用。也可以点「打开应用」搜索中文名或包名，安装新应用后可点「刷新」。只显示当前云机中带桌面启动入口的应用。选择时插入 `await openApp("com.android.settings")`，批量执行时各台直接按包名启动。

手写 `await openApp("时钟")` 时，每台设备都按应用提供的本地名称和简体中文名称精确查找。没有中文资源时，请用实际名称或包名。同名应用须选择包名。工具栏可插入等待、上滑、返回和主页动作，插入不会操作设备。

## 云机显示

列表缩放范围为 80–360 像素，自动适配可清除手动宽度。单击在线云机画面打开紧凑窗口。双指点按卡片或列表行，选择「窗口大小」调整电脑上的显示尺寸。投屏窗口的「工具栏 → 输入与剪贴板」还能调整云机文字与图标。密度更改会影响 Android 布局，恢复默认可取消覆盖。已有坐标脚本可能需要重新取点。

## 可复制脚本

两台电量相同时，设置不同的 min 就能验证分支。只读电量不需要打开设置或查找控件。

```js
const level = await step("读取电量", async () => {
  const b = await battery()
  check(b.present && Number.isInteger(b.level), "电池读回失败")
  return b.level
})
log(device.name + " " + level + "%")
return level < (params.min ?? 30) ? "低电量" : "正常"
```

以下示例会改变前台页面。它适用于 中文 Android 16 设置。另一种语言或布局应重新拾取目标。选中试跑机，点「拾取控件」，点击截图或候选控件生成代码。页面变化后重新拾取。

```js
await step("打开设置", async () => {
  await openApp("设置")
  check(await waitFor("应用", 8000), "找不到应用入口")
  return true
})
await step("核对应用页", async () => {
  const page = await readPage()
  const entry = page.first("应用", "应用和通知")
  check(entry && page.findAll(entry).length === 1, "入口缺失或不唯一")
  await tap(entry)
  check(await waitFor("默认应用", 5000), "应用页未出现")
  return true
})
await step("返回设置首页", async () => {
  await back()
  check(await waitFor("应用", 5000))
  return true
})
return "设置页返回通过"
```

| 需求 | 用法 |
| --- | --- |
| 多条件判断 | 用 JavaScript 的函数、循环和条件分支。每个循环的 step 名称加上序号。 |
| 一次读页、多次匹配 | `const p = await readPage()`，再用 `p.has("应用")`、`p.first("应用","应用和通知")` 或 `p.findAll({resource_id:"…"})`。快照不会自动更新。 |
| 等待与操作 | `waitFor(选择器, 毫秒)` 返回布尔值。用 `check` 验证。点击前 tap 会重新定位，要求只有一个命中。优先使用唯一的 resource_id。 |
| 常用动作 | `openApp("设置")`、其他可启动应用的名称或完整包名、`input("文本")`、`back()`、`home()`、`swipeUp()`、`sleep(毫秒)`。设备操作按顺序 await。 |
| 输入与输出 | `device.id`、`device.name`、`params`。返回简短可 JSON 序列化的结果，每个步骤最多 1024 字节，最终结果最多 2048 字节。 |

## 中断与恢复

- 每台设备同时执行一个控制任务，每台主机最多并发 3 个，每个批次每主机最多 32 台。一次执行最长 10 分钟，最多 1000 次运行时调用，最多 64 个不同且不嵌套的命名步骤。不要在脚本内写无限轮询。
- 暂停、继续、停止可按台操作。执行中的设备调用可能先返回。短时不可用最多自动重试 4 次。成功的设备不会随失败项一起重跑。
- 恢复会从脚本开头重新执行，命名步骤若已提交就复用返回值。步骤外的逻辑可能再次执行。把写操作和结果验证放在同一步，恢复后重新检查当前页面是否符合下一步的前提。
- 写操作结果不确定时显示「需核对」，同机后续任务会暂停。查看实际设备后选择「已人工核对，终止此任务」，再按实际状态处理下一批。系统无法保证外部操作恰好执行一次。
- 脚本在受限 QuickJS 环境中运行，无任意 Node、网络或 Shell 接口。主机会保存源码、参数和执行记录，请勿填入密码、令牌或个人数据。截图与控件拾取仅在需要时使用。

## 命令行复测

从项目根目录执行。先设置 HOST、ID1、ID2 三个变量，选择两台空闲、允许检测的已开机云机。配对码走标准输入，不打印。默认做只读电池判断，依次测试并发 1 和 2。

```bash
ssh "root@$HOST" 'kiloray pair' | python3 -B tools/verify-automation.py --host "$HOST" "$ID1" "$ID2"
```

在两台都已停留于本次中文设置首页时，加 `--settings-page --rounds 15` 可复测一次读页后查询「电池、显示、应用」三个匹配数。期望为 [0, 0, 1]。其他页面布局会报错。脚本会保存新的测试记录。

```bash
python3 -B -m unittest tests.test_automation tests.test_android_api tests.test_host_resources tests.test_android_stability
npm --prefix desktop run typecheck
ssh "root@$HOST" 'kiloray pair' | python3 -B tools/verify-android-stability.py --host "$HOST" --interval 10 --seconds 180 "$ID1" "$ID2"
```

原型中的定时调度、完整断点调试、跨主机统一事务和长时间压力验收仍属后续项目。
