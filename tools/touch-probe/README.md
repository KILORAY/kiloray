# Android 触控测试页

用于自有测试云机，支持 Android 11 及以上。应用在前台保持竖屏常亮，无需权限。中心条码记录触控次数，背景列表以 30 fps 为目标持续滚动。点击右上角 Reset 或重新启动可归零。

## 构建和启动

准备 JDK 17、Android SDK Platform 35、Build Tools 36.1.0、zip 和 OpenSSL。设置 `JAVA_HOME` 和 `ANDROID_HOME`。其他构建工具版本可通过 `BUILD_TOOLS_VERSION` 指定。以下命令在项目根目录执行，先把 `SERIAL` 设为目标设备的 ADB 序列号。

```bash
bash tools/touch-probe/build.sh
adb -s "${SERIAL:?}" install -r tools/touch-probe/artifacts/kiloray-touch.apk
adb -s "${SERIAL:?}" shell am start -S -W -n dev.kiloray.touchprobe/.MainActivity
```

每次构建使用新的临时测试签名，完成后删除密钥。重复测试可复用同一个 APK。若新构建与已安装的测试页签名不同，需要先从测试设备卸载旧版 `dev.kiloray.touchprobe`。

## 静态画面与首触

在启动命令末尾添加 `--ez static true` 可暂停背景动画，保留每次触控的计数变化。用多路测试的 `--samples 0` 先测静态保活，再用 `--seconds 24 --samples 8 --warm-ms 3000` 观察每次静置后的点击响应。低帧率是静态保活的预期行为，此时只检查计数、延迟与断流。重新执行上面不带该参数的启动命令可恢复滚动。

## 测触控响应

看到 `Touch  0` 后保持页面在前台，暂停其他操作。设置 `DEVICE_ID` 为对应云机的 KILO 编号，`PAIR_FILE` 为仅本人可读的配对码文件绝对路径。在已安装依赖的桌面客户端目录运行以下命令。

```bash
cd desktop
npm run test:latency -- --paired-live --device "${DEVICE_ID:?}" < "${PAIR_FILE:?}"
```

脚本默认点击 30 次，按下后只接受计数加一的画面，忽略列表滚动。P50 和 P95 统计从触控下发到客户端解码画布出现对应条码后的首个动画帧，不含显示器扫描时间。请同时查看超时次数和丢失率。
