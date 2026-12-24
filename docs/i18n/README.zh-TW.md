<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="README.en.md">English</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">在自己的 Linux 主機上執行 Android 雲端手機。使用 macOS 或 Windows 用戶端集中管理多台主機、即時投影並同步觸控。</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">官方網站</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">下載中心</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">外掛程式市集</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">映像檔市集</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**[KILORAY 1.0.4](https://github.com/KILORAY/kiloray/releases/tag/v1.0.4)**　主要支援 Android，iOS 支援仍在實驗階段。

Android 和 iOS 雲端手機現在分頁顯示。您可以在「任務中心」追蹤批次建立 Android 裝置的進度。同步觸控時，只需開啟主控 Android 裝置的投影視窗。

**商務合作**　Telegram [@KilorayQAQ](https://t.me/KilorayQAQ)

| 你想做什麼 | 從這裡開始 |
| --- | --- |
| 首次安裝並啟動 Android 雲端手機 | [快速部署](#快速部署) · [主機需求與安裝參數](../../deploy/linux/README.md) |
| 不寫程式，讓多台雲端手機執行相同操作 | [第一次執行工作流程](#第一次執行工作流程) · [桌面版操作手冊](../../desktop/README.md) |
| 登入市集並在多台雲端手機執行外掛程式 | [託管外掛程式](#在桌面版執行託管外掛程式) · [市集帳號](https://o0o0o0o0o0o0.xyz/creator) |
| 為新裝置預先安裝相同的應用程式，套用一致的主畫面配置與設定 | [匯入映像檔配方](#匯入映像檔配方) · [自訂映像檔](../../desktop/docs/images.md) · [Android 基礎映像檔](../../resources/redroid-images.json) |
| 開發可供安裝與散布的外掛程式 | [離線範例](#開發與安裝外掛程式) · [SDK](../../plugin-sdk/README.md) · [外掛程式規格](../../plugin-standard/README.md) |
| 建置專案與偵錯 | [從原始碼建置](#從原始碼建置) · [驗證與發行](#驗證與發行) |

## 支援的平台

| 項目 | Android | iOS 實驗版 |
| --- | --- | --- |
| 主機 | x86_64 或 ARM64 Linux，需具備 Docker 與 Binder，部分映像檔另需 ashmem | 支援 LSE 的 ARM64 Linux，核心版本須為 5.13 以上，另需相容的容器映像檔與韌體 |
| 裝置 | ReDroid、自訂映像檔、複製、備份、螢幕鏡像與輸入控制 | iDroid 容器、螢幕鏡像、關機狀態下的快照與複製。快照不含執行時的記憶體內容。H.264 串流需要支援 libx264 的 FFmpeg |
| 自動化 | 視覺化節點、選取畫面元件、JavaScript 與已簽署的外掛程式 | 相容的指令碼與外掛程式可按座標點選、滑動、操作部分系統按鍵及偵測畫面變化。目前尚未支援元件樹與視覺化工作流程 |

首次安裝時，安裝程式預設會準備 Android 16。在 x86_64 主機上，可試用 Android 16 的 ARM64 應用程式轉譯功能。相容性取決於應用程式與映像檔。這項轉譯功能無法提供 iOS 執行環境。如需使用 iOS，請先確認 [iOS 主機需求](../../deploy/linux/README.md#ios-实验性容器)。 iOS 的實驗性共用底盤模式暫不支援快照和複製。

## 快速部署

### 1. 準備一台 Linux 主機和一台電腦

建議使用專用的 Ubuntu 24.04 主機。你需要 root 權限、systemd、Docker，以及可用的核心模組。Android 容器會以特權模式執行。安裝程式可能會安裝相依套件、載入模組及重新啟動 Docker。若主機上已有其他服務運作，請先備份並安排維護時段。

請從[GitHub Release](https://github.com/KILORAY/kiloray/releases/latest)取得所需檔案。

| 檔案 | 用途 |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | 適用於搭載 Apple 晶片的 Mac。桌面版採用臨時簽章，尚未通過 Apple 公證 |
| `KILORAY-1.0.4-win-x64-setup.exe` | Windows x64 桌面版安裝程式。此安裝程式尚未簽署，請先核對 SHA-256，再開啟安裝精靈 |
| `kiloray-linux.run` | 支援 x86_64 與 ARM64 的 Linux 安裝程式，可線上安裝或複製到主機手動安裝 |
| `KILORAY-source.tar.gz` | 供本機開發使用的原始碼與 SDK。自行打包時可參閱 [Windows 建置說明](../../desktop/README.md#可选的-windows-构建) |

桌面版預設會沿用系統語言。在「設定 → 預設參數 → 介面語言」中，可選擇簡體中文、繁體中文、英語、日語、韓語、西班牙語或巴西葡萄牙語。已開啟的獨立螢幕鏡像視窗會同步切換語言，雲端手機內的語言設定則維持不變。

### 2. 在 Linux 上安裝

請在目標主機執行下列指令，從 GitHub Releases 取得安裝指令碼與安裝檔。核對指定版本的 SHA-256 後才會安裝。首次安裝時，請選擇桌面版可連線的區域網路 IPv4。升級會保留現有配對。

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

使用 root 登入時可省略 `sudo`。僅檢查環境時，在指令末尾加上 `--check`。手動安裝請從 GitHub 下載 [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run) 和 [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run.sha256)。

<details>
<summary>手動驗證與安裝</summary>

將安裝檔與校驗檔放在同一個目錄，執行下列指令。確認校驗成功後再繼續。

```sh
sha256sum -c kiloray-linux.run.sha256
```

確認相符後，啟動安裝程式。首次安裝時，依提示輸入桌面版能連線的主機位址。若要讓桌面版自動探索主機，請填入主機網路介面的區域網路 IPv4 位址。留白時僅允許從主機本機存取。

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

安裝完成後，執行 `sudo kiloray status` 確認服務狀態與 HTTPS 連線位址，再執行 `sudo kiloray pair` 取得配對碼。**`pair` 會顯示完整的管理員配對碼。** 請勿將配對碼放入螢幕截圖、記錄檔、客服工單或 Git。若要進行無人值守部署，請參閱[安裝選項與 SSH 部署](../../deploy/linux/README.md#安装选项)。

### 3. 配對主機，建立並驗證第一台裝置

1. 開啟「主機管理 → 掃描」，在找到的主機旁按一下「配對」。若主機位於其他網段，或你要使用網域名稱，請選「添加主機 → 公網配對」。貼上整行配對碼，按一下「配對」，確認目標主機已上線。
2. 開啟「雲端手機管理 → 新建」，選擇主機與已備妥的 Android 映像檔。數量先填 1，按一下「建立雲端手機」，等待裝置啟動。
3. 在獨立視窗中開啟雲端手機，進入系統設定，捲動清單後回到主畫面。關閉視窗再重新開啟，確認畫面與觸控功能都能恢復，再增加裝置數量。

主機管理與螢幕鏡像預設使用 TCP 連接埠 17443。UDP 連接埠 7678 僅用於探索同一網段的主機。內部 API 與 ADB 連接埠無須對網際網路開放。詳見[配對與網路](../../deploy/linux/README.md#配对与网络)。

## 在桌面版執行託管外掛程式

市集使用者和開發者共用帳號。註冊須提供有效的限時邀請碼。瀏覽市集無須配對主機，安裝桌面版與部署主機也無須邀請碼。

1. 請依照[開發者中心](https://o0o0o0o0o0o0.xyz/creator)的指示註冊。在桌面版開啟「外掛程式 → 託管外掛程式」，按一下右上角的「登入市集」。
2. 選擇外掛程式並核對發佈者、版本與權限。免費作品請按「免費取得」。其他作品請按「檢視授權」前往官網，取得授權後回到桌面版按「重新整理市集」，確認顯示「已授權」。
3. 需要操作裝置時，勾選已配對且上線的主機上正在執行的雲端手機，再勾選「允許這次使用」。無須裝置的外掛程式只要依提示選擇作業系統。設定參數後按「立即執行」，無須執行碼。桌面版會依授權額度分批處理，最多同時執行 4 台。
4. 查看每台裝置的進度、耗時與結果。託管服務會收到參數及已授權的裝置操作結果，請勿輸入密碼或金鑰。完成後可登出市集，結束桌面版程式也會清除本機的登入狀態。

已簽署的離線外掛程式仍可在「外掛程式 → 本機外掛程式」安裝及執行。

## 匯入映像檔配方

從[開發者指南](https://o0o0o0o0o0o0.xyz/developers)下載 `kiloray.json`。選好目標主機，在「系統映像 → 定制映像 → 打開配方」選取該檔案。配方若含 APK 或桌布等附件，請改用「打開構建包」選取整個資料夾。

若主機缺少指定的基礎映像檔，請按「下載並導入」。桌面版會核對摘要、Android 版本和架構。架構不符時請更換主機或配方。確認新映像檔的標籤後，按「打包並導入」。

## 第一次執行工作流程

在「自動化 → 工作流程 → 範本」選擇「相機啟動檢查」，預覽步驟後按一下「新增流程」建立副本。開啟「即時畫面」，選擇一台測試用的雲端手機，按一下「試跑」。若要根據畫面變化決定下一步，可按「選取元件」，在畫面上選取目標，再分別設定找到元件及等候逾時後要執行的動作。確認各分支都符合預期，再選取多台裝置執行。

匯出的 `.flow.json` 檔案仍可編輯，不含目標裝置資訊。檔案會保留輸入的文字、記錄訊息與判斷條件，分享前請先檢查內容。匯入檔案的大小上限為 128 KiB，最多可含 64 個節點，巢狀結構最深 6 層。

**想自行撰寫邏輯時**，請在「自動化 → 指令碼編輯」中選擇一台 Android 測試裝置。以下指令碼只會讀取電量，無須安裝其他應用程式。

```js
const level = await step("读取电量", () => battery().level)
check(Number.isInteger(level), "未读到有效电量")
return { level, low: level < (params.min ?? 30) }
```

在兩台裝置上分別設定參數 `{"min":30}` 和 `{"min":90}`。若兩台裝置的電量都是 82%，第一台會傳回 `low: false`，第二台則傳回 `low: true`。你可以分別查看每台裝置的步驟記錄和傳回值。輸入 `openApp` 即可依中文名稱選擇已安裝的應用程式。詳見[指令碼、批次參數與異常復原](../../desktop/docs/automation.md)。

## 開發與安裝外掛程式

在原始碼根目錄執行下列指令。只需 Node.js 和 Python 3，即可在模擬裝置上測試電量檢查外掛程式。暫存目錄中的私密金鑰僅供本次測試使用。

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

離線範例的電量固定為 82%，預期 `result` 中會包含 `{"level":82,"ok":false}`。這表示指令碼已成功執行，偵測到的電量低於門檻值。

要在實際裝置上執行前，請先由管理員在目標主機上[核對並信任發佈者](../../docs/plugins.md#2-目标主机信任发布者)。接著在桌面版的「外掛程式 → 本機外掛程式」頁面選擇主機，按一下「安裝外掛程式」。選取已簽署的套件，輸入已核對的「發佈者公開金鑰指紋」，再按「驗證簽章並安裝」。執行前請檢查版本、裝置、參數及本次授予的權限。簽章可用來核對簽署金鑰與套件內容的完整性，外掛程式的實際行為仍需另行驗證。請勿散布私密金鑰。

## 從原始碼建置

建議在 macOS 或 Linux 開發機上使用 Node.js 22、npm 和 Python 3.10 以上版本。解壓縮原始碼後，進入含有 `package.json` 的專案根目錄。

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
npm --prefix desktop start
```

在 macOS 上執行 `npm --prefix desktop run package:mac` 產生 `desktop/artifacts/KILORAY.app`。Linux 安裝檔可用 `python3 -B deploy/linux/package.py` 另行建置，輸出至 `desktop/artifacts/linux/`。配對視窗會透過 GitHub Releases 下載 Linux 安裝檔。一般建置會使用隨附的原生元件。若要重新編譯這些元件，還需要對應的 Android 工具鏈。

開發時可直接查看[桌面版](../../desktop/)、[主機服務](../../server/)、[工具指令碼](../../tools/)和[測試](../../tests/)。Linux 安裝程式會保留原有的執行路徑。

## 驗證與發行

在專案根目錄執行以下離線檢查。裝置能否正常啟動、相機能否即時預覽、GPU 編碼效能及可同時執行的裝置數量，都需在目標硬體上另行驗證。

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- 在解壓縮後的目錄執行 `python3 -B tools/export-source.py`，依照[打包清單](../../tools/source-files.txt)產生 `artifacts/KILORAY-source.tar.gz` 與對應的 SHA-256 檔案。
- 從 Git 儲存庫準備發行時，請先檢閱已暫存的變更，再執行 `python3 -B tools/export-source.py --check-index`。這項檢查會比對清單、已暫存檔案的路徑、內容與執行權限，發現差異就會停止。清單若有變更，需由人工檢閱。

## 維護與疑難排解

| 狀況 | 優先檢查項目 |
| --- | --- |
| 掃描時找不到主機 | 檢查網段、無線網路的用戶端隔離設定及 UDP 連接埠 7678。跨網段時請手動配對 |
| 主機已上線，但建立雲端手機的工作一直在等候 | 執行 `sudo kiloray status` 和 `sudo kiloray logs`，檢查可用記憶體、映像檔架構、Binder 及啟動佇列 |
| 看得到快照，但畫面沒有更新 | 檢查雲端手機總覽是否已暫停或處於快照模式，再開啟獨立視窗查看即時影格率。參閱[多台裝置與編碼](../../desktop/docs/density.md) |
| 本機外掛程式頁面沒有可選的主機 | 確認主機已配對、已上線，且支援外掛程式 v1，再檢查主機是否已信任發佈者 |
| 多台裝置的任務顯示尚未收到確認回覆 | 先核對原批次與裝置狀態，避免重複送出已生效的操作 |
| 配對碼外洩 | 執行 `sudo kiloray rotate`，再將可信任的用戶端重新配對 |

升級前，請備份 `/var/lib/kiloray`、`/etc/kiloray`、Docker 資料卷與自訂映像檔。保留舊版安裝檔，以及容器仍在掛載的發行版本目錄。你可以依雜湊值選回舊版外掛程式。若要還原外掛程式已在裝置上執行的操作，需另行處理。參閱[主機升級與復原](../../deploy/linux/README.md#运维与升级)和[外掛程式版本回復](../../docs/plugins.md#7-回退移除和撤销信任)。

## 授權與合作

本版本的自有內容適用 [KILORAY 原始碼授權條款 1.0](../../LICENSE)（`LicenseRef-KILORAY-1.0`）。第三條禁止 Anthropic 及其模型讀取、寫入或修改受限制的內容，也禁止任何人透過 Claude、Claude Code 等工具讓這些模型處理受限制的內容。散布時須保留著作權聲明與授權條款全文。

第三方元件及另行授權的內容仍適用各自的授權條款，詳見 [NOTICE](../../NOTICE) 與 [THIRD_PARTY.md](../../THIRD_PARTY.md)。

如需洽談企業部署、外掛程式合作，或讓映像檔支援特定環境，請透過 Telegram 聯絡 [@KilorayQAQ](https://t.me/KilorayQAQ)。
