# Android proxy runtime

The independent proxy adapter uses Mihomo v1.19.30, upstream
<https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.30>, under GPL-3.0.
The two original Android archives and the upstream license are in
`resources/proxy/`. See the [corresponding source](https://github.com/MetaCubeX/mihomo/tree/v1.19.30).

Pinned Android ARM64 asset:
`mihomo-android-arm64-v8-v1.19.30.gz`

SHA256 compressed: `19afeb40fca190fc2e3906a4e3b87c74a0c2120626fd3cb3ae0cf4092cb780ad`

SHA256 executable: `94344144936968f25e7089bbeac2d87f3caf67574ba433511424724ad7435dad`

The Android x86_64 archive is `mihomo-android-amd64-v1.19.30.gz`.
Its compressed SHA-256 is `33aa898cb17b442531abbb9f7567e0e4a8e0542ee2f72f042b1a805f0b6ab1fe`.
The executable SHA-256 is `07f38978fae8067d110acdd78a02af6d37ef8b8719ef67d4f9c0d6c22b9e7781`.

The ARM64 runtime and a controlled local SOCKS5/TUN TCP roundtrip were tested
on an empty Android guest. A local test does not verify a commercial
proxy's credentials, actual public egress, UDP, DNS, or reboot persistence.

## Desktop video and control

The independent desktop viewer uses the existing [scrcpy 3.3.3](https://github.com/Genymobile/scrcpy/tree/v3.3.3)
relay. The position projection follows the upstream
[ControlMessageReader](https://github.com/Genymobile/scrcpy/blob/v3.3.3/server/src/main/java/com/genymobile/scrcpy/control/ControlMessageReader.java)
wire layout. The desktop decode path uses Electron WebCodecs. The host uses
[ReDroid](https://github.com/remote-android/redroid-doc) through the configured image profiles.

The MP4 recording path uses Mediabunny 1.66.8 under MPL-2.0. The
[published package with its corresponding TypeScript source](https://registry.npmjs.org/mediabunny/-/mediabunny-1.66.8.tgz)
contains the `src/` directory. See [the MPL text](desktop/public/licenses/mediabunny.txt).
The source license at the root applies only to the project's own covered
material. Each third-party component keeps its own license.

## Linux server distribution

The server installer includes the Android scrcpy-server 3.3.3 artifact by
Genymobile (Apache-2.0, license in `resources/scrcpy/LICENSE`), and
[ws 8.20.0](https://github.com/websockets/ws/tree/8.20.0) with its MIT license.
The optional ashmem installation uses the complete
[redroid-modules source archive](https://github.com/remote-android/redroid-modules/tree/1ec533fa82ecb2d34a45141a10fbc7b4d80c1d7a)
with its GPL license. The installer supplies a DKMS configuration using the
target kernel build directory. Android system images are pulled separately.

## Android 网络工具与 CA 证书

[构建脚本](tools/build-android-curl.py)使用 Android NDK 构建 curl 8.23.0 和 OpenSSL 3.5.9。curl 的版权与许可见 [CURL-COPYING](resources/net/CURL-COPYING)，OpenSSL 的 Apache-2.0 许可见 [OPENSSL-LICENSE.txt](resources/net/OPENSSL-LICENSE.txt)。

[ARM64 清单](resources/net/manifest.json)和 [x86_64 清单](resources/net-x86_64/manifest.json)记录了两个项目的上游源码包地址、源码包 SHA-256 及各架构的 curl 可执行文件摘要。两种架构使用同一份 `cacert.pem`，取自空白测试云机的 Android Conscrypt 系统信任库。清单中的 `ca_bundle_source` 和 `ca_bundle_sha256` 分别记录证书包来源与摘要。

## Android 原生接口与虚拟无线电

下列文件来自 Android Open Source Project（AOSP）。[Apache-2.0 许可全文](deploy/linux/Apache-2.0.txt)随源码提供，各组件的来源与校验记录如下。

| 组件 | 上游仓库与提交 | 来源与 SHA-256 清单 |
| --- | --- | --- |
| 传感器与通用 AIDL 接口 | `platform/hardware/interfaces` · `5688f7eb` | [native/aidl](native/aidl/provenance.json) |
| Binder NDK 头文件 | `platform/frameworks/native` · `2827a4a1` | [native/binder-ndk](native/binder-ndk/provenance.json) |
| Radio AIDL v4 接口 | `platform/hardware/interfaces` · `5688f7eb` | [native/radio-aidl](native/radio-aidl/provenance.json) |
| minradio 库与示例 | `platform/hardware/interfaces` · `5688f7eb` 下的 `radio/aidl/minradio` | [native/minradio](native/minradio/provenance.json) |

[无线电服务构建脚本](tools/build-radio-aidl.py)使用 `libminradio` 和项目的 [Radio AIDL 服务实现](native/radio_aidl_service.cpp)。[RadioNetwork.cpp](native/minradio/libminradio/network/RadioNetwork.cpp) 含本地修改，minradio 来源清单保留上游版本的摘要。核对本地版本时，请使用 [ARM64 构建清单](resources/radio-aidl/manifest.json)或 [x86_64 构建清单](resources/radio-aidl-x86_64/manifest.json)中的 `network_source_sha256`。

## Google 服务镜像

Android 16 安全中心的资源包基于 AOSP 原配置，沿用 Apache 2.0 许可。详见[来源和构建说明](resources/gms/README.md)与[许可](resources/gms/LICENSE)。

桌面端和 Linux 安装包均不附带 Google 服务 APK。启用「加入 Google 服务」后，目标主机按需读取 [MindTheGapps 16.0.0 ARM64 发布包](https://github.com/MindTheGapps/16.0.0-arm64/releases/tag/MindTheGapps-16.0.0-arm64-20261023_034858)，提取 Google Play 服务、Google 服务框架、Play 商店和相关配置。固定版本及校验值见[部署说明](deploy/linux/README.md#google-服务镜像)。

[MindTheGapps 许可说明](https://github.com/MindTheGapps/vendor_gapps/blob/9336b2ae858b0a5ca05f07925220face91aadfa7/LICENSE)将专有预编译文件单独列出，其余文件除另有说明外采用 GPL v2。Google 组件的使用和分发须另行获得相应授权。参阅 [Google 对 GMS 授权的说明](https://www.android.com/gms/)。镜像核验不授予分发权，也不代表设备已获 Google 认证。

## x86_64 上的 ARM64 转译

- [Digitalis Android 16 发行包](https://github.com/DigitalisX64/digitalis_prebuilts/releases/tag/android16-2026-11-23-246557a3) 来自 DigitalisX64，基于 AOSP Berberis。原始压缩包 SHA-256 为 `d9e7c41595be5b8a1e5b51ccb81d2d209d326eda3a6f885c794878409d202b7d`。原包中的 Apache-2.0 LICENSE、MANIFEST.txt、SOURCES.json 和逐文件 SHA256SUMS 随安装包保留。KILORAY 提取 APK 所需的库和链接器，在派生镜像调整 ReDroid 的启动属性，禁用宿主级 binfmt_misc 注册。
- [AOSP Android 16 QPR2 构建 15581820](https://ci.android.com/builds/submitted/15581820/aosp_cf_x86_64_only_phone-userdebug/latest) 的 `SYSTEM/apex/com.android.runtime.apex` 与该 Digitalis 包匹配。完整目标文件 ZIP SHA-256 为 `6b6f2f5fe17137061c45a9c429d3f5985f21a5496485949190bec225ac7beb2a`。未修改的 APEX SHA-256 为 `0d73fcc83094483ae7b4e4d5288de2955595085969d6b033c42699efc3a49354`。各组件的版权声明和许可随 APEX 内的 `assets/NOTICE.html.gz` 提供。基础镜像和其他派生镜像保持原运行库。
- [ReDroid](https://github.com/remote-android/redroid-doc) 版本清单见 [redroid-images.json](resources/redroid-images.json)。完整 Android 系统按用户选择下载。

### CentOS Stream 9 专用安装选项

- [redroid-modules-standalone](https://github.com/n3o4po11o/redroid-modules-standalone/tree/1c96ef80ffc6b82b01295c49b883b46d797a8284) 固定在 1c96ef80。安装时下载并校验源码，应用 deploy/linux/el9/kernel.patch 后在目标机编译。补丁适配 CentOS Stream 9 的内核回移接口、Binder 内存映射和 SELinux 调用。GPL v2 许可见 deploy/linux/el9/COPYING。
- deploy/linux/el9/init.rc 和 zygote.rc 来自 [ReDroid](https://github.com/remote-android/redroid-doc) Android 16 x86_64 纯 64 位镜像，平台摘要为 sha256:18eaf7058f1fbe17378106daa9c02936a7d293e71325db432462086854d9e9f0。Android Open Source Project，Apache License 2.0，见 deploy/linux/Apache-2.0.txt。安装时的派生配置移除写宿主 kernel 和 vm 参数的行，并为 Zygote 加载本项目的标签读取库。
- 缺失依赖时使用 Docker 官方 CentOS 仓库和 Google Android SDK Platform-Tools 37.0.3 的 Linux adb。安装器校验仓库配置及下载内容，未将这两种二进制打入发行包。

### JavaScript workflow runtime

`resources/automation/quickjs.cjs` and `quickjs.wasm` bundle quickjs-emscripten-core and @jitl/quickjs-wasmfile-release-sync 0.31.0 (MIT, including QuickJS). See `resources/automation/LICENSE.quickjs`. Package integrity hashes are pinned in `native/automation/package-lock.json`. Rebuild with `bash native/automation/build.sh` after installing the desktop build dependencies.
