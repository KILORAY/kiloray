<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <strong>English</strong> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">Run mobile devices on your own Linux hosts. Manage devices, stream their screens and run workflows across them from one desktop client.</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">Website</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">Downloads</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">Plugin marketplace</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">Image marketplace</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**KILORAY 1.0.1** · Android is the primary platform. iOS support is experimental.

**Business inquiries** · Contact [@KilorayQAQ](https://t.me/KilorayQAQ) on Telegram.

| Goal | Start here |
| --- | --- |
| Set up your first Android device | [Quick start](#quick-start) · [Host requirements and installer options](../../deploy/linux/README.md) |
| Run the same actions on several devices without writing code | [Run your first workflow](#run-your-first-workflow) · [Desktop guide](../../desktop/README.md) |
| Sign in to the marketplace and run a plugin on multiple devices | [Hosted plugins](#run-hosted-plugins-in-the-desktop-app) · [Marketplace account](https://o0o0o0o0o0o0.xyz/creator) |
| Give new devices the same apps, home screen and settings | [Customize an image](../../desktop/docs/images.md) · [Android base images](../../resources/redroid-images.json) |
| Build a plugin you can install and distribute | [Offline example](#develop-and-install-a-plugin) · [SDK](../../plugin-sdk/README.md) · [Plugin specification](../../plugin-standard/README.md) |
| Build and debug the project | [Build from source](#build-from-source) · [Testing and releases](#testing-and-releases) |

## Platform support

| Feature | Android | iOS (experimental) |
| --- | --- | --- |
| Host | x86_64 or ARM64 Linux with Docker and Binder. Some images also require ashmem. | ARM64 Linux with LSE support, kernel 5.13 or later, a compatible container image and firmware |
| Devices and video | ReDroid, custom images, cloning, backups, streaming and input control | iDroid containers, streaming, snapshots of powered-off devices and cloning. Snapshots exclude live memory. H.264 streaming requires FFmpeg with libx264. |
| Automation | Visual workflows, a UI element picker, JavaScript and signed plugins | Compatible scripts and plugins can tap coordinates, swipe, send selected system keys and detect screen changes. UI trees and visual workflows are unavailable. |

The installer prepares Android 16 by default. Before using an image recipe, prepare a [base image](../../deploy/linux/README.md#选择-android-版本) on the target host that matches the version and architecture in the recipe. On x86_64 hosts, you can try ARM64 app translation for Android 16. Compatibility depends on the app and image. Translation applies to Android apps only. For iOS, check the [iOS host requirements](../../deploy/linux/README.md#ios-实验性容器) first.

## Quick start

### 1. Prepare a Linux host and a desktop computer

We recommend a dedicated Ubuntu 24.04 host. You need root access, systemd, Docker and the required kernel modules. Android containers run in privileged mode. The installer may install dependencies, load modules and restart Docker. If the host already runs other services, back it up and schedule a maintenance window first.

Get the files you need from [GitHub Release](https://github.com/KILORAY/kiloray/releases/latest).

| File | Purpose |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | Desktop client for Macs with Apple silicon. The app uses an ad hoc signature and has not been notarized by Apple. |
| `KILORAY-1.0.1-win-x64-setup.exe` | Windows x64 desktop installer. The installer is unsigned. Check the SHA-256 digest before opening it. |
| `kiloray-linux.run` | Installer for x86_64 and ARM64 Linux. Install it online or copy the package to the host for manual installation. |
| `KILORAY-source.tar.gz` | Source and SDK for local development. See [building for Windows](../../desktop/README.md#可选的-windows-构建). |

The desktop app follows your system language by default. Choose **Settings → Defaults → App language** to switch between Simplified Chinese, Traditional Chinese, English, Japanese, Korean, Spanish and Brazilian Portuguese. This updates open device windows and leaves the language inside each device unchanged.

### 2. Install on Linux

In a terminal on the target host, run one of the commands below. You need curl, Bash and sha256sum. The installer downloads the package and checks its SHA-256 digest against the expected value for that release before installing. On first use, select a LAN IPv4 address the desktop client can reach. Upgrades preserve existing pairings.

**From the KILORAY website**

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://o0o0o0o0o0o0.xyz/install.sh) && sudo bash -c "$s" --
```

**Alternatively, from GitHub Releases**

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

If you are already signed in as root, omit `sudo`. Append `--check` to either command to check the environment without installing. You can also get the offline installer from [Downloads](https://o0o0o0o0o0o0.xyz/downloads).

<details>
<summary>Verify and install the package manually</summary>

Run this command from the directory containing the installer. Compare the entire SHA-256 digest with the one on the downloads page. For a local build, use the accompanying `.sha256` file. **Stop if the digests differ.**

```sh
sha256sum kiloray-linux.run
```

Once the digest matches, run the installer. On the first installation, enter a host address your desktop can reach. For automatic discovery, use the LAN IPv4 address assigned to the host’s network interface. Leave the address blank to allow local access only.

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

After installation, run `sudo kiloray status` to check the service and HTTPS endpoint. Run `sudo kiloray pair` to display the pairing code. **The complete pairing code printed by `pair` grants administrator access to the host.** Keep it out of screenshots, logs, support tickets and Git. For unattended deployment, see [installer options and SSH deployment](../../deploy/linux/README.md#安装选项).

### 3. Pair the host and verify your first device

1. Open **Hosts → Scan** and select **Pair** next to your host. For a different subnet or a domain name, choose **Add host → Internet pairing**. Paste the entire pairing code, select **Pair** and confirm the host is online.
2. Open **Cloud phones → New**. Select the host and a prepared Android image, set the quantity to 1 and select **Create cloud phone**. Wait for the device to start.
3. Open the device in its own window. Go to Android Settings, scroll through the list and return to the home screen. Close and reopen the window. Verify that video and touch input resume before adding more devices.

Management and streaming use TCP port 17443 by default. UDP port 7678 is for discovery on the same subnet only. You can keep internal API and ADB ports off the public internet. See [pairing and networking](../../deploy/linux/README.md#配对与网络).

## Run hosted plugins in the desktop app

1. Register in the [Developer center](https://o0o0o0o0o0o0.xyz/creator). In the desktop app, open **Plugins → Hosted plugins** and select **Sign in to market** in the upper right.
2. Choose a plugin and check its publisher, version and permissions. For a free plugin, select **Get for free**. Your marketplace account and host pairings are managed separately. You can browse the marketplace before adding a host.
3. Select the running devices, set the parameters, review the device permissions for this run and click **Run now**. The client queues devices in batches according to your license, with up to four devices running at once. There is no need to copy a run code.
4. Check progress, elapsed time and results for each device. The hosted service receives your parameters and the results of authorized device actions. Never enter passwords or private keys. You can sign out of the marketplace when finished. Quitting the desktop app also clears your local sign-in session.

Install and run signed offline plugins under **Plugins → Local plugins**.

## Run your first workflow

Open **Automation → Workflow → Templates** and select **Camera launch check**. Preview the steps and create a copy. Select one test device, open the live view and run a trial. To branch on a screen change, pick an element in the live view and define what happens when it appears or the wait times out. Test both branches before selecting multiple devices.

An exported `.flow.json` file remains editable and excludes target devices. It retains input text, log messages and conditions, so review the file before sharing it. Imports support up to 128 KiB, 64 nodes and 6 levels of nesting.

**To write your own logic**, open **Automation → Scripts** and select an Android test device. This script reads the battery level without installing any apps.

```js
const level = await step("Read battery level", () => battery().level)
check(Number.isInteger(level), "Could not read a valid battery level")
return { level, low: level < (params.min ?? 30) }
```

Set `{"min":30}` on one device and `{"min":90}` on another. If both report 82% battery, the first returns `low: false` and the second returns `low: true`. You can inspect each device’s step history and result separately. Type `openApp` to select an installed app by its Chinese name. See [scripts, per-device parameters and error recovery](../../desktop/docs/automation.md).

## Develop and install a plugin

Run these commands from the source root. You only need Node.js and Python 3 to test the battery check plugin on a simulated device. Use the private key in the temporary directory for this test only.

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

The offline example fixes the battery level at 82%. Expect `result` to contain `{"level":82,"ok":false}`. This means the script ran successfully and the battery level is below the threshold.

Before running the plugin on a real device, have an administrator [verify and trust the publisher](../../docs/plugins.md#2-目标主机信任发布者) on the target host. In **Plugins → Local plugins**, select the host and choose **Install plugin**. Select the signed package, enter the verified fingerprint of the publisher’s public key and choose **Verify and install**. Review the version, devices, parameters and permissions for this run. The signature lets you verify the package’s integrity against the publisher’s public key. Test the plugin’s behavior separately. Never distribute the private key.

## Build from source

We recommend Node.js 22, npm and Python 3.10 or later on a macOS or Linux development machine. After extracting the source archive, open the project root containing `package.json`.

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
python3 -B deploy/linux/package.py
npm --prefix desktop start
```

The Linux installer and checksum file appear in `desktop/artifacts/linux/`. On macOS, build the Linux installer first, then run `npm --prefix desktop run package:mac`. The resulting `desktop/artifacts/KILORAY.app` includes the installer. Standard builds use the supplied native components. Rebuilding them requires the corresponding Android toolchains.

Start with the [desktop client](../../desktop/), [host services](../../server/), [tools](../../tools/) or [tests](../../tests/). Find deployment scripts in [deploy/](../../deploy/) and image build files in [deploy/images/](../../deploy/images/). Run `./kiloray` from the project root to open the desktop client.

## Testing and releases

Run the offline checks from the project root. Verify device startup, camera previews, GPU encoding and multi-device capacity separately on your target hardware.

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- From an extracted source tree, run `python3 -B tools/export-source.py` to generate `artifacts/KILORAY-source.tar.gz` and its SHA-256 file from the [packaging manifest](../../tools/source-files.txt).
- For a release from a Git checkout, review your staged changes and run `python3 -B tools/export-source.py --check-index`. The check stops if the file list, staged paths, contents or executable permissions differ. Review changes to the file list manually.

## Operations and troubleshooting

| Symptom | What to check first |
| --- | --- |
| The scanner cannot find the host | Check the subnet, Wi-Fi client isolation and UDP port 7678. Pair manually across subnets. |
| The host is online but device creation stays queued | Run `sudo kiloray status` and `sudo kiloray logs`. Check available memory, image architecture, Binder and the startup queue. |
| Snapshots appear but the screen stays still | Check whether the device grid is paused or in snapshot mode. Open the device window to check the live frame rate. See [device density and encoding](../../desktop/docs/density.md). |
| No host appears under Local plugins | Confirm the host is paired, online and supports plugin v1. Then check whether the host trusts the publisher. |
| A batch reports an unconfirmed operation | Check the original batch and device state before retrying to avoid repeating an action that already took effect. |
| A pairing code was exposed | Run `sudo kiloray rotate`, then pair trusted clients again. |

Before upgrading, back up `/var/lib/kiloray`, `/etc/kiloray`, Docker volumes and custom images. Keep the previous installer and any release directories still mounted by containers. You can select an earlier plugin version by its digest. Review and undo any changes the plugin already made on each device separately. See [host upgrades and recovery](../../deploy/linux/README.md#运维与升级) and [plugin rollback](../../docs/plugins.md#7-回退移除和撤销信任).

## License and business inquiries

The [KILORAY Source License 1.0](../../LICENSE) (`LicenseRef-KILORAY-1.0`) governs KILORAY’s original material in this release. Section 3 prohibits Anthropic and its models from reading, writing or modifying Covered Material. It also prohibits anyone from allowing those models to process Covered Material through Claude, Claude Code or other tools. When distributing Covered Material or substantial portions of it, retain the copyright notice and the full license text.

Third-party components and separately licensed material retain their own terms. See [NOTICE](../../NOTICE) and [THIRD_PARTY.md](../../THIRD_PARTY.md).

For enterprise deployments, plugin partnerships or help adapting images, contact [@KilorayQAQ](https://t.me/KilorayQAQ) on Telegram.
