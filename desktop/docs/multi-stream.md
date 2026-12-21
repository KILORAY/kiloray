# 多路 Android 投屏基准

在有图形会话的开发机上运行。先在仓库根目录和 `desktop` 各执行一次 `npm ci`，以下命令均在 `desktop` 目录执行。

## 离线自检

```sh
env -u ELECTRON_RUN_AS_NODE ./node_modules/.bin/electron scripts/verify-multi-stream.cjs --self-test 2
```

本地生成一路 480 × 854、目标 30 FPS 的动态 H.264，经过回环 WebSocket 分发给两路独立播放器。自检覆盖解码、绘制、触控和条码校验，不接触真实主机。在命令末尾加 `--round-robin` 可为每路启动独立的计数器、编码器和控制通道。加上 `--round-robin --drop-at 2` 可模拟丢失发往第二台的触控，预期第一台完成一次，第二台超时一次，程序以状态码 1 停止。

## 配对主机实测

只选同一台宿主机上的专用测试云机。按[测试应用说明](../../tools/touch-probe/README.md)在每台云机前台打开动态测试页，保持竖屏，暂停其他投屏和自动化。比较不同并发数时保持设备分辨率、帧率设置、画面和网络一致。建议从 480 × 854、30 FPS 开始。

将 `HOST` 设为主机地址，`IDS` 设为逗号分隔的完整 KILO 编号列表。默认只有第一台会收到屏幕中心触控。配对码通过标准输入传递，不写入命令行参数或结果。

```sh
ssh "root@${HOST:?}" 'kiloray pair' | env -u ELECTRON_RUN_AS_NODE ./node_modules/.bin/electron \
  scripts/verify-multi-stream.cjs --devices "${IDS:?}" --seconds 20 --samples 25
```

实测支持 1–32 台。默认同时连接所有设备。使用 `--stagger-ms 2000` 可每隔两秒开一路，限制为 0–8000 毫秒，全部收到画面后才开始共同预热与测量。每路首帧时间从各自发起连接算起。默认预热 1000 毫秒，测量 20 秒，触控 25 次，每次超时 2500 毫秒。用 `--warm-ms`、`--seconds`、`--samples` 和 `--timeout-ms` 调整。配对模式下可用 `--max-size 640` 将投屏长边限制为 640 像素，云机内分辨率保持不变。允许范围 128–4096，实际生效尺寸以返回的 `width` 和 `height` 为准。设置 `--samples 0` 只播放视频，不打开控制通道。

## 逐台轮换触控

添加 `--round-robin` 后，所有设备均须先显示稳定的测试条码。每次仅向一台发送触控，收到该台的计数变化后再轮到下一台。顺序与 `IDS` 一致。`--samples` 指所有设备合计的触控次数，请设为设备数的倍数以便比较。例如两台设备、30 次触控时每台各 15 次。

```sh
ssh "root@${HOST:?}" 'kiloray pair' | env -u ELECTRON_RUN_AS_NODE ./node_modules/.bin/electron \
  scripts/verify-multi-stream.cjs --devices "${IDS:?}" --round-robin --seconds 20 --samples 30
```

## 读结果

标准输出为一行 JSON，含云机编号。对外分享前请脱敏。退出码 0 表示流程完成，1 表示测量失败，2 表示参数错误。

- `streams[].fps` 按共同测量时段内 WebCodecs 解码并绘制的帧数计算。实际画面尺寸见 `width` 和 `height`。`intervalsMs` 给出帧间隔分位数、最大值和超过 100 毫秒的次数。测量时长见 `durationMs`，含启动和预热的总耗时见 `totalMs`。
- 每次按下前，目标云机需在两个新帧里显示相同的有效计数。只有计数加一的画面才算完成，63 后回到 0。`touch.p50Ms` 与 `touch.p95Ms` 从按下事件发出计到解码画布出现预期计数后的首个动画帧，不含显示器扫描。`touch.lossRate` 的分母为实际发送次数。条码不符或超时会中止测试，检查 `error` 和 `counters`。
- 轮换模式的 `touch` 保留全组统计，`touch.device` 为空。`touch.devices[]` 按设备分别列出计划次数、发送次数、完成次数、丢失次数、超时、P50、P95、成功样本 `samplesMs` 和计数轨迹 `counters`。顶层 `counters` 保留首台轨迹。`touch.sampleDevices` 按发送顺序列出设备编号，最后一次发送失败时可能比成功样本多一项。失败时可查看 `touch.failedDevice`。未收到触控的设备不计丢失，缺少样本的分位数为空。
