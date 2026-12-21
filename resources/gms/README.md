# Android 16 安全中心配置

`KiloraySafetyCenter.apk` 是仅含资源的静态覆盖包，目标为 `com.android.safetycenter.resources`。它在原有 `AndroidAdvancedSources` 组中增补 `AdvancedProtection` 动态数据源，限定包名 `com.google.android.gms` 和该版本 Play 服务在 API 36 上的签名证书 SHA-256。数据源收到状态后才显示。原有来源、设置及权限检查保持不变。覆盖包不含 Play 服务、可执行代码或私钥。

## 来源与许可

原始配置版权归 The Android Open Source Project 所有，年份为 2024，遵循 [Apache License 2.0](LICENSE)。覆盖包中的 XML 保留原版权声明并标出增补内容。ReDroid 系统包中的原始 XML 与 [AOSP 的 Android 16 配置](https://android.googlesource.com/platform/packages/modules/Permission/+/fd6db90f998351ae7896543bc08d730ecbbc4f12/SafetyCenter/Resources/res/raw-v36/safety_center_config.xml) 逐字节一致，SHA-256 为 `b9be733b1c6ef99ebd01888e772441cfbb2574598de54e20336fe4a3eb25c5fb`。

## 重新构建

构建使用 JDK 17、Android SDK Build Tools 36.1.0 和 Android 36.1 平台。输入为受支持的原版 ReDroid 16 镜像中 Permission APEX 的 `SafetyCenterResources.apk`。构建工具会验证输入文件和 XML，检查打包后的资源表，验证签名，并使用临时密钥签署本次产物。

```sh
python3 resources/gms/build-overlay.py /path/to/SafetyCenterResources.apk "$ANDROID_HOME"
```

每次重新签名都会产生新哈希。更换构建产物时，同步更新主机构建工具的哈希，使用新镜像和空白数据验收。切勿将临时签名的 APK 当作同包名的原地更新。

## 验证

1. 执行 `aapt2 dump resources KiloraySafetyCenter.apk`，确认配置项为 `(v36)`。仅凭文件路径包含 `raw-v36` 无法确认版本限定符。在构建工具 36.1.0 下，把最低 SDK 设置为 36 会使该限定符消失，原包中更具体的配置将按 [Android 资源选择规则](https://source.android.com/docs/core/runtime/rros#resolve-resources) 优先命中。清单将最低 SDK 设为 33，覆盖包仅定义 v36 资源，供已核验的 Android 16 基础镜像使用。
2. 启动新云机，核对 `dumpsys safety_center` 中安全中心已启用，配置同时包含原来的来源及新增的 `AdvancedProtection`。单看 `cmd overlay list` 中的启用状态无法证明服务已加载配置。
3. 分别检查首次开机、打开 Play 商店、重启后的 `logcat -b crash -d`，核对 Play 服务和 Play 商店是否崩溃。账号登录和设备认证需要另行验证。
