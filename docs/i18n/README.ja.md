<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a> ·
  <strong>日本語</strong> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">自前の Linux ホストでクラウド端末を運用できます。端末の管理、画面のミラーリング、複数端末でのワークフロー実行を、1 つのデスクトップアプリから行えます。</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">公式サイト</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">ダウンロード</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">プラグインマーケット</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">イメージマーケット</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**KILORAY 1.0.1**　主な対応プラットフォームは Android です。iOS への対応は実験段階です。

**法人のお問い合わせ・提携のご相談**　Telegram [@KilorayQAQ](https://t.me/KilorayQAQ)

| やりたいこと | 参照先 |
| --- | --- |
| 最初の Android 端末をセットアップする | [クイックスタート](#クイックスタート) · [ホストの要件とインストールオプション](../../deploy/linux/README.md) |
| コードを書かずに複数の端末で同じ操作を行う | [初めてのワークフロー](#初めてのワークフロー) · [デスクトップアプリの使い方](../../desktop/README.md) |
| ストアにサインインして複数の端末でプラグインを実行する | [ホスト型プラグイン](#デスクトップアプリでホスト型プラグインを実行する) · [ストアのアカウント](https://o0o0o0o0o0o0.xyz/creator) |
| 新しい端末のアプリ、ホーム画面、設定を統一する | [イメージのカスタマイズ](../../desktop/docs/images.md) · [Android ベースイメージ](../../resources/redroid-images.json) |
| インストールして配布できるプラグインを作る | [オフラインの実行例](#プラグインの開発とインストール) · [SDK](../../plugin-sdk/README.md) · [プラグイン仕様](../../plugin-standard/README.md) |
| プロジェクトをビルドしてデバッグする | [ソースからのビルド](#ソースからのビルド) · [テストとリリース](#テストとリリース) |

## 対応プラットフォーム

| 項目 | Android | iOS（実験段階） |
| --- | --- | --- |
| ホスト | x86_64 または ARM64 の Linux、Docker、Binder。一部のイメージには ashmem も必要です。 | LSE 対応の ARM64 Linux、カーネル 5.13 以降、互換性のあるコンテナイメージとファームウェア。 |
| 端末と画面配信 | ReDroid、カスタムイメージ、クローン、バックアップ、画面配信、入力操作。 | iDroid コンテナ、画面配信、電源を切った状態でのスナップショット、クローン。スナップショットには実行時のメモリは含まれません。H.264 配信には libx264 対応の FFmpeg が必要です。 |
| 自動化 | ビジュアルワークフロー、画面上の UI 要素の選択、JavaScript、署名済みプラグイン。 | 対応するスクリプトやプラグインで、座標指定のタップ、スワイプ、一部のシステムキーの送信、画面の変化の検出ができます。UI ツリーとビジュアルワークフローには未対応です。 |

初回インストールでは、既定で Android 16 が用意されます。イメージのレシピを使う前に、レシピで指定したバージョンとアーキテクチャに合う[ベースイメージ](../../deploy/linux/README.md#选择-android-版本)を対象ホストに用意してください。x86_64 ホストの Android 16 では、ARM64 アプリのバイナリ変換を試せます。互換性はアプリとイメージに依存します。変換の対象は Android アプリに限られます。iOS を使う場合は、先に [iOS のホスト要件](../../deploy/linux/README.md#ios-实验性容器)を確認してください。

## クイックスタート

### 1. Linux ホストと操作用のパソコンを用意する

Ubuntu 24.04 の専用ホストを推奨します。root 権限、systemd、Docker、必要なカーネルモジュールが必要です。Android コンテナは特権モードで動作します。インストーラーが依存パッケージの導入、モジュールの読み込み、Docker の再起動を行うことがあります。ほかのサービスが稼働中の場合は、あらかじめバックアップを取り、メンテナンス時間を確保してください。

[GitHub Release](https://github.com/KILORAY/kiloray/releases/latest)から必要なファイルを入手します。

| ファイル | 用途 |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | Apple シリコン搭載 Mac 用のデスクトップアプリ。アドホック署名済みですが、Apple の公証は受けていません。 |
| `KILORAY-1.0.1-win-x64-setup.exe` | Windows x64 用のデスクトップアプリのインストーラー。未署名です。実行する前に SHA-256 を照合してください。 |
| `kiloray-linux.run` | x86_64 と ARM64 に対応した Linux 用インストーラー。オンラインで実行するか、対象ホストにコピーして手動で実行します。 |
| `KILORAY-source.tar.gz` | ローカル開発用のソースコードと SDK。自分でビルドする場合は [Windows 版のビルド手順](../../desktop/README.md#可选的-windows-构建)を参照してください。 |

デスクトップアプリの表示言語は、既定では OS の設定に従います。**設定 → デフォルト設定 → 表示言語** で、簡体字中国語、繁体字中国語、英語、日本語、韓国語、スペイン語、ポルトガル語（ブラジル）から選べます。開いている端末ウインドウにも変更が反映されます。各端末内の言語設定は変わりません。

### 2. Linux にインストールする

対象ホストで次のコマンドを実行します。GitHub Releases からスクリプトとパッケージを取得し、該当バージョンの SHA-256 を確認してからインストールします。初回はデスクトップアプリから接続できる LAN の IPv4 アドレスを選択します。更新時には既存のペアリングが維持されます。

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

root の場合は `sudo` を省略します。環境の確認だけを行う場合は末尾に `--check` を追加します。手動でインストールする場合は GitHub から [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run) と [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.1/kiloray-linux.run.sha256) をダウンロードしてください。

<details>
<summary>手動で検証してインストールする</summary>

インストーラーとチェックサムファイルを同じディレクトリに置き、次のコマンドを実行します。検証に成功した場合のみ続行してください。

```sh
sha256sum -c kiloray-linux.run.sha256
```

一致を確認したら、インストーラーを実行します。初回は、案内に従ってパソコンから接続できるホストのアドレスを入力します。自動検出を使う場合は、ホストのネットワークインターフェースに割り当てられた LAN 内の IPv4 アドレスを指定します。空欄にするとホスト自身からしか接続できません。

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

完了後、`sudo kiloray status` でサービスの稼働状況と HTTPS 接続先を確認し、`sudo kiloray pair` でペアリングコードを表示します。 **`pair` が表示するペアリングコードの全文を知る人は、ホストに管理者権限でアクセスできます。** スクリーンショット、ログ、サポートチケット、Git にコードを残さないでください。無人インストールについては[インストールオプションと SSH 経由のデプロイ](../../deploy/linux/README.md#安装选项)を参照してください。

### 3. ホストをペアリングし、最初の端末で動作を確認する

1. **ホスト → 検索** で見つかった対象ホストの **ペアリング** をクリックします。サブネットが異なる場合やドメイン名を使う場合は **ホストを追加 → インターネット接続** を選びます。ペアリングコードを 1 行すべて貼り付け、**ペアリング** をクリックして対象ホストがオンラインになったことを確認します。
2. **クラウド端末 → 新規** を開きます。ホストと用意した Android イメージを選び、台数を 1 に設定し、**クラウド端末を作成** をクリックして起動を待ちます。
3. 端末を別ウインドウで開きます。Android の設定画面でリストをスクロールし、ホーム画面に戻ります。ウインドウを一度閉じて開き直し、映像とタッチ操作が復帰することを確認してから台数を増やしてください。

管理と画面配信には既定で TCP 17443 を使用します。UDP 7678 は同じサブネット内での検出専用です。内部 API と ADB のポートをインターネットに公開する必要はありません。詳しくは[ペアリングとネットワーク](../../deploy/linux/README.md#配对与网络)を参照してください。

## デスクトップアプリでホスト型プラグインを実行する

マーケットの利用者と開発者は共通のアカウントを使います。招待制の期間中は登録に有効な招待コードが必要です。

1. [開発者センター](https://o0o0o0o0o0o0.xyz/creator) の案内に従って登録します。デスクトップアプリで **プラグイン → ホスト型プラグイン** を開き、右上の **ストアにサインイン** をクリックします。
2. プラグインを選び、発行元、バージョン、権限を確認します。無料のプラグインは **無料で入手** からライセンスを取得できます。ストアのアカウントとホストのペアリングは別々に管理されます。ホストを追加する前でもストアを閲覧できます。
3. 起動済みの端末を選択し、パラメーターを設定します。今回付与する端末の権限を確認し、**今すぐ実行** をクリックします。アプリはライセンスの同時実行数に応じて端末をグループに分け、最大 4 台ずつ処理します。実行コードの入力は不要です。
4. 端末ごとに進捗、経過時間、結果を確認できます。パラメーターと許可した端末操作の結果はホスティングサービスに送信されます。パスワードや秘密鍵は入力しないでください。作業後はストアからサインアウトできます。アプリを終了した場合も、このパソコンのログイン状態は解除されます。

署名済みのオフラインプラグインは **プラグイン → ローカルプラグイン** でインストールして実行できます。

## 初めてのワークフロー

**自動化 → ワークフロー → テンプレート** で **カメラ起動確認** を選び、手順をプレビューしてコピーを作成します。テスト端末を 1 台選び、ライブ画面を開いて試しに実行します。画面の変化に応じて処理を分岐させるには、ライブ画面で UI 要素を選び、要素が見つかった場合と待機がタイムアウトした場合の動作をそれぞれ設定します。両方の分岐を確認してから、複数の端末を選んで実行してください。

書き出した `.flow.json` は引き続き編集できます。対象端末の情報は含まれませんが、入力テキスト、ログメッセージ、分岐条件は残ります。共有前に内容を確認してください。読み込み時の上限は 128 KiB、64 ノード、ネスト 6 階層です。

**自分で処理を書く場合** は **自動化 → スクリプト** で Android のテスト端末を選びます。次のスクリプトは追加のアプリをインストールせずにバッテリー残量を読み取ります。

```js
const level = await step("Read battery level", () => battery().level)
check(Number.isInteger(level), "Could not read a valid battery level")
return { level, low: level < (params.min ?? 30) }
```

1 台目のパラメーターを `{"min":30}`、2 台目を `{"min":90}` に設定します。どちらのバッテリー残量も 82% なら、1 台目は `low: false`、2 台目は `low: true` を返します。ステップの履歴と戻り値は端末ごとに確認できます。`openApp` と入力すると、インストール済みのアプリを中国語名で選べます。詳しくは[スクリプト、端末別のパラメーター、エラーからの復旧](../../desktop/docs/automation.md)を参照してください。

## プラグインの開発とインストール

ソースツリーのルートで次のコマンドを実行します。Node.js と Python 3 があれば、模擬端末でバッテリー残量のチェック用プラグインをテストできます。一時ディレクトリの秘密鍵は今回のテストにのみ使用してください。

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

このオフラインの例ではバッテリー残量が 82% に固定されています。`result` に `{"level":82,"ok":false}` が含まれていれば想定どおりです。スクリプトは正常に実行され、残量がしきい値を下回っていることを示しています。

実際の端末で実行する前に、管理者に対象ホストで[発行元の確認と信頼設定](../../docs/plugins.md#2-目标主机信任发布者)を依頼します。**プラグイン → ローカルプラグイン** で対象ホストを選んでから **プラグインを追加** をクリックし、署名済みパッケージを選びます。照合済みの **発行元の公開鍵の指紋** を入力し、**署名を確認してインストール** をクリックします。実行するバージョン、対象端末、パラメーター、今回付与する権限を確認してください。発行元の公開鍵で署名を検証すると、パッケージの完全性を確認できます。プラグインの動作は別途テストしてください。秘密鍵は決して配布しないでください。

## ソースからのビルド

開発環境には macOS または Linux と、Node.js 22、npm、Python 3.10 以降を推奨します。ソースのアーカイブを展開し、`package.json` があるプロジェクトのルートに移動します。

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
python3 -B deploy/linux/package.py
npm --prefix desktop start
```

Linux 用インストーラーとチェックサムファイルは `desktop/artifacts/linux/` に出力されます。macOS では先に Linux 用インストーラーをビルドし、その後 `npm --prefix desktop run package:mac` を実行します。生成される `desktop/artifacts/KILORAY.app` には Linux 用インストーラーが含まれます。通常のビルドでは同梱のネイティブコンポーネントを使用します。これらを再ビルドする場合は対応する Android ツールチェーンが必要です。

開発にあたっては、[デスクトップアプリ](../../desktop/)、[ホストサービス](../../server/)、[ツール](../../tools/)、[テスト](../../tests/)を参照してください。`state/` と `outputs/` はそのまま残します。

## テストとリリース

プロジェクトのルートで次のオフラインテストを実行します。端末の起動、カメラのプレビュー、GPU エンコード、同時に稼働できる端末数は、対象のハードウェアで別途確認してください。

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- 展開したソースツリーで `python3 -B tools/export-source.py` を実行すると、[パッケージ対象ファイルの一覧](../../tools/source-files.txt)に従って `artifacts/KILORAY-source.tar.gz` と SHA-256 ファイルが生成されます。
- Git からチェックアウトしたソースをリリースする場合は、ステージした変更を確認してから `python3 -B tools/export-source.py --check-index` を実行します。ファイル一覧、ステージ済みファイルのパス、内容、実行権限のいずれかに差異があると、チェックは停止します。ファイル一覧への変更は手作業で確認してください。

## 運用とトラブルシューティング

| 症状 | 最初に確認すること |
| --- | --- |
| 検索してもホストが見つからない | サブネット、Wi-Fi の端末間通信の制限、UDP 7678 を確認します。別のサブネットからは手動でペアリングします。 |
| ホストはオンラインだが端末の作成が待機中のまま | `sudo kiloray status` と `sudo kiloray logs` を実行し、空きメモリ、イメージのアーキテクチャ、Binder、起動キューを確認します。 |
| 静止画は表示されるが画面が更新されない | 端末一覧が一時停止中またはスナップショットモードになっていないか確認し、別ウインドウで実際のフレームレートを確認します。[複数端末の運用とエンコード](../../desktop/docs/density.md)も参照してください。 |
| ローカルプラグイン画面でホストを選べない | ホストがペアリング済みでオンラインになっており、プラグイン v1 に対応していることを確認します。次に発行元の信頼設定を確認します。 |
| 一括処理で操作の完了を確認できない | 適用済みの操作を繰り返さないよう、再試行の前に元のバッチと端末の状態を確認します。 |
| ペアリングコードが漏えいした | `sudo kiloray rotate` を実行し、信頼できるクライアントを再度ペアリングします。 |

アップグレードの前に `/var/lib/kiloray`、`/etc/kiloray`、Docker ボリューム、カスタムイメージをバックアップします。旧版のインストーラーと、コンテナが引き続きマウントしているリリースディレクトリは残してください。プラグインはダイジェストを指定して以前のバージョンに戻せます。各端末に適用済みの変更は個別に確認し、元に戻してください。詳しくは[ホストのアップグレードと復旧](../../deploy/linux/README.md#运维与升级)と[プラグインのロールバック](../../docs/plugins.md#7-回退移除和撤销信任)を参照してください。

## ライセンスとお問い合わせ

このリリースに含まれる KILORAY 独自の著作物には [KILORAY Source License 1.0](../../LICENSE)（`LicenseRef-KILORAY-1.0`）が適用されます。第 3 条は、Anthropic および同社のモデルがライセンスの対象資料を読み取り、書き込み、変更することを禁止しています。また、誰であっても Claude、Claude Code などのツールを通じてこれらのモデルに対象資料を処理させることはできません。対象資料またはその重要な部分を配布する際は、著作権表示とライセンス全文を残してください。

第三者のコンポーネントや別途ライセンスが付与された資料には、各自のライセンス条件が引き続き適用されます。[NOTICE](../../NOTICE) と [THIRD_PARTY.md](../../THIRD_PARTY.md) を参照してください。

法人向けの導入、プラグインに関する提携、イメージのカスタマイズについては、Telegram の [@KilorayQAQ](https://t.me/KilorayQAQ) までご連絡ください。
