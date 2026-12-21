<p align="center"><img src="desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <strong>简体中文</strong> ·
  <a href="docs/i18n/README.zh-TW.md">繁體中文</a> ·
  <a href="docs/i18n/README.en.md">English</a> ·
  <a href="docs/i18n/README.ja.md">日本語</a> ·
  <a href="docs/i18n/README.ko.md">한국어</a> ·
  <a href="docs/i18n/README.es.md">Español</a> ·
  <a href="docs/i18n/README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">在自己的 Linux 主机上运行云机，用一个桌面客户端管理设备、投屏和执行多机工作流。</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">官网</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">下载中心</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">插件市场</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">镜像市场</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**KILORAY 1.0.1**　Android 是主要运行平台，iOS 支持仍处于实验阶段。

**商业合作**　Telegram [@KilorayQAQ](https://t.me/KilorayQAQ)

| 你想做什么 | 从这里开始 |
| --- | --- |
| 首次安装并打开一台 Android 云机 | [快速部署](#快速部署) · [主机条件与安装参数](deploy/linux/README.md) |
| 无需写代码，给多台云机执行相同操作 | [第一次运行工作流](#第一次运行工作流) · [桌面操作手册](desktop/README.md) |
| 登录市场，在一组云机运行插件 | [托管插件](#在桌面端运行托管插件) · [市场账号](https://o0o0o0o0o0o0.xyz/creator) |
| 给新设备统一预装应用、桌面和配置 | [镜像定制](desktop/docs/images.md) · [Android 基础镜像](resources/redroid-images.json) |
| 开发一个可以安装和分发的插件 | [离线示例](#插件开发与安装) · [SDK](plugin-sdk/README.md) · [插件规范](plugin-standard/README.md) |
| 构建和调试项目 | [源码构建](#源码构建) · [验证与发行](#验证与发行) |

## 平台支持

| 项目 | Android | iOS 实验版 |
| --- | --- | --- |
| 主机 | x86_64 或 ARM64 Linux，Docker 与 Binder，部分镜像需要 ashmem | 支持 LSE 的 ARM64 Linux，内核 5.13 或更新，另需兼容的容器镜像和固件 |
| 设备 | ReDroid、定制镜像、克隆、备份、投屏和输入控制 | iDroid 容器、投屏、关机快照和克隆。快照不含运行内存，H.264 推流需要带 libx264 的 FFmpeg |
| 自动化 | 可视化节点、控件拾取、JavaScript 和签名插件 | 兼容脚本和插件可使用坐标点击、滑动、部分系统键及画面变化检测。暂不支持控件树和可视化流程 |

首次安装默认准备 Android 16。使用镜像配方前，请在目标主机上准备与配方版本和架构匹配的[基础镜像](deploy/linux/README.md#选择-android-版本)。x86_64 主机可尝试 Android 16 的 ARM64 应用转译，兼容性取决于应用及镜像。该转译功能不提供 iOS 运行环境。请先核对 [iOS 主机条件](deploy/linux/README.md#ios-实验性容器)。

## 快速部署

### 1. 准备一台主机和一台电脑

建议用独立的 Ubuntu 24.04 主机。需要 root 权限、systemd、Docker 和可用的内核模块。Android 容器以特权模式运行。安装器可能安装依赖、加载模块并重启 Docker，已有业务的主机请先备份并安排维护窗口。

从[GitHub Release](https://github.com/KILORAY/kiloray/releases/latest)获取所需文件。

| 文件 | 用途 |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | 适用于 Apple 芯片 Mac 的桌面客户端，使用临时签名，尚未经过 Apple 公证 |
| `KILORAY-1.0.1-win-x64-setup.exe` | Windows x64 桌面安装程序。安装程序未签名，请先核对 SHA-256，再打开安装向导 |
| `kiloray-linux.run` | Linux 安装器，支持 x86_64 和 ARM64，可直接在线安装 |
| `KILORAY-source.tar.gz` | 本地开发用的源码与 SDK。自行打包可参考 [Windows 构建说明](desktop/README.md#可选的-windows-构建) |

客户端默认跟随系统。在「设置 → 默认参数 → 界面语言」中可选择简体中文、繁体中文、英语、日语、韩语、西班牙语或巴西葡萄牙语。已打开的独立投屏窗口会同步切换，云机内部的语言设置保持不变。

### 2. 在 Linux 上安装

在目标服务器执行以下命令，从 GitHub Releases 获取安装脚本和安装包。脚本会校验对应版本的 SHA-256，校验通过后再安装。首次安装时选择客户端能访问的局域网 IPv4。升级会保留已有配对。

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

已登录 root 时省略 `sudo`。只检查环境时，在命令末尾追加 `--check`。手动安装请从 GitHub 下载 [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run) 和 [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run.sha256)。

<details>
<summary>手动校验和安装</summary>

将安装包和校验文件放在同一目录，执行以下命令。仅在输出 `kiloray-linux.run: OK` 或对应语言的成功提示后继续。

```sh
sha256sum -c kiloray-linux.run.sha256
```

确认后启动安装器。首次安装按提示填写客户端可以访问的主机地址。要自动发现，请填写主机网卡上的局域网 IPv4。留空只提供本机服务。

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

完成后执行 `sudo kiloray status` 查看服务和 HTTPS 入口，再用 `sudo kiloray pair` 获取配对码。配对码授予管理权限，请勿将它放入截图、日志、工单或 Git。需要无人值守部署时，见[安装选项和 SSH 部署](deploy/linux/README.md#安装选项)。

### 3. 配对，创建并验收第一台设备

1. 打开「主机管理 → 扫描」，在目标主机旁点「配对」。跨网段或使用域名时选「添加主机 → 公网配对」。粘贴整行配对码，点「配对」，确认主机在线。
2. 打开「云机管理 → 新建」，选择主机和已经准备好的 Android 镜像，数量先填 1。点击「创建云机」，等待设备启动。
3. 打开独立窗口，进入系统设置、滚动列表并返回桌面。关闭窗口再打开，确认能恢复画面和触控。完成单台验收后再增加数量。

默认管理和投屏使用 TCP 17443。UDP 7678 仅用于同网段发现。无需将内部 API 和 ADB 端口开放到公网。详见[配对与网络](deploy/linux/README.md#配对与网络)。

## 在桌面端运行托管插件

市场用户和开发者共用账号。邀请制期间，注册需要有效邀请码。

1. 在[开发者中心](https://o0o0o0o0o0o0.xyz/creator)按页面提示注册。桌面端打开「插件 → 托管插件」，点击右上角「登录市场」。
2. 选择作品，核对作者、版本与权限。可直接获取免费授权。市场账号与主机配对分开管理，浏览市场无需添加主机。
3. 选择已启动的云机，填写参数，确认本次设备权限后点击「一键运行」。客户端按授权并发数分批执行，单批最多同时执行 4 台。无需手动传递运行码。
4. 查看每台设备的进度、耗时和结果。托管服务会接收参数和获准的设备操作回执，请勿提交密码或密钥。完成后可退出市场账号，退出客户端也会清除本地登录状态。

已签名的离线插件仍可在「插件 → 本地插件」中安装和运行。

## 第一次运行工作流

在「自动化 → 工作流 → 模板」选择「相机启动检查」，预览步骤并创建副本。选择一台测试云机，打开实时画面并试跑。需要根据页面变化做判断时，从画面拾取控件，分别设置找到控件和等待超时后的动作。确认各分支后，再选中多台设备运行。

导出的 `.flow.json` 可继续编辑，文件不带目标设备。输入文字、日志与判断条件会保留，分享前请检查内容。导入上限为 128 KiB、64 个节点和 6 层嵌套。

**希望自己写逻辑时**，在「自动化 → 脚本编辑」中选择 Android 测试机。下面的脚本只读取电量，无需安装其他应用。

```js
const level = await step("读取电量", () => battery().level)
check(Number.isInteger(level), "未读到有效电量")
return { level, low: level < (params.min ?? 30) }
```

给两台设备分别设置参数 `{"min":30}` 和 `{"min":90}`。若两台电量均为 82，前者返回 `low: false`，后者返回 `low: true`。每台的步骤记录和返回值可以单独查看。输入 `openApp` 可按中文名选择已安装应用。详见[脚本、批量参数和异常恢复](desktop/docs/automation.md)。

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

在真实设备上运行前，由管理员在目标主机上[核对并信任发布者](docs/plugins.md#2-目标主机信任发布者)。打开「插件 → 本地插件」，选择主机，点击「安装插件」。选择已签名的插件包，输入已核对的发布者公钥指纹，点击「验签并安装」。运行前检查版本、设备、参数和本次权限。签名用于核对签名密钥与包内容完整性，插件行为需要单独验收。请勿分发私钥。

## 源码构建

建议在 macOS 或 Linux 开发机上使用 Node.js 22、npm 和 Python 3.10+。解压源码后进入含 `package.json` 的项目根目录。

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
python3 -B deploy/linux/package.py
npm --prefix desktop start
```

Linux 安装包及校验文件输出到 `desktop/artifacts/linux/`。macOS 上先生成 Linux 包，再执行 `npm --prefix desktop run package:mac`，生成的 `desktop/artifacts/KILORAY.app` 会内置该安装包。原生组件重编还需相应的 Android 工具链，常规构建使用随包提供的组件。

开发时可直接查看[桌面端](desktop/)、[主机服务](server/)、[工具脚本](tools/)和[测试](tests/)。部署脚本在 [deploy/](deploy/)，镜像构建文件在 [deploy/images/](deploy/images/)。在项目根目录运行 `./kiloray` 可启动桌面客户端。

## 验证与发行

在项目根目录运行以下离线检查。真实设备启动、摄像头取景、GPU 编码和多机容量需在目标硬件上另行验证。

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- 从解压目录运行 `python3 -B tools/export-source.py`，按[打包清单](tools/source-files.txt)生成 `artifacts/KILORAY-source.tar.gz` 和 SHA-256 文件。
- 从 Git 仓库准备发行时，审阅暂存内容后使用 `python3 -B tools/export-source.py --check-index`。检查会比对清单、暂存文件路径、内容和执行权限，发现差异就停止。清单变更需要人工审阅。

## 运维与排障

| 现象 | 优先检查 |
| --- | --- |
| 扫描找不到主机 | 检查网段、无线隔离和 UDP 7678。跨网段改用手动配对 |
| 主机在线但建机一直等待 | 执行 `sudo kiloray status` 和 `sudo kiloray logs`，核对可用内存、镜像架构、Binder 和启动队列 |
| 有快照但画面不更新 | 确认云机墙是否暂停或处于快照模式，再用独立窗口查看实时帧率。参考[多开与编码](desktop/docs/density.md) |
| 插件页没有可选主机 | 确认主机已配对、在线且支持插件 v1，再检查发布者是否已获信任 |
| 多机任务提示未确认回执 | 先核对原批次和设备状态，避免重复提交已生效的操作 |
| 配对码泄露 | 执行 `sudo kiloray rotate`，再为可信客户端重新配对 |

升级前备份 `/var/lib/kiloray`、`/etc/kiloray`、Docker 数据卷和自定义镜像。保留旧版安装包及仍被容器挂载的发布目录。插件可按摘要选回旧版本，已执行的设备操作需要单独处理。参阅[主机升级与恢复](deploy/linux/README.md#运维与升级)和[插件回退](docs/plugins.md#7-回退移除和撤销信任)。

## 许可与合作

本版自有材料适用 [KILORAY 源码许可协议 1.0](LICENSE)（`LicenseRef-KILORAY-1.0`）。协议第三条禁止 Anthropic 及其模型读写或修改受限材料，并禁止任何人通过 Claude、Claude Code 等工具让这些模型处理受限材料。分发时须保留版权声明和许可全文。

第三方组件和另行授权的材料沿用各自许可，详见 [NOTICE](NOTICE) 与 [THIRD_PARTY.md](THIRD_PARTY.md)。

如需讨论企业部署、插件合作或镜像适配，请通过 Telegram 联系 [@KilorayQAQ](https://t.me/KilorayQAQ)。
