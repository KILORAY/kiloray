# 通过 FRP 连接 KILORAY

这是一种可选的部署方式。内网 Linux 主机主动连接你管理的 FRP 服务端。桌面端通过中继访问同一个 KILORAY HTTPS 入口，投屏和控制共用这一条连接。已有直连的主机可以继续用原来的配对方式。

## 准备

- 使用你有权管理的 FRP 服务端。下文以 `relay.example.com` 为例。DNS 必须指向中继，Linux 主机和客户端都要能访问这个地址。
- 本版使用 [frp v0.72.1](https://github.com/fatedier/frp/releases/tag/v0.72.1) 的 Linux ARM64 或 AMD64 客户端。服务端需要使用令牌认证、强制 TLS，并提供与上述主机名匹配的证书。按 [FRP TLS 配置说明](https://gofrp.org/en/docs/features/common/network/network-tls/) 设置服务端。控制端口示例为 7000，仅允许来源主机访问。只为该主机预留一个 TCP 转发端口，例如 17444，在防火墙上限制管理者来源地址。每台主机单独分配端口。
- 在 Linux 主机上准备服务端证书签发者的 PEM 公共 CA 文件，以及只含 FRP 令牌的文件，权限设为 600。令牌使用 24 到 256 位随机字母、数字或 `_.+/=-`。请勿复制服务端私钥。FRP 令牌和 KILORAY 配对码分开管理。
- 本地 HTTPS、FRP 控制端口与转发端口需各不相同。中继没有 HTTP 管理界面，也没有通用转发端口配置。只转发这台主机的 KILORAY HTTPS，不发布 ADB、Docker 或内部接口。

## 在内网主机安装

将下方地址和两个文件路径换成自己的。仅中继模式让 KILORAY 的 17443 端口只监听回环地址。已部署同一配对地址、需要保留直连时，可跳过第一步。需要安装内核兼容模块时参阅[部署说明](README.md)。

```sh
sudo bash ./kiloray-linux.run --host relay.example.com --relay-only
sudo kiloray relay configure --server-port 7000 --remote-port 17444 \
  --ca-file /root/relay-ca.pem --token-file /root/relay.token
sudo kiloray relay enable
sudo kiloray relay status
sudo kiloray relay pair
```

首次配置从 GitHub 下载指定版本，校验对应架构的 SHA-256 后只安装客户端和许可文件。离线时在 configure 命令后加 `--archive /root/frp_0.72.1_linux_arm64.tar.gz`，x86_64 主机选 amd64 文件。安装器本身不携带 FRP，也不会自动连接任何公共中继。

启动可能需要数秒。状态中 `enabled` 表示开机自启，`running` 表示有正在运行的客户端进程。只有中继端口能返回这台主机的配对证书、拒绝未认证访问，且本机管理服务正常时，才显示 `connected`。需保证 Linux 主机能回访中继端口。首次登录失败时查看 `sudo kiloray logs`。禁止将完整配对码发送给其他人。

在 KILORAY 的「主机管理 → 添加主机 → 公网配对」粘贴最后一条命令生成的配对码。在「远程连接」中可查看状态。启停只允许通过已配对的加密连接或主机本地管理命令执行。主机正常升级时保留已有设置。

## 关闭和更换

- `sudo kiloray relay disable` 会停止客户端并取消开机自启。经中继连接的桌面端将断开。仅中继模式下，重新上线需在主机执行 `sudo kiloray relay enable`。
- 停止中继不会撤销旧配对码，也不会关闭另行开启的直连。需要撤销旧码时执行 `sudo kiloray rotate`，再用 `sudo kiloray relay pair` 获取新码。
- 更换服务器地址或端口前先停用中继，按新地址重新运行安装和配置。显式选择 `--host 主机地址 --direct` 会恢复直连监听。省略监听方式时保留原设置。只向可信管理端放行直连端口。
- 远程桌面仅能切换已配置连接。端口、CA 和令牌由本机管理员设置，客户端表单不接收这些信息。
