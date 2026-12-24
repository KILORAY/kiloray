<p align="center"><img src="https://raw.githubusercontent.com/KILORAY/kiloray/main/desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <strong>简体中文</strong> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.zh-TW.md">繁體中文</a> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.en.md">English</a> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.ja.md">日本語</a> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.ko.md">한국어</a> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.es.md">Español</a> ·
  <a href="https://github.com/KILORAY/kiloray/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center"><strong>一机万象。</strong><br>
在自己的 Linux 主机上运行 Android 云手机。用 macOS 或 Windows 客户端集中管理多台主机，实时投屏，同步触控。<br>
iOS 云机目前为实验功能，需要兼容的 ARM64 Linux 主机。</p>

<p align="center">
  <a href="docs/quickstart/README.md">图文教程</a> ·
  <a href="docs/quickstart/kiloray-setup.mp4">部署视频</a> ·
  <a href="#快速部署">快速部署</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">下载客户端</a> ·
  <a href="#平台支持">主机要求</a> ·
  <a href="docs/CHANGELOG.md">更新与计划</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/">官网</a>
</p>

## 从一台云机开始

第一次使用，先在 Linux 主机上[安装服务端](#快速部署)，再用桌面客户端配对主机、创建云机。**部署和配对无需市场账号或邀请码。**

**一台服务器可以同时运行多台云机。** 本次在同一台 ARM64 Linux 服务器上运行了 1 台 Android 和 1 台 iOS 云机，下图是两台设备同时投屏的画面。

**[跟着截图从 SSH 开始](docs/quickstart/README.md)** · **[部署实录 · 5 分 35 秒](docs/quickstart/kiloray-setup.mp4)**

[![Android 和 iOS 同时投屏，点击观看从 SSH 部署到自动化的完整视频](docs/quickstart/images/58-dual.webp)](docs/quickstart/kiloray-setup.mp4)

| 准备做哪一步 | 跟着实机画面操作 |
| --- | --- |
| 登录服务器 | [SSH 登录、下载与校验](docs/quickstart/README.md#ssh-登录与下载) · [安装服务和检查镜像](docs/quickstart/README.md#安装服务端) |
| 连接电脑 | [获取配对码](docs/quickstart/README.md#获取配对码) · [客户端公网配对](docs/quickstart/README.md#连接桌面客户端) |
| 创建云机 | [Android](docs/quickstart/README.md#创建-android-云机) · [iOS 环境准备](docs/quickstart/README.md#准备-ios-环境) · [iOS 建机](docs/quickstart/README.md#创建-ios-云机) · [Android 触控](docs/quickstart/README.md#打开投屏并测试触控) · [iOS 控制中心](docs/quickstart/README.md#检查-ios-投屏) |
| 第一次做自动化 | [用节点读取电量](docs/quickstart/README.md#运行可视化工作流) · [Android 电量判断](docs/quickstart/README.md#编写-javascript-自动化) · [iOS 控制中心脚本](docs/quickstart/README.md#编写-ios-自动化) |

### 更多用法

| 你想做什么 | 从这里开始 |
| --- | --- |
| 选择 Android 版本 | 默认安装 Android 16，也可[选择 Android 8.1 或 9–16](deploy/linux/README.md#选择-android-版本)，具体取决于镜像和主机兼容性 |
| 在一台电脑上操作多台云机 | [查看多机画面、选择主控云机、同步触控](#4-管理多台云机) |
| 让新设备带上相同的应用、壁纸和设置 | [导入镜像配方](#导入镜像配方) · [镜像定制](desktop/docs/images.md) · [镜像市场](https://o0o0o0o0o0o0.xyz/images) |
| 给多台 Android 云机做同一项检查 | [第一次运行工作流](#第一次运行工作流) · [桌面操作手册](desktop/README.md) |
| 使用或开发插件 | [插件市场](https://o0o0o0o0o0o0.xyz/plugins) · [运行托管插件](#在桌面端运行托管插件) · [离线示例](#插件开发与安装) · [SDK](plugin-sdk/README.md) · [插件规范](plugin-standard/README.md) |
| 构建和调试项目 | [源码构建](#源码构建) · [验证与发行](#验证与发行) |

**[v1.0.4](https://github.com/KILORAY/kiloray/releases/tag/v1.0.4)**　Android 和 iOS 分页管理，任务中心可追踪 Android 批量建机进度。同步触控时，Android 跟随设备只接收控制指令，无需逐台打开投屏窗口。[查看完整更新和下一步计划](docs/CHANGELOG.md)

## 平台支持

| 项目 | Android | iOS 实验版 |
| --- | --- | --- |
| 主机 | x86_64 或 ARM64 Linux，Docker 与 Binder，部分镜像需要 ashmem | 支持 LSE 的 ARM64 Linux，内核 5.13 或更新，另需兼容的容器镜像和固件 |
| 设备 | ReDroid、定制镜像、克隆、备份、投屏和输入控制 | iDroid 容器、投屏、关机快照和克隆。快照不含运行内存，H.264 推流需要带 libx264 的 FFmpeg |
| 自动化 | 可视化节点、控件拾取、JavaScript、多主机工作流和签名插件 | 支持零 OCR 原生 UIKit 控件树（预编译 `arm64 + arm64e` 动态库，开箱即用零编译）、坐标拾取兜底、滑动及画面变化检测 |

### 核心架构升级

- **Rust 高性能数据面（`server-rust/`）**（RK3588 ARM64 实机 `/proc/<pid>/smaps_rollup` 对照）：
  - `kiloray-gateway`：原生 Rust 公网 HTTPS / WebSocket 网关与局域网 UDP 发现，RK3588 实测常驻内存从 Node.js `public-gateway.cjs` 的 `41.1 MB RSS / 38.4 MB PSS` 降至 **`4.1 MB RSS / 2.7 MB PSS`**（PSS **-92.9%**，14.1x）。
  - `kiloray-android-relay`：原生 Rust Android scrcpy 3.3.3 投屏中继 + 纯 Rust WebRTC 传输（`POST /webrtc/offer` H.264 RTP + `control` DataChannel，桌面端 `webrtcTransport.ts` 支持 WebRTC 优先、2.5s 自动回退 WebSocket H.264），按需拉起与 12s 无观看者自动回收；RK3588 实测空载内存从 Node.js `stream-relay.cjs` 的 `63.6 MB RSS / 45.6 MB PSS` 降至 **`5.2 MB RSS / 3.8 MB PSS`**（PSS **-91.6%**，11.9x），承载 1 路完整 WebRTC DTLS/SRTP/SCTP Peer 后仅 **`8.8 MB RSS / 7.1 MB PSS`**，SDP Offer/Answer + ICE 收集耗时 **`210.0 ms`**；保留 `KILORAY_ANDROID_RELAY_ENGINE=node` 一键回退开关。
  - `kiloray-relay`：零拷贝 GOP 广播 iOS 视频中继，RK3588 实测空载仅 **`3.5 MB RSS / 2.1 MB PSS`**；内置弱网三档自适应降级（Normal → Weak 12fps/420k → UltraWeak 8fps/220k）与 RKMPP / VAAPI / NVENC 硬件编码自动探测，保留一键回退 Node.js 开关。
- **iOS 原生零 OCR 控件树（`server/ios-uitree/`）**：预编译 Universal Fat（`arm64 + arm64e`）动态库随发行包内置分发，Linux 宿主机一行命令部署即可使用，无需 macOS / Xcode 编译环境。
- **Android 8.1–16 设备环境一致性与体检**：支持全版本机型模板分区指纹对齐、安全补丁/VBMeta 属性一致性、运行时环境加固与桌面端可视化体检面板。详见 [Android 16 实机认证检测报告](docs/android-authenticity-report.md)。
- **多主机工作流与资源池**：支持自定义分组的本地加密资源池、多宿主机独立并发槽位调度、单文件 `.kiloray-flow.json` 模板导入导出、行级并发提交锁与异常隔离恢复。

首次安装默认准备 Android 16。x86_64 主机可尝试 Android 16 的 ARM64 应用转译，兼容性取决于应用及镜像。该转译功能不提供 iOS 运行环境。请先核对 [iOS 主机条件](https://github.com/KILORAY/kiloray/blob/main/deploy/linux/README.md#ios-实验性容器)。

## 快速部署

### 1. 准备一台主机和一台电脑

建议用独立的 Ubuntu 24.04 主机。需要 root 权限、systemd、Docker 和可用的内核模块。Android 容器以特权模式运行。安装器可能安装依赖、加载模块并重启 Docker，已有业务的主机请先备份并安排维护窗口。

从 [GitHub Releases](https://github.com/KILORAY/kiloray/releases/latest) 获取所需文件。

| 文件 | 用途 |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | 适用于 Apple 芯片 Mac 的桌面客户端，使用临时签名，尚未经过 Apple 公证 |
| `KILORAY-1.0.4-win-x64-setup.exe` | Windows x64 桌面安装程序。安装程序未签名，请先核对 SHA-256，再打开安装向导 |
| `kiloray-linux.run` | Linux 安装器，支持 x86_64 和 ARM64，可直接在线安装 |
| `KILORAY-source.tar.gz` | 本地开发用的源码与 SDK。自行打包可参考 [Windows 构建说明](https://github.com/KILORAY/kiloray/blob/main/desktop/README.md#可选的-windows-构建) |

客户端默认跟随系统。在「设置 → 默认参数 → 界面语言」中可选择简体中文、繁体中文、英语、日语、韩语、西班牙语或巴西葡萄牙语。已打开的独立投屏窗口会同步切换，云机内部的语言设置保持不变。

### 2. 在 Linux 上安装

在电脑上打开终端，将下文的 `cloud.example.com` 换成服务器的 IPv4 或域名，用自己的 SSH 账号登录。先核对主机密钥指纹，再按终端提示完成认证。

```sh
ssh root@cloud.example.com
```

![SSH 登录服务器并核对 Linux 架构](docs/quickstart/images/01-ssh.webp)

在服务器上选择下面的在线安装，或跟着[视频同款的下载与校验步骤](docs/quickstart/README.md#ssh-登录与下载)手动安装。在线脚本会校验对应版本的 SHA-256。公网直连时在 `--host` 后填写客户端可达的 IPv4 或域名，不带协议和端口。

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && bash -c "$s" -- --host cloud.example.com
```

以上命令按 root 登录编写。普通管理员将 `&& bash` 换为 `&& sudo bash`。只检查环境时，在命令末尾追加 `--check`。局域网自动发现需使用实际网卡上的私有 IPv4。手动安装请从 GitHub 下载 [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run) 和 [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run.sha256)。

![安装器依次校验文件、检查依赖、准备内核和验证 Android 启动](docs/quickstart/images/04-image.webp)

<details>
<summary>手动校验和安装</summary>

将安装包和校验文件放在同一目录，执行以下命令。仅在输出 `kiloray-linux.run: OK` 或对应语言的成功提示后继续。

```sh
sha256sum -c kiloray-linux.run.sha256
```

确认后启动安装器。以下命令指定地址并隐藏安装结束时的配对码。普通管理员在命令开头加 `sudo env`。若镜像开机检查明确要求 `/dev/ashmem`，按[兼容模块安装步骤](docs/quickstart/README.md#安装服务端)处理。

```sh
KILORAY_HIDE_PAIR=1 bash ./kiloray-linux.run --host cloud.example.com
```

</details>

看到「部署完成」后，执行 `kiloray status` 检查服务和 HTTPS 入口。暂停录屏和共享后，在服务器运行 `kiloray pair` 获取整行配对码。普通管理员请在这两条命令前加 `sudo`。**配对码授予管理权限，请勿将它放入截图、日志、工单或 Git。** 无人值守部署见[安装选项](deploy/linux/README.md#安装选项)。

![执行 kiloray status 核对服务和本地 TLS](docs/quickstart/images/06-status.webp)

### 3. 配对，创建并验收第一台设备

**连接主机**　打开「主机管理 → 添加主机 → 公网配对」，粘贴整行配对码，点击「配对」，确认目标主机在线。同网段也可先「扫描」，在目标主机旁点「配对」。

![粘贴完整配对码并配对](docs/quickstart/images/12-pair.webp)

**创建 Android 云机**　打开「云机管理 → Android → 新建」，选择主机和已经准备好的镜像，数量先填 1。保持自动启动开启，点击「创建云机」。在任务中心确认本批次已完成。

![选择 Android 镜像并创建一台云机](docs/quickstart/images/21-android-create.webp)

**创建 iOS 云机（可选）**　先[准备 ARM64 主机、镜像和投屏依赖](docs/quickstart/README.md#准备-ios-环境)，再打开「云机管理 → iOS → 新建」。本次实测选择 iPhone 14（`iPhone14,7`）、4 GB 和 15 Hz。首次启动要下载和解包固件，本次从创建到显示桌面约 28 分钟。[查看首启耗时与内存调整](docs/quickstart/README.md#检查-ios-投屏)

![iOS 建机时核对兼容性并选择 iPhone 14](docs/quickstart/images/16-capability.webp)

**检查投屏**　单击运行中的云机预览图，在独立窗口里打开设置、滚动列表并返回桌面。关闭窗口再打开，确认能恢复画面和触控。

![从独立窗口控制 Android 设置页面](docs/quickstart/images/27-android-settings.webp)

**试用 iOS 控制中心**　单击 iOS 预览图，在独立投屏窗口下方点圆圈旁的「控制中心」，再点圆形主页键收起。[查看开机和操作步骤](docs/quickstart/README.md#检查-ios-投屏)

![在 iOS 独立投屏窗口打开控制中心](docs/quickstart/images/56-ios-controls.webp)

默认管理和投屏使用 TCP 17443。UDP 7678 仅用于同网段发现。无需将内部 API 和 ADB 端口开放到公网。详见[配对与网络](https://github.com/KILORAY/kiloray/blob/main/deploy/linux/README.md#配对与网络)。

### 4. 管理多台云机

- **批量创建**　在「新建云机」里填写「数量」。Android 每批 1–12 台，iOS 每批 1–6 台，客户端会逐台提交 iOS 创建请求。实际能同时运行多少台取决于主机的 CPU、可用内存、磁盘性能和应用负载。建议先跑通一台，再分批增加。
- **查看设备**　在「云机管理」切换 Android 和 iOS。两个分页分别记住网格或列表视图以及卡片宽度。iOS 的共享底盘模式暂不支持快照和克隆。
- **打开投屏**　按 ⌘K 或 Ctrl+K，输入云机名称、设备 ID 或地址。选中运行中的云机，按回车打开独立窗口。
- **同步触控**　在 Android 或 iOS 的同一分页勾选至少两台运行中的云机，在「设备」栏选择「主控云机」，再点「群控同步」。在主控窗口点击或滑动，其他选中的云机会跟随操作。使用 iOS 群控时请保持从机投屏窗口连接。
- **批量运行脚本**　单机试跑通过后，进入「自动化 → 脚本编辑 → 批量运行」，勾选与脚本兼容的设备，将「每台主机并发」设为 1–3 台（默认 2 台），点「运行所选」。
- **跟踪建机进度**　通过右上角「任务中心」查看每批 Android 云机的创建进度。遇到连接中断，先核对已有设备，再对原批次点「重试」。
- **导入代理**　在「代理管理」里选择「批量导入」，从 TXT、CSV 或 JSON 读取节点。确认预览后再保存到分组。

## 在桌面端运行托管插件

市场用户和开发者共用账号。注册需要有效的限时邀请码。浏览市场无需配对主机，安装客户端和部署主机也无需邀请码。

1. 在[开发者中心](https://o0o0o0o0o0o0.xyz/creator)按页面提示注册。桌面端打开「插件 → 托管插件」，点击右上角「登录市场」。
2. 选择插件并核对作者、版本和权限。免费插件点击「免费获取」。其他插件点击「查看授权」前往官网，取得授权后回到客户端点击「刷新市场」，确认显示「已授权」。
3. 需要操作设备时，请确认主机已配对且在线，选择运行中的云机并勾选「允许本次使用」。无需设备的插件按提示选择系统即可。填写参数后点击「一键运行」，无需运行码。客户端按授权额度分批执行，最多同时运行 4 台。
4. 查看每台设备的进度、耗时和结果。托管服务会接收参数和获准的设备操作回执，请勿提交密码或密钥。完成后可退出市场账号，退出客户端也会清除本地登录状态。

已签名的离线插件仍可在「插件 → 本地插件」中安装和运行。

## 导入镜像配方

从[开发者指南](https://o0o0o0o0o0o0.xyz/developers)下载 `kiloray.json`。选好目标主机，依次点击「系统镜像 → 定制镜像 → 打开配方」，选择该文件。若配方带有 APK 或壁纸等附件，改用「打开构建包」选择整个目录。

若主机缺少配方指定的基础镜像，点击「下载并导入」。客户端会核对摘要、Android 版本和架构。架构不符时请更换主机或配方。核对新镜像标签后点击「打包并导入」。

## 第一次运行工作流

进入「自动化 → 可视化编排」（v1.0.4 客户端中叫「工作流」），打开「节点」，搜索并点击「读取电量」。点击「选择云机」，只勾选刚启动的一台 Android 云机，保存选择。点「运行 → 确认运行」，展开结果查看电量。[查看每一步截图](docs/quickstart/README.md#运行可视化工作流)

![在可视化编排中选择读取电量节点](docs/quickstart/images/32-battery.webp)

![展开运行结果，核对读取电量步骤和日志](docs/quickstart/images/38-logs.webp)

要检查应用启动，可在「可视化编排 → 模板」选择「相机启动检查」并创建副本。打开实时画面，选择一台测试云机试跑。需要根据页面变化做判断时，可从画面拾取控件，分别设置找到控件和等待超时后的动作。

导出的 `.flow.json` 可继续编辑，文件不带目标设备。输入文字、日志与判断条件会保留，分享前请检查内容。导入上限为 128 KiB、64 个节点和 6 层嵌套。

**希望自己写逻辑时**，在「自动化 → 脚本编辑」中选择 Android 测试机。下面的脚本只读取电量，无需安装其他应用。

```js
const level = await step("读取电量", () => battery().level)
check(Number.isInteger(level), "未读到有效电量")
return { level, low: level < (params.min ?? 30) }
```

点「参数」，先后用 `{"min":30}` 和 `{"min":90}` 各做一次「单机试跑」。若两次电量均为 82，前者返回 `low: false`，后者返回 `low: true`。想观察云机自动操作，可复制[视频里的完整脚本](docs/quickstart/README.md#编写-javascript-自动化)，它还会打开设置并返回桌面。更多用法见[脚本、批量参数和异常恢复](desktop/docs/automation.md)。

![在脚本编辑中编写自动化并选择试跑云机](docs/quickstart/images/41-code.webp)

## 插件开发与安装

在源码根目录执行以下命令。只需 Node.js 和 Python 3，即可用模拟设备测试电量巡检插件。临时目录里的私钥仅供这次测试使用。

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

离线样例电量固定为 82%，预期 `result` 包含 `{"level":82,"ok":false}`。这表示脚本运行成功，电量低于阈值。

在真实设备上运行前，由管理员在目标主机上[核对并信任发布者](https://github.com/KILORAY/kiloray/blob/main/docs/plugins.md#2-目标主机信任发布者)。打开「插件 → 本地插件」，选择主机，点击「安装插件」。选择已签名的插件包，输入已核对的发布者公钥指纹，点击「验签并安装」。运行前检查版本、设备、参数和本次权限。签名用于核对签名密钥与包内容完整性，插件行为需要单独验收。请勿分发私钥。

## 源码构建

建议在 macOS 或 Linux 开发机上使用 Node.js 22、npm 和 Python 3.10+。解压源码后进入含 `package.json` 的项目根目录。

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm run dev
```

在 macOS 上执行 `npm --prefix desktop run package:mac` 生成 `desktop/artifacts/KILORAY.app`。Linux 安装包单独运行 `python3 -B deploy/linux/package.py` 构建，输出在 `desktop/artifacts/linux/`。客户端配对窗口通过 GitHub Releases 下载 Linux 安装包。原生组件重编还需相应的 Android 工具链，常规构建使用随包提供的组件。

开发时可直接查看[桌面端](https://github.com/KILORAY/kiloray/tree/main/desktop/)、[主机服务](https://github.com/KILORAY/kiloray/tree/main/server/)、[工具脚本](https://github.com/KILORAY/kiloray/tree/main/tools/)和[测试](https://github.com/KILORAY/kiloray/tree/main/tests/)。部署脚本在 [deploy/](https://github.com/KILORAY/kiloray/tree/main/deploy/)，镜像构建文件在 [deploy/images/](https://github.com/KILORAY/kiloray/tree/main/deploy/images/)。在项目根目录运行 `./kiloray` 可启动桌面客户端。

## 验证与发行

在项目根目录运行以下离线检查。真实设备启动、摄像头取景、GPU 编码和多机容量需在目标硬件上另行验证。

```sh
PYTHONPATH=server:tools:tests python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
npm --prefix desktop run build
npm --prefix desktop run test:workspace
```

- 从解压目录运行 `python3 -B tools/export-source.py`，按[打包清单](https://github.com/KILORAY/kiloray/blob/main/tools/source-files.txt)生成 `artifacts/KILORAY-source.tar.gz` 和 SHA-256 文件。
- 从 Git 仓库准备发行时，审阅暂存内容后使用 `python3 -B tools/export-source.py --check-index`。检查会比对清单、暂存文件路径、内容和执行权限，发现差异就停止。清单变更需要人工审阅。

## 运维与排障

| 现象 | 优先检查 |
| --- | --- |
| 扫描找不到主机 | 检查网段、无线隔离和 UDP 7678。跨网段改用手动配对 |
| 主机在线但建机一直等待 | 执行 `sudo kiloray status` 和 `sudo kiloray logs`，核对可用内存、镜像架构、Binder 和启动队列 |
| 有快照但画面不更新 | 确认云机墙是否暂停或处于快照模式，再用独立窗口查看实时帧率。参考[多开与编码](https://github.com/KILORAY/kiloray/blob/main/desktop/docs/density.md) |
| 「本地插件」没有可选主机 | 确认主机已配对、在线且支持插件 v1，再检查发布者是否已获信任 |
| 多机任务提示未确认回执 | 先核对原批次和设备状态，避免重复提交已生效的操作 |
| 配对码泄露 | 执行 `sudo kiloray rotate`，再为可信客户端重新配对 |

升级前备份 `/var/lib/kiloray`、`/etc/kiloray`、Docker 数据卷和自定义镜像。保留旧版安装包及仍被容器挂载的发布目录。插件可按摘要选回旧版本，已执行的设备操作需要单独处理。参阅[主机升级与恢复](https://github.com/KILORAY/kiloray/blob/main/deploy/linux/README.md#运维与升级)和[插件回退](https://github.com/KILORAY/kiloray/blob/main/docs/plugins.md#7-回退移除和撤销信任)。

## 许可

本版自有材料适用 [KILORAY 源码许可协议 1.0](https://github.com/KILORAY/kiloray/blob/main/LICENSE)（`LicenseRef-KILORAY-1.0`）。协议第三条禁止 Anthropic 及其模型读写或修改受限材料，并禁止任何人通过 Claude、Claude Code 等工具让这些模型处理受限材料。分发时须保留版权声明和许可全文。

第三方组件和另行授权的材料沿用各自许可，详见 [NOTICE](https://github.com/KILORAY/kiloray/blob/main/NOTICE) 与 [THIRD_PARTY.md](https://github.com/KILORAY/kiloray/blob/main/THIRD_PARTY.md)。
