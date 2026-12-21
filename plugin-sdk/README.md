# KILORAY 插件 SDK v1

用 JavaScript 编写工作流或节点。在本机生成签名包，核对发布者与文件摘要，最后在离线样例设备中试运行。无需安装 npm 包，也无需连接云机。

## 跑通第一个插件

在完整源码根目录运行，需要 Node.js 和 Python 3。以下示例在新目录中创建一次性测试密钥。正式发布请另行保管长期发布密钥，并备份私钥。

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs init "$work/check"
node plugin-sdk/cli.cjs pack "$work/check" "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

[电量巡检](examples/battery-check) 对比当前电量和参数 `min`，默认阈值为 30。离线样例固定返回 82%，最后两条命令分别输出以下结果。

```json
{"mode":"离线模拟","platform":"android","result":{"level":82,"ok":true}}
{"mode":"离线模拟","platform":"android","result":{"level":82,"ok":false}}
```

`ok: false` 表示电量低于阈值，插件本身执行成功。命令行在校验或执行失败时返回非零状态码。需要一个不访问设备的节点时，可换成 [判断设备平台](examples/platform-check)。

```sh
node plugin-sdk/cli.cjs pack plugin-sdk/examples/platform-check "$work/private.pem" "$work/platform.kplug"
node plugin-sdk/cli.cjs test "$work/platform.kplug" "$work/public.pem"
```

## 命令和边界

| 命令 | 行为 |
| --- | --- |
| `keygen <private.pem> <public.pem>` | 生成 Ed25519 PKCS#8 私钥和 SPKI 公钥，均为 PEM。POSIX 创建权限为 `0600`。输出公钥文件指纹。 |
| `init <dir>` | 复制电量巡检示例到新目录。正式发布前修改 `id`、名称和版本号。 |
| `pack <dir> <private.pem> <output.kplug>` | 只打包目录下的 `manifest.json` 和 `main.js`，验证清单并签名。 |
| `check <file.kplug> <public.pem>` | 校验包格式、签名和清单。不会运行插件，也不验证业务逻辑。 |
| `test <file.kplug> <public.pem> [--params '<JSON>']` | 在临时目录安装到独立的 Automation 实例中，以清单首个平台运行。使用真实 QuickJS、参数校验、动作权限与运行限额，设备数据由样例提供。退出时清理临时实例。 |

创建命令拒绝覆盖已有文件或目录，父目录须存在。重新打包请使用新的输出路径。只有 `permissions: []` 或 `["battery.read"]` 可以离线试跑。其他权限、系统兼容性和多机调度须在实际主机上验收。离线测试不会修改正式主机的信任列表。

## 编写入口

[插件标准](../plugin-standard/README.md) 规定清单的九个字段、参数类型、权限及限额。编辑器可加载 [清单 Schema](../plugin-standard/manifest.schema.json) 和 [SDK 全局类型](index.d.ts)。`main.js` 是严格模式的异步函数体，直接使用 `await` 和 `return`，不写导入或导出语句。

```js
const level = await step('读取电量', () => battery().level)
check(Number.isInteger(level) && level >= 0 && level <= 100, '未读取到有效电量')
return { level, ok: level >= params.min }
```

- `device.os` 提供 `android` 或 `ios`，插件无法读取设备名称与 ID。`params` 只包含清单已声明的参数。默认值由宿主填充。
- `step(name, fn)` 使用不重复、不可嵌套的步骤名。重试时会复用已完成步骤的结果。写操作必须放在步骤内，建议在步骤提交前检查效果。写入结果不确定时需要人工核对。
- 普通设备调用同步返回，`step` 返回 Promise。入口必须返回非空的 JSON 值。单步结果上限 1024 字节，最终结果上限 2048 字节。
- 运行环境未开放 Node、文件系统、宿主命令和网络 API。日志和结果不要包含凭据。参数由命令行传入时还可能保留在终端历史中。
- 入口上限为 32768 字节，签名包上限为 65536 字节。JSON 转义和 Base64 都会增加体积。

## 签名和分发

`publisher` 是公钥 PEM **原始文件字节**的 SHA-256 小写十六进制摘要。换行变化也会改变指纹。`digest` 是最终包文件字节的 SHA-256 小写十六进制摘要。接收者应通过独立可信渠道核对发布者指纹，再授予所需权限。已发布版本如需改动应提高版本号。只分发 `.kplug` 和公钥，切勿上传私钥。

签名证明包内容与相应密钥匹配，不提供代码保密或商业授权。不要把密钥、令牌或用户数据写入清单和入口。

`signature.cjs` 也是宿主使用的独立验签脚本。签名覆盖 UTF-8 编码的 `kiloray.plugin/1`、一个值为零的字节、原始 UTF-8 载荷三者顺序拼接的字节。载荷为仅含 `manifest` 与 `source` 的 JSON。包外层仅含 `format`、`payload`、`signature`，后两项使用规范的标准 Base64。宿主验签进程从标准输入读取一个含 `bundle`（整包 Base64）和 `publicKey`（公钥 PEM 文本）的 JSON 对象，读到 EOF 后只向标准输出返回原始载荷。宿主还要独立校验发布者信任、清单、用户授权和每次动作。

## 离线回归

在项目根目录运行。第一条命令验证 SDK，第二条命令验证主机的[清单校验](../server/plugin_format.py)、[插件注册与授权](../server/plugin_registry.py)和执行流程。

```sh
node --test plugin-sdk/test_sdk.cjs
python3 -B -m unittest tests.test_plugin_format tests.test_plugin_runtime
```

测试使用临时密钥，覆盖文件保护、包篡改、参数与权限拒绝、运行预算、真实 QuickJS 执行及已完成步骤恢复。无需真实设备。
