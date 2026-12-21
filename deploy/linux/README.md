# 在 Linux 上部署 KILORAY

使用专用 Linux 主机运行设备。客户端通过同一个 HTTPS 入口完成配对、管理和投屏。默认端口为 TCP 17443。

## 主机条件

| 项目 | 要求 |
| --- | --- |
| 操作系统 | x86_64 或 ARM64，建议 Ubuntu 24.04。使用 systemd，启用配对服务需要 systemd 247 或更高版本 |
| 容器 | Docker Engine，建议 28 或更新版本。安装器通过本机 `/var/run/docker.sock` 访问 Docker |
| 内核 | Android 需要 Binder，部分镜像还需要 ashmem。主机需允许加载所需模块 |
| 服务依赖 | Python 3.10+、Node.js 18+（`/usr/bin/node`）、Bash、ADB、OpenSSL、kmod 和 mount。直连模式还需 ip 命令 |
| 权限与网络 | 安装时需要 root 权限。按需访问系统软件源和镜像仓库 |

**请在部署前安排维护时间。** Android 容器使用特权模式。安装器可通过 apt 或 dnf 补充依赖，加载网络及设备模块。未指定 `--no-pull` 时，若无法直连 Docker Hub，且主机上没有运行中的容器和已有的 `/etc/docker/daemon.json`，安装器可能新建镜像加速配置并重启 Docker。请事先审查[安装脚本](installer.py)并备份主机配置。

## 在线安装或升级

安装脚本和 Linux 安装包均从 GitHub Releases 下载。需要 curl、Bash 和 sha256sum。脚本会校验指定版本的 SHA-256。

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

以 root 运行时省略 sudo。在命令最后追加 `--check` 可以先验证环境。首次安装可交互选择局域网地址，或在末尾传入 `--host` 和主机地址。省略地址并直接回车将只启用本机服务。安装后执行 `sudo kiloray pair` 查看配对码。升级前请暂停正在运行的任务。

手动安装时，从同一版本下载 [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run) 和 [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run.sha256)，再按[首次安装](#首次安装)核对并运行。

仓库为私有时，匿名下载不可用。已有仓库读取权限的用户可以在目标主机运行 `gh auth login`，然后在空目录内执行以下命令。

```sh
gh release download v1.0.1 -R KILORAY/kiloray -p kiloray-linux.run -p kiloray-linux.run.sha256 && sha256sum -c kiloray-linux.run.sha256 && sudo bash ./kiloray-linux.run
```

## 生成安装包

在开发机的项目根目录执行以下命令。第一条命令在临时目录测试安装器和插件命令行，第二条命令生成安装包。

```sh
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
python3 -B deploy/linux/package.py
bash deploy/linux/bootstrap.sh --build v1.0.1
```

发布时将版本标签替换为所用 Release 标签。将生成的 `bootstrap.sh` 和 `kiloray-linux.run` 放在同一个 Release 中。

[打包器](package.py)按清单从 [server/](../../server/) 和 [tools/](../../tools/) 读取运行所需的 Python 文件。安装到 Linux 后，这些文件仍直接位于版本目录下。升级时无需手动移动文件或修改服务路径。

将 `desktop/artifacts/linux/kiloray-linux.run` 和同目录的 `kiloray-linux.run.sha256` 通过可信渠道上传到主机。安装包包含服务程序和配套资源，基础系统镜像单独拉取。生成安装包后重新打包 macOS 客户端，也可从「主机管理 → 添加主机 → 公网配对 → 保存 Linux 安装包」导出。

打包器默认读取 `resources/scrcpy/scrcpy-server` 和 `deploy/linux/vendor/ws-8.20.0.tgz`。构建环境可通过 `KILORAY_SCRCPY_SERVER` 指向匹配校验值的 3.3.3 服务文件，通过 `KILORAY_WS_DIR` 指向已核对来源的 ws 8.20.0 包目录。

## 首次安装

在目标 Linux 主机的安装包目录执行。先核对文件，再查看可用选项。

```sh
sha256sum -c kiloray-linux.run.sha256
bash ./kiloray-linux.run --help
```

以下示例中的 `cloud.example.com` 需替换为客户端可达的 IPv4 或域名。希望在局域网自动发现时，使用主机网卡实际持有的私有 IPv4。

```sh
sudo bash ./kiloray-linux.run --check --host cloud.example.com
```

`--check` 只检查现有环境，不安装缺少的依赖。新主机可能报告尚未安装 Docker、ADB 或内核模块。确认主机支持这些依赖后执行安装。

```sh
sudo bash ./kiloray-linux.run --host cloud.example.com
sudo kiloray status
sudo kiloray pair
```

首次安装默认准备 Android 16，并使用临时容器检查开机及桌面服务。检查后回收临时容器。在客户端「云机管理」手动创建第一台设备。

直接运行 `sudo bash ./kiloray-linux.run` 可按提示配置。首次安装留空地址时仅提供本机服务，之后可用 `--host` 启用配对。

### 安装选项

| 参数 | 行为 |
| --- | --- |
| `--host HOST --port 17443` | 公布可达的 IPv4 或域名并指定 HTTPS 端口。省略端口时使用 17443 |
| `--allow-client IP` | 需要直连地址及运行中的 firewalld。为指定客户端 IPv4 追加相应的 TCP 和局域网发现放行规则 |
| `--relay-only`、`--direct` | 配合 `--host` 选择[仅中继](relay.md)或直连模式，二者互斥 |
| `--android 14` | 指定要准备的 Android 版本，详情见下文 |
| `--with-ashmem` | 缺少对应设备时，预先使用 DKMS 构建兼容模块，需要匹配当前内核的开发包 |
| `--no-deps` | 跳过常规依赖安装，需预装运行依赖 |
| `--with-virtual-wifi` | 在专用主机启用虚拟 Wi-Fi。默认关闭，依赖和限制见下文 |
| `--no-pull` | 基础镜像必须已经在本机，仍可能访问系统软件源 |

未指定 `--with-ashmem` 时，镜像准备失败且宿主缺少 `/dev/ashmem` 也可能触发自动安装兼容模块和重试。请遵守主机的模块签名要求。

### 从开发机通过 SSH 部署 x86_64 主机

如果主机允许 root 直接登录、使用 firewalld，且客户端与 SSH 来源地址相同，可在项目根目录运行以下命令。将 `HOST_IP` 换为目标主机的 IPv4 字面量。

```sh
bash deploy/linux/setup-x86-linux-host.sh --ssh HOST_IP --check
bash deploy/linux/setup-x86-linux-host.sh --ssh HOST_IP
```

脚本从本地打包，通过 SSH 上传并校验，使用目标 IPv4 作为连接地址，为 SSH 来源 IPv4 配置放行规则。它要求 Android 16 的 ARM64 转译验证通过。需要其他镜像、域名或配对端口时，请使用上面的主机本地安装方式。

### CentOS Stream 9 专用配置

`--el9` 仅适用于 CentOS Stream 9、内核 `5.14.0-775.el9.x86_64`、SELinux Enforcing 且允许加载外部驱动的专用主机。脚本会校验驱动、编译模块并安装主机级 SELinux 策略，影响同域的其他进程。请先查看[专用安装脚本](el9/setup.sh)。

```sh
bash deploy/linux/setup-x86-linux-host.sh --ssh HOST_IP --el9 --check
bash deploy/linux/setup-x86-linux-host.sh --ssh HOST_IP --el9
```

若首次安装提示缺少内存压力统计 PSI，可在允许重启的维护窗口为第二条命令追加 `--reboot-if-needed`。符合条件时会写入 `psi=1` 并重启一次，SSH 将中断。重新连接后用 `sudo journalctl -fu kiloray-resume` 跟踪续装。已有部署、运行中的容器或不匹配的默认内核会阻止自动重启。

### 虚拟 Wi-Fi

仅在专用主机上按需使用 `--with-virtual-wifi`。预先安装 `iw`、`hostapd`、`dnsmasq`、`iptables`、`ip`、`nsenter`，确保已开启 IPv4 转发，且 `10.188.0.0/24` 可用、内核支持 `mac80211_hwsim` 且该模块尚未加载。只会分配由本服务创建并核对过的虚拟网卡。

升级时，若检测到原样保留的 1.0.1 热点脚本与服务单元，会取消旧版热点的开机自启，保留当前运行的服务。此时若同时启用新版热点，将在下次启动主机后生效。可通过 `systemctl status kiloray-wifi.service` 核对。


## 配对与网络

1. 在桌面客户端打开「主机管理 → 扫描」，选中待配对主机。跨网段或使用域名时，直接选择「添加主机 → 公网配对」。
2. 将 `sudo kiloray pair` 输出的完整配对码粘贴到客户端并配对。
3. 确认主机在线，打开「云机管理 → 新建」，选择目标主机和镜像。创建一台设备，等待启动后打开独立窗口检查画面与触控。

**配对码包含管理员访问凭据。** 请勿在截图、日志或工单中展示。移除主机只删除当前客户端的记录。凭据泄露时执行 `sudo kiloray rotate`，再为可信客户端重新配对。

- TCP 17443 或自定义 HTTPS 端口承载管理和投屏。仅允许可信客户端访问。云安全组、路由器转发及其他防火墙需单独配置。
- UDP 7678 用于同网段发现。安装器根据私有 IPv4 所在广播网卡配置发现网段。公网地址、域名、仅中继或仅本机模式不提供广播发现。不要把此端口转发到公网。
- 启用发现且运行 firewalld 时，未指定 `--allow-client` 会为发现网段增加 UDP 规则，TCP 访问仍取决于现有防火墙设置。客户端隔离、VPN 或广播过滤可能阻止扫描。
- 无需向公网开放内部 API、ADB 和独立投屏端口。安装器保留端口 5037、5038、18182、18194 和 18200–49999，不能用作 HTTPS 端口。

## 选择 Android 版本

可在安装时指定 Android 8.1 或 9–16。桌面端通过「系统镜像 → 导入镜像 → 在线镜像」选择主机支持的版本，也可导入可信的本地镜像文件或自定义 Docker 引用。可用版本见[镜像清单](../../resources/redroid-images.json)。镜像下载完成后，仍需验证其与实际内核、CPU 和应用的兼容性。

常规升级默认保留现有镜像目录。指定版本可增加镜像，不改变已有云机的系统。

```sh
sudo bash ./kiloray-linux.run --host cloud.example.com --android 14
```

### x86_64 主机与 ARM64 应用

| 转译模式 | 行为 |
| --- | --- |
| `--arm-translation auto` | 默认选项。在 x86_64 新装 Android 16 时尝试构建并验证 ARM64 转译镜像。失败时保留原生镜像 |
| `--arm-translation required` | 仅支持 Android 16 x86_64。转译验证失败会中止安装。SSH 脚本及 `--el9` 使用该模式 |
| `--arm-translation off` | 不准备内置转译镜像。不能与 `--el9` 同用 |

内置转译针对 APK 中的 ARM64 原生库，不能据此推断 ARM32 或所有应用都能运行。ARM64 主机使用原生镜像。需要重新准备或核验时，在空闲的 x86_64 主机上执行以下命令，将 `PROFILE` 替换为镜像配置名。

```sh
sudo kiloray x86 setup
sudo kiloray x86 verify --profile PROFILE
```

核验使用独立临时容器安装测试 APK 并检查原生库加载和 JNI 运算。镜像 ID 发生变化后需重新核验。已有可信且获得授权的自定义转译组件时，可参考[构建脚本](../../tools/build-x86-arm-image.py)的参数及目录要求。

## Google 服务镜像

默认安装包不附带 Google 服务 APK。仅在已获授权时使用「系统镜像 → 定制镜像 → 加入 Google 服务」并启用组件核验。不同架构和 Android 版本可用的组件包不同，Android 16 x86_64 要求指定的已验证转译镜像。使用自备镜像时可选择「核验预装 GMS」。

组件缓存位于 `/var/lib/kiloray/linux-runtime/gms-cache/`。固定版本、校验摘要及离线包命名规则见[组件下载与核验逻辑](../../server/gms_bundle.py)。请先查阅[第三方组件说明](../../THIRD_PARTY.md)。组件检查不覆盖账号登录或设备认证。

## iOS 实验性容器

当前安装流程仍会准备 Android 宿主环境。要试用 iOS，请在支持 LSE 的 ARM64 Linux 主机上使用 5.13 或更新内核。在「云机管理 → 新建 → iOS」检查内核、镜像、固件缓存和 H.264 状态。需要宿主机提供带 libx264 的 FFmpeg 才能使用 H.264 投屏。首次准备可能需要额外的网络流量和磁盘空间。

仅在具备相应授权时使用所需镜像和固件。创建快照、还原或克隆前先关机，按需另行备份。关机快照只保存设备数据，不包含实时运行内存。

## 运维与升级

| 命令 | 用途 |
| --- | --- |
| `sudo kiloray status` | 检查本机服务及已配置的 HTTPS 入口 |
| `sudo kiloray logs` | 查看近期服务日志 |
| `sudo kiloray pair` | 显示配对码 |
| `sudo kiloray rotate` | 更换证书和访问密钥 |
| `sudo kiloray restart` | 重启管理服务，投屏连接会短暂中断 |

升级前备份 `/var/lib/kiloray`、`/etc/kiloray`、相关 Docker 数据卷和自定义镜像。等待镜像构建、快照与备份任务结束后，在维护窗口重新执行新版安装包。安装程序位于 `/opt/kiloray/releases`，`/opt/kiloray/current` 指向当前版本。保留已有容器仍在挂载的发布目录。

若本机检查正常但客户端无法连接，依次核查主机地址、配对端口、防火墙和配对码。若创建成功却长时间停留在开机中，检查主机可用内存、Binder、ashmem 和服务日志。宿主内核升级后应再次核验设备启动及投屏。
