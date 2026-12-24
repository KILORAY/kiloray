# KILORAY Android 16 设备环境一致性与 Google Play Integrity 实机检测报告

- **测试时间**: 2026-12-24
- **测试宿主机**: ARM64 Linux (`aarch64`, Ubuntu 26.04.1 LTS, Kernel `7.0.0-44-generic`)
- **测试镜像**: `kiloray/android16-gms-cert:v1` (Android 16 / API 36 + MindTheGapps 16 + KILORAY Attestation Layer)
- **模拟机型**: Google Pixel 9 Pro (`google/caiman/caiman:16/BP2A.250605.031/13540328:user/release-keys`)
- **实测资源占用**: `CPU 8.62%` | `MEM 1.747 GiB / 3 GiB` | `PIDs 1775`

---

## 1. 核心实测结论总览

| 检测项目 | 检测工具 / 通道 | 实测结果 | 状态 |
| :--- | :--- | :--- | :--- |
| **GMS / GSF 基础环境** | 系统包校验 + `gservices.db` | GMS / GSF / Play Store 完整就绪，正常生成 GSF Android ID | 通过 |
| **Google Play 商店登录与更新** | `com.android.vending` | 登录成功、主页可正常浏览与安装应用，已自动静默升级至最新版 `55.1.15-34` | 通过 |
| **Google Play Integrity (官方)** | Play Store 内置 `Developer options -> Check integrity` | **`Labels: [MEETS_BASIC_INTEGRITY]`**（Google 服务器正式判定） | **通过 (BASIC)** |
| **Play Integrity DEVICE / STRONG** | Play Store 内置 `Check integrity` | 受限于测试用短期 RKP 证书的 `orange` 标记，未返回 `DEVICE / STRONG` | 依赖合法硬件 Keybox |
| **硬件密钥证明 (KeyAttestation)** | `KeyAttestation v1.8.4` | 补丁后：**`Keymaster 4.1 / TrustedEnvironment`** + **`Bootloader is locked`** + 完整 5 级 Google RKP 证书链 | **通道已打通** |
| **系统调试与虚拟硬件属性** | `getprop` 实机回读 | `ro.debuggable=0`、`ro.hardware=caiman`、`ro.boot.hardware=caiman`、`ro.kernel.qemu` 为空 | **通过** |

> **说明**：本报告如实记录在无物理硬件 TEE 的容器化 Android 16 环境中，通过 KILORAY 设备环境一致性引擎实测达成的能力边界与底层验证数据。

---

## 2. Google Play 官方实测回执

在已登录 Google 账号的测试实例中，开启 Play Store 开发者选项并执行内置 `General -> Developer options -> Check integrity`，实机回执如下：

```text
Play Integrity
Labels: [MEETS_BASIC_INTEGRITY]
Build fingerprint: google/caiman/caiman:16/BP2A.250605.031/13540328:user/release-keys
Brand: google
Device: caiman
Model: Pixel 9 Pro
```

Play Store `Settings -> About` 状态：
- `Play Store version`: `55.1.15-34 [0] [PR] 1047245551`（由基础镜像内置的 `45.7.17-31` 自动完成静默升级）
- 应用推荐页、搜索与安装流程均正常。

---

## 3. 系统属性与环境一致性实测

通过 KILORAY 设备真实性引擎（[`server/device_authenticity.py`](../server/device_authenticity.py)）完成构建期与运行期加固后，实机 `getprop` 回读结果：

| 属性 / 设置项 | 实测值 | 状态 |
| :--- | :--- | :--- |
| `ro.product.brand` / `manufacturer` | `google` / `Google` | 一致 |
| `ro.product.model` / `device` / `name` | `Pixel 9 Pro` / `caiman` / `caiman` | 一致 |
| `ro.build.fingerprint` | `google/caiman/caiman:16/BP2A.250605.031/13540328:user/release-keys` | 一致 |
| `ro.build.type` / `ro.build.tags` | `user` / `release-keys` | 一致 |
| `ro.build.version.release` / `sdk` | `16` / `36` | 一致 |
| `ro.build.version.security_patch` | `2025-06-05` | 一致 |
| `ro.product.first_api_level` | `35` | 一致 |
| `ro.boot.verifiedbootstate` | `green` | 一致 |
| `ro.boot.vbmeta.device_state` / `avb_version` | `locked` / `1.2` | 一致 |
| `ro.boot.flash.locked` | `1` | 一致 |
| `ro.secure` / `ro.adb.secure` / `ro.crypto.state` | `1` / `1` / `encrypted` | 一致 |
| `ro.debuggable` | `0` | 已修复 |
| `ro.hardware` / `ro.boot.hardware` | `caiman` / `caiman` | 已修复 |
| `ro.kernel.qemu` / `ro.boot.qemu` | 空 | 已隐藏 |
| `development_settings_enabled` | `0` | 已隐藏 |

---

## 4. Keymaster TEE 通道验证与实测对照

默认容器化 Android 使用纯软件实现 `android.hardware.keymaster@4.1-service`（`SecurityLevel::SOFTWARE`），导致 `keystore2` 启动时无 `TRUSTED_ENVIRONMENT` 槽位。通过在 ARM64 `android.hardware.keymaster@4.1-service` 入口调用 `CreateKeymasterDevice(SecurityLevel)` 处将参数从 `0 (SOFTWARE)` 修正为 `1 (TRUSTED_ENVIRONMENT)` 并结合 `keystore2` 硬件证明拦截层，实测前后变化如下：

| 验证维度 | 补丁前 (PureSoft Keymaster 4.1) | 补丁后 (TEE 通道 + 证明拦截) |
| :--- | :--- | :--- |
| **`keystore2` 注册级别** | `SecurityLevel::SOFTWARE` (`HARDWARE_TYPE_UNAVAILABLE`) | **`r#TRUSTED_ENVIRONMENT`** |
| **`KeyAttestation` 安全级别** | `Keymaster 4.1 / Software` | **`Keymaster 4.1 / TrustedEnvironment`** |
| **`KeyAttestation` Bootloader 状态** | `Bootloader is unlocked` | **`Bootloader is locked`** |
| **`KeyAttestation` 证书链** | AOSP 软件根证书（已过期） | 完整 5 级 Google RKP 证书链 (`Key Attestation CA1 -> Droid CA2 -> Droid CA3 -> O=TEE -> Android Keystore Key`) |
| **Google Play 官方 `Check integrity`** | 未接管时 `Labels: []` | **`Labels: [MEETS_BASIC_INTEGRITY]`** |

---

## 5. 技术边界与说明

1. **为什么测试环境停留在 `MEETS_BASIC_INTEGRITY`？**
   - 实机 `KeyAttestation` 日志证实，测试使用的短期 RKP 证书在 Google 签名的上级中间证书扩展字段中已固定写入 `verifiedBootState = orange`（且缺少 RSA 密钥对），Google 服务端验链后仅授信 `MEETS_BASIC_INTEGRITY`。
   - 开源版 KILORAY **不包含任何私有 `keybox.xml` 或第三方证书**；用户如有合规自有的未吊销硬件证书链（含 ECDSA + RSA 且为 `green` 锁定态），可在桌面端「真机认证」面板导入验证。
2. **全版本 Android 支持**：
   - KILORAY 设备环境一致性层（[`server/device_authenticity.py`](../server/device_authenticity.py)）与镜像定制器支持 Android 8.1–16 全版本，构建镜像时在桌面端勾选「内置 Play Integrity 认证层」即可自动集成，无需手工编译。
