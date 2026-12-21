# KILORAY 插件标准 v1

一个插件版本包含清单 `manifest.json` 和入口 `main.js`。清单供开发工具生成参数表单、提示所需权限，也供宿主核对版本、平台和执行上限。可从 [电量巡检](../plugin-sdk/examples/battery-check) 或 [判断设备平台](../plugin-sdk/examples/platform-check) 开始，签名和打包见 [SDK 使用说明](../plugin-sdk/README.md)，安装和运行见 [宿主操作说明](../docs/plugins.md)。

## 一份可用的清单

```json
{
  "sdkVersion": 1,
  "id": "app.kiloray.battery-check",
  "version": "1.0.0",
  "name": "电量巡检",
  "kind": "workflow",
  "platforms": ["android"],
  "permissions": ["battery.read"],
  "inputs": {
    "min": { "type": "integer", "default": 30, "min": 0, "max": 100, "label": "最低电量" }
  },
  "limits": { "timeoutMs": 15000, "maxCalls": 32 }
}
```

运行时若用户未填写最低电量，入口通过 `params.min` 读到整数 30。填 0 会保留 0，字符串 `"30"` 和 `null` 会被拒绝。

## 字段与参数

使用 UTF-8 JSON。上例的九个顶层字段全部必填，禁止重复字段和未声明字段。将编辑器关联至 [JSON Schema 2020-12](manifest.schema.json)，不要在清单中加入 `$schema`。最终以 [宿主校验器](../server/plugin_format.py) 为准，它还检查整数原始类型、跨字段取值和默认参数总大小。

| 字段 | 规则 |
| --- | --- |
| `sdkVersion` | 固定为整数 1。 |
| `id` | 最多 128 字符，至少三段，用点分隔。每段由小写英文字母开头，后接小写字母或数字，可用单个连字符连接非空片段。 |
| `version` | 三段非负十进制整数，例如 `1.2.0`，无前导零或后缀，总长不超过 64 字符。修改已发布的内容须提高版本号。 |
| `name` | 1–80 字符的单行显示名称，不能全为空白。参数的 `label` 规则相同。 |
| `kind` | `workflow` 表示完整流程，`node` 表示可复用节点。两种入口遵循相同的权限和资源限制。 |
| `platforms` | 非空数组，可选 `android` 和 `ios`，不可重复。 |
| `permissions` | 下表中的权限名数组，不可重复。无需设备操作时填 `[]`。 |
| `inputs` | 最多 32 个参数，无参数时填 `{}`。参数名以英文字母开头，后接英文字母、数字或下划线，总长不超过 64 字符。拒绝 `__proto__`、`constructor`、`prototype` 及 Schema 中列出的原型方法名。 |
| `limits` | 仅含 `timeoutMs` 和 `maxCalls`。两项均为整数。 |

每项参数必须包含 `type`、`label` 和 `default`。宿主拒绝未知参数，按字段补齐缺省值，不会隐式转换类型。

| 类型 | 附加字段 | 默认值与实参 |
| --- | --- | --- |
| `integer` | 必填 `min`、`max` | 上下限和取值均在 JavaScript 安全整数范围内，即 ±(2⁵³ − 1)，含端点。须满足 `min ≤ 值 ≤ max`。小数、布尔值、字符串均无效。 |
| `boolean` | 无 | 只接受 `true` 和 `false`。 |
| `string` | 无 | 最多 2048 个 Unicode 码点，可为空。拒绝 NUL 和未配对的代理码点。 |

默认参数对象和实际传入每台设备的参数对象分别以 8192 字节为限，按紧凑 JSON 计算，非 ASCII 字符使用 Unicode 转义，键名和标点计入大小。避免在清单、参数及日志中保存密钥或个人信息。

## 权限按动作核对

运行授权列表须与声明权限完全相同，顺序可变，不能重复。宿主收到动作后核对清单，拒绝未登记动作和缺少权限的调用。清单中只要包含 `ios`，所有声明都必须取自两端共同支持的 `screen.hash`、`input.touch`、`input.key`。需要 Android 专属权限时请单独发布 Android 版本。

| 清单权限 | JavaScript 调用 | 宿主动作 |
| --- | --- | --- |
| `battery.read` | `battery()` | `battery` |
| `screen.hash` | `screenshotHash()`、`waitForChange()` | `screenshot_hash`、`wait_change` |
| `screen.read` | `readPage()`、`waitFor()` | `page`、`wait` |
| `input.touch` | `tapPoint()`、`swipeUp()`、`swipe()` | `tap_point`、`swipe`、`swipe_points` |
| `input.touch` **和** `screen.read` | `tap()` 先查找控件再点击 | `tap` |
| `input.key` | `pressKey()`、`home()`、`back()` | `press_key`、`home`、`back` |
| `input.text` | `input()` | `input` |
| `app.open` | `openApp()` | `open` |
| 无需设备权限 | `log()`、`sleep()`、`step()`、返回结果、报告错误 | `log`、`sleep`、`begin`、`commit`、`result`、`failure` |

### 执行预算

- `timeoutMs` 在 500–120000 之间，限制单台设备每次执行的总时长，等待时间也计算在内。
- `maxCalls` 在 1–256 之间。日志、睡眠、开始和提交步骤均计入桥接调用数，`result` 和 `failure` 不占用调用额度。一次完整的 `step()` 除内部操作外还消耗开始和提交两次调用。
- QuickJS 内存上限 16 MiB，脚本执行时间预算 2 秒，桥接等待另计。步骤结果上限 1024 字节，最终结果上限 2048 字节。

## 包与发布者

签名包格式为 `kiloray.plugin/1`。外层 JSON 只含 `format`、`payload`、`signature`。载荷使用 UTF-8 JSON，字段仅有 `manifest` 和 `source`。入口源码最多 32768 字节，整个签名包最多 65536 字节。载荷及签名的二进制编码以 [SDK 实现](../plugin-sdk/signature.cjs) 为准。

宿主分别核对发布者公钥、签名、包摘要、清单和运行授权。签名用于确认来源和完整性，本地包中的脚本内容对持有者可读。v1 不提供任意网络、文件系统或宿主命令接口。
