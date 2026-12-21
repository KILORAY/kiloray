# KILORAY（千曜）桌面端

**KILORAY — 一机万象。**

独立 Vue / Electron 客户端。界面沿用金属 K 的银灰与石墨色，跟随系统明暗外观。云机预览和投屏窗口按设备实际宽高比显示。

使用已有镜像可以直接新建云机。选择「系统镜像 → 定制镜像 → 打包并导入」可让支持该功能的目标主机直接构建新版本，无需手动运行脚本。详见[镜像定制与更换](docs/images.md)。

主机列表按实际主机标识和端口去重。同一主机同时通过本机地址和局域网地址连接时，优先保留可用的本机连接，设备分组随之迁移。

在项目根目录运行 `./kiloray` 或双击 `desktop/open-desktop.command`。命令支持 `--help` 和 `--version`。macOS 下在项目根目录执行 `npm --prefix desktop run package:mac`，生成 `desktop/artifacts/KILORAY.app`，供本机使用。此构建使用本地临时签名，未进行 Apple 公证。

从源码启动时建议使用 Node.js 22 或 24。若安装后提示 Electron 不完整，请切换至上述版本，在项目根目录执行 `npm --prefix desktop ci` 后重新构建。仅运行前端检查且无需 Electron 时可明确指定 `ELECTRON_SKIP_BINARY_DOWNLOAD=1`。

## 界面语言

在「设置 → 默认参数 → 界面语言」中选择简体中文、繁體中文、English、日本語、한국어、Español 或 Português (Brasil)。首次启动时按系统偏好选择语言，未匹配时使用英语。选择「跟随系统」可恢复自动选择。

切换后，主窗口和已打开的独立投屏窗口会一起更新。此设置保存在当前客户端，云机系统语言、脚本内容、控件匹配文字和设备名称保持原样。

To change the display language, open **Settings → Defaults → App language**. Your selection applies to the main window and all open device windows. It does not change the language inside the devices.

## 连接 Linux 主机

在目标服务器上按[主机安装说明](../deploy/linux/README.md#在线安装或升级)执行一行命令即可安装。手动安装时，在「主机管理 → 添加主机 → 公网配对」点击下载按钮，从 GitHub Releases 获取 Linux 安装包。请用同一版本的校验文件核对 SHA-256，再运行 `sudo bash ./kiloray-linux.run`。

安装时选择客户端可达的主机地址。执行 `sudo kiloray pair` 获取配对码，回到客户端粘贴完整配对码并确认。局域网主机也可以从「主机管理 → 扫描」进入配对。

## 本机服务与负载

macOS 项目内的应用启动时、系统唤醒时及运行期间每 20 秒检查本机服务。缺少服务时按 Lima、控制服务、网关的顺序启动，失败时逐步延长重试间隔。应用退出后保留正在运行的云机和服务。独立移走应用后缺少配套目录时，本机管理功能不可用。

从源码调试时，[本机服务管理器](../server/local_services.py)负责协调[控制服务](../server/server.py)和[网关守护进程](../server/host_services.py)。本机状态保存在项目根目录的 `state/`，Lima 实例位于 `outputs/kiloray-vm/`。

在「主机」查看 CPU、内存、交换空间、存储与启动排队状态。点击重启只重启本项目管理服务，投屏会短暂断开。备份、恢复或镜像操作进行中时禁止重启。服务日志记录本次会话的启动阶段，主机日志可筛选最近 500 条接口记录及脱敏的异常原因。网关重启后清空接口记录。

新建 Lima 虚拟机时，物理内存至少 16 GiB 的 Mac 默认分配 8 GiB，较小的主机分配 4 GiB。现有虚拟机保留自己的配置。首次准备时创建 4 GiB 交换文件并配置开机加载，已有交换文件会保留。批量启动按顺序执行，启动前预留 640 MiB，并按每台配置内存与 896 MiB 的较小值估算开机需求。可启动台数是即时估算，交换空间不计入容量。单台云机的内存上限独立生效。

## 预览与投屏

「自动化 → 工作流」可以选择多台在线 Android 云机，在节点库里添加动作和条件。切换横向和竖向布局，点「实时画面」后可从试跑云机拾取控件。「试跑」只针对当前预览云机，「运行」会先列出所选云机。流程与目标选择保存在本机。原有脚本和单机流程仍可单独编辑。

Android 独立窗口和自动化实时画面会向支持的主机申请合适的编码尺寸。默认主投屏上限 30 FPS。点击「投屏画质」查看实时帧率和触控到下一帧的统计，详见[性能测试说明](docs/density.md)。

云机墙支持快照、实时预览和暂停。实时自动模式优先预览可见的 4 台 Android 云机，操作独立窗口时保留 1 路其他设备的预览。点击「自动」可切换为「全部」。每路预览长边最多 384 像素，上限 8 FPS、目标码率 256 kbps。静止画面按实际变化更新，预览异常时回退到快照。投屏窗口支持 ⌘C、⌘V 和按住 ⌘ 或 Ctrl 滚动模拟双指缩放，工具栏会记住上次的开合状态与选项。MP4 录制只包含视频，累计编码数据达到 64 MiB 时自动进入保存流程。

## 插件和流程模板

左栏「插件」默认打开托管插件。点击「登录市场」，使用官网市场账号登录。未注册时可从登录窗口进入官网。选中插件后获取免费授权，勾选云机、核对参数和本次权限，点击「一键运行」。无需选择主机或粘贴运行码。设备列表会标明关机、主机需升级或平台不兼容等原因。可在批次内查看每台云机的结果，完成后关闭结果面板再发起下一次运行。切换页面时客户端继续执行，请保持客户端运行。

「插件 → 本地插件」用于[安装和运行签名插件](../docs/plugins.md)。使用「插件市场」在浏览器下载 `.kplug`，安装前核对发布者公钥指纹。主机列表只显示已配对、在线并报告支持插件 v1 的主机。

在「自动化 → 工作流 → 模板」可以打开内置模板或导入 `.flow.json`。输入参数后点「预览步骤」，检查每个分支，再新建流程。创建时不绑定设备，不自动运行。文案会保存到本机、导出文件以及提交任务的主机。

选择 Android 云机，打开「进入创作页」节点，可以向界面上标出的那台云机上传自己的照片或视频。若勾选多台，请逐台确认素材。图库扫描需要时间。运行中在云机上选择素材，并在默认 60 秒内进入编辑页。界面不匹配或已有其他草稿时，请先人工核对。发布前核对只检查当前页面。请自行确认内容标注、素材和可见范围后决定是否发布。Google Play 流程只预填应用名称。

## 开发与检查

在项目根目录打开终端，进入 `desktop/` 后运行客户端命令。

```sh
cd desktop
npm ci
npm run typecheck
npm run build
npm run test:ui
npm run test:languages
npm run test:phone
npm run test:flow
npm run test:latency -- --self-test
node --test scripts/*.test.cjs
npm start
```

`test:ui` 启动隔离 Electron 进程，拦截全部 HTTP 请求，使用示例数据验证界面。`test:languages` 在 11 个页面切换七种语言，并检查独立窗口、偏好记忆和跟随系统。`test:phone` 使用本地生成的画面，验证窗口尺寸、输入坐标、手势、剪贴板与录屏。`test:flow` 验证横竖布局、编辑条件、选择两台模拟云机、确认后提交以及保存选择。上述测试均不操作真实云机。产物位于 `artifacts/apple-design/`。

`npm run test:live-wall` 会连接本机 18182，对已经运行的 1 至 12 台云机检查截图、每台云机的实时预览、首台独立投屏和主机内存计数。加上 `-- --soak` 可每 5 秒采样一次，持续两分钟。检查会使用视频编码资源，不会启动或停止云机、发送输入或保存屏幕内容。匿名结果保存在 `artifacts/live/wall.json` 或 `wall-2min.json`。暗色或纯色应用可能触发亮度检查，静止画面也可能一直没有新帧。

设计说明与验收边界见 [docs/apple-design.md](docs/apple-design.md)。UI 重构不等于宿主接口与云机工作流已经完成验收。

## 可选的 Windows 构建

在 macOS 上进入 desktop 目录执行。打包脚本依赖 sips、Windows x64 的 Electron 运行包缓存和 NSIS 工具。
```sh
npm ci
npm install --no-save --package-lock=false electron-builder@25.1.8 resedit@1.7.2 @electron/asar@3.4.1 @electron/fuses@2.1.3
npm run package:win
```
