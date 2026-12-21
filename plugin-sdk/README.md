# KILORAY 插件 SDK v1

在桌面端把可视化工作流导出为插件，或用 JavaScript 编写工作流和节点。两种方式都在本地签名。发布前可以核对签名、检查权限，并用离线样例测试电量判断。

## 在官网投稿

从[开发者指南](https://o0o0o0o0o0o0.xyz/developers)下载开发包。解压后进入含有 `plugin-sdk` 和 `server` 的目录。开发包已包含流程编译器，使用 Node.js 22 和 Python 3.10 以上即可运行命令行示例。旧版桌面端如果没有导出按钮，可以先保存工作流 JSON，再使用下方的 `pack-flow`。

1. 在[开发者中心](https://o0o0o0o0o0o0.xyz/creator)注册或登录。邀请开放期间，每个邀请码只能注册一次。在「账号安全」开启验证器并单独保存恢复码。
2. 在[提交作品](https://o0o0o0o0o0o0.xyz/submit)上传签名包和匹配的公钥。选择公开下载时，接收人可以查看包内代码。希望由平台执行的插件，请从首次提交就选「平台托管」。已经下载出去的副本无法收回。
3. 托管插件需填写授权方式和并发数。平台会保存并审核源码，核定价格和分成后才能提供授权。不要在源码、参数、返回值中放入账号、令牌、密钥或个人数据。设备动作、输入输出以及调用顺序对运行者可见。
4. 在开发者中心跟踪审核结果、退回原因和结算记录。购买方在[托管插件](https://o0o0o0o0o0o0.xyz/store)查看授权、订单与剩余次数。关闭收款时只可新建免费订单。

### 运行一次托管插件

桌面端进入「插件 → 托管插件 → 登录市场」，选择插件并获取授权。需要设备权限时，勾选已启动的云机，填写参数并核对本次权限，点击「一键运行」查看每台云机的进度和结果。这个流程无需手动输入运行码。无设备权限的插件也可从网页运行。如插件支持多个平台，请先选择 Android 或 iOS。

### 可选的命令行执行

不使用桌面端时，可以在网页核对权限、填写参数，生成五分钟有效的一次性运行码。在装有 KILORAY 的 Linux 主机上解压开发包，从开发包根目录执行

```sh
python3 -IB plugin-sdk/hosted.py
```

根据提示粘贴运行码，输入目标云机 ID，核对名称、发布者公钥指纹和设备权限后确认。运行码不可转交。主机只需要主动连接官网 HTTPS 和本机控制服务。执行器会将动作结果送回托管服务，读取控件时可能包含屏幕文字，请使用测试设备。按次授权在开始时消耗一次。执行中断不会自动重试，请检查云机再重新发起。设备权限未获批准时不要运行。

## 在桌面端制作第一个插件

1. 打开「自动化 → 工作流」。从「模板 → 导入 JSON 模板」选择[电量分支巡检](examples/battery-flow.flow.json)，检查步骤，点击「新建流程」。也可以直接编辑自己的工作流。
2. 点击工具栏的「导出为插件」。窄窗口下按钮只显示包裹加号图标。核对名称、标识和版本号。标识至少三段，如 `org.example.power`。后续版本保持同一标识，递增版本号。
3. 检查「运行参数」和「所需权限」。示例的 `power1` 可改名为「最低电量」，默认值为 30，只需读取电池。需要验证实际设备操作时，先在「实时画面」中选择一台测试云机，再点导出面板的「试跑」。这会把原始参数和编译后的流程发送到该云机所在的主机，按普通自动化任务执行。导出本身无需连接云机。
4. 首次选择「创建签名私钥 → 签名并导出」。先选输出目录，再将 `KILORAY-private.pem` 单独保存到自己控制的本机目录，妥善备份。更新时选「使用已有私钥」，选择同一把 Ed25519 私钥。客户端不会记录密钥路径。
5. 导出成功后，在 `<标识>-<版本号>/` 中核对 `.kplug` 和 `public.pem`。用下方 `check` 命令复核，或从「插件」页安装测试。点击「前往投稿」打开[官网投稿页](https://o0o0o0o0o0o0.xyz/submit)，按提示填写资料并选择这两个文件。按钮只打开网页，不会自动上传。**切勿上传私钥或整个工作目录。** 更多发布说明见[开发者指南](https://o0o0o0o0o0o0.xyz/developers)。

可视化导出当前支持 Android 工作流。参数随节点自动生成，编号对应包含分支在内的节点顺序。电量阈值保留数值。输入文字、图集标题、文案和商店搜索词仅保留参数名，使用者须在运行前填写所有这些字段。权限覆盖各分支和条件判断。超过插件的参数、调用次数、等待时长或包体限制时，请拆分流程再导出。

导出时不会包含所选云机和本机节点 ID。包里的应用名、包名、日志、控件条件和参数标签仍可读，发布前请移除敏感内容。可编辑的 `.flow.json` 会保留原始输入文字，适合自己保存和再次编辑。

## 用命令行打包可视化流程

下载的开发包已包含 `desktop/dist/workflow-runtime.cjs`，请跳过前两条命令。使用完整源码时需先联网安装依赖并构建。示例只用临时密钥。

```sh
npm --prefix desktop ci
npm --prefix desktop run build
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack-flow plugin-sdk/examples/battery-flow.flow.json org.example.power 1.0.0 "$work/private.pem" "$work/power.kplug"
node plugin-sdk/cli.cjs check "$work/power.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/power.kplug" "$work/public.pem" --params '{"power1":90}'
```

离线样例电量为 82%，阈值为 90% 时走「电量不足」分支。输出中的 `result: true` 表示流程顺利结束。若将阈值设为 101，宿主会拒绝越界参数。命令行与桌面端使用同一套流程编译器。

## 用 JavaScript 编写插件

在完整源码根目录运行，需要 Node.js 和 Python 3，无需额外安装 npm 包。以下示例在新目录中创建一次性测试密钥。正式发布请另行保管长期发布密钥，并备份私钥。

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
| `pack-flow <file.flow.json> <id> <version> <private.pem> <output.kplug>` | 从可视化模板生成参数、权限和限额，使用模板标题作为插件名称。需要先构建桌面端。 |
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

以下回归测试适用于完整仓库，请在项目根目录运行。第一条命令验证 SDK，第二条命令验证主机的[清单校验](../server/plugin_format.py)、[插件注册与授权](../server/plugin_registry.py)和执行流程。第三条命令验证桌面端编译、签名和密钥复用，需要先安装桌面端依赖。

```sh
node --test plugin-sdk/test_sdk.cjs
python3 -B -m unittest tests.test_plugin_format tests.test_plugin_runtime
node --test desktop/scripts/workflow-publisher.test.cjs
```

测试使用临时密钥，覆盖文件保护、包篡改、参数与权限拒绝、运行预算、真实 QuickJS 执行及已完成步骤恢复。无需真实设备。
