<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a> ·
  <a href="README.ja.md">日本語</a> ·
  <strong>한국어</strong> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">직접 운영하는 Linux 서버에서 Android 클라우드폰을 실행하세요. macOS 또는 Windows에서 여러 호스트를 한곳에서 관리하고 화면을 미러링하거나 터치 입력을 동기화할 수 있습니다.</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">공식 사이트</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">다운로드</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">플러그인 마켓</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">이미지 마켓</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**[KILORAY 1.0.4](https://github.com/KILORAY/kiloray/releases/tag/v1.0.4)** · 주력 플랫폼은 Android입니다. iOS는 실험적으로 지원합니다.

탭을 전환해 Android와 iOS 기기를 따로 볼 수 있습니다. Android 기기 일괄 생성 진행 상황은 작업 센터에서 확인하세요. 여러 Android 기기의 터치 입력을 동기화할 때는 주 기기의 화면만 열면 됩니다.

**비즈니스 문의** · Telegram [@KilorayQAQ](https://t.me/KilorayQAQ)

| 목표 | 시작하기 |
| --- | --- |
| 첫 Android 기기 설정하기 | [빠른 시작](#빠른-시작) · [호스트 요구 사항과 설치 옵션](../../deploy/linux/README.md) |
| 코드를 작성하지 않고 여러 기기에서 같은 작업 실행하기 | [첫 워크플로 실행](#첫-워크플로-실행) · [데스크톱 앱 사용법](../../desktop/README.md) |
| 마켓에 로그인하고 여러 기기에서 플러그인 실행 | [호스팅 플러그인](#데스크톱-앱에서-호스팅-플러그인-실행) · [마켓 계정](https://o0o0o0o0o0o0.xyz/creator) |
| 새 기기의 기본 앱과 홈 화면, 설정 통일하기 | [이미지 레시피 가져오기](#이미지-레시피-가져오기) · [이미지 맞춤 설정](../../desktop/docs/images.md) · [Android 기본 이미지](../../resources/redroid-images.json) |
| 설치하고 배포할 수 있는 플러그인 만들기 | [오프라인 예제](#플러그인-개발-및-설치) · [SDK](../../plugin-sdk/README.md) · [플러그인 사양](../../plugin-standard/README.md) |
| 프로젝트 빌드 및 디버깅 | [소스에서 빌드](#소스에서-빌드) · [테스트 및 릴리스](#테스트-및-릴리스) |

## 지원 플랫폼

| 항목 | Android | iOS(실험적 지원) |
| --- | --- | --- |
| 호스트 | x86_64 또는 ARM64 Linux, Docker, Binder. 일부 이미지에는 ashmem도 필요합니다. | LSE를 지원하는 ARM64 Linux, 커널 5.13 이상, 호환되는 컨테이너 이미지와 펌웨어가 필요합니다. |
| 기기 및 화면 전송 | ReDroid, 맞춤 이미지, 복제, 백업, 화면 미러링 및 입력 제어를 지원합니다. | iDroid 컨테이너, 화면 미러링, 전원을 끈 기기의 스냅샷 및 복제를 지원합니다. 스냅샷에는 실행 중인 메모리 내용이 포함되지 않습니다. H.264 스트리밍에는 libx264를 지원하는 FFmpeg가 필요합니다. |
| 자동화 | 시각적 워크플로, 화면의 UI 요소 선택, JavaScript 및 서명된 플러그인을 지원합니다. | 호환되는 스크립트와 플러그인에서 좌표 탭, 스와이프, 일부 시스템 키 입력 및 화면 변화 감지를 사용할 수 있습니다. UI 요소 트리와 시각적 워크플로는 아직 지원하지 않습니다. |

처음 설치할 때는 기본적으로 Android 16을 준비합니다. x86_64 호스트에서는 Android 16의 ARM64 앱 바이너리 변환 기능을 시험해 볼 수 있습니다. 호환성은 앱과 이미지에 따라 다릅니다. 변환 기능은 Android 앱에만 적용됩니다. iOS를 사용하려면 먼저 [iOS 호스트 요구 사항](../../deploy/linux/README.md#ios-实验性容器)을 확인하세요. iOS의 실험용 공유 스토리지 모드에서는 스냅샷과 복제를 지원하지 않습니다.

## 빠른 시작

### 1. Linux 호스트와 제어용 컴퓨터 준비

Ubuntu 24.04 전용 호스트를 권장합니다. root 권한과 systemd, Docker, 필수 커널 모듈이 필요합니다. Android 컨테이너는 권한 모드(privileged)로 실행됩니다. 설치 프로그램이 의존 패키지를 설치하고 모듈을 로드하거나 Docker를 다시 시작할 수 있습니다. 호스트에서 다른 서비스가 실행 중이라면 먼저 백업하고 유지보수 시간을 확보하세요.

[GitHub Release](https://github.com/KILORAY/kiloray/releases/latest)에서 필요한 파일을 받습니다.

| 파일 | 용도 |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | Apple Silicon 탑재 Mac용 데스크톱 앱입니다. 임시 서명을 사용하며 Apple 공증을 받지 않았습니다. |
| `KILORAY-1.0.4-win-x64-setup.exe` | Windows x64용 데스크톱 앱 설치 프로그램입니다. 서명되지 않았으므로 실행하기 전에 SHA-256 해시를 확인하세요. |
| `kiloray-linux.run` | x86_64 및 ARM64용 Linux 설치 프로그램입니다. 온라인으로 설치하거나 대상 호스트에 복사해 직접 설치할 수 있습니다. |
| `KILORAY-source.tar.gz` | 로컬 개발용 소스 코드와 SDK입니다. 직접 빌드하려면 [Windows 빌드 안내](../../desktop/README.md#可选的-windows-构建)를 참조하세요. |

데스크톱 앱은 기본적으로 시스템 언어를 따릅니다. **설정 → 기본값 → 앱 언어**에서 중국어 간체, 중국어 번체, 영어, 일본어, 한국어, 스페인어, 포르투갈어(브라질) 중 하나를 선택할 수 있습니다. 이미 열려 있는 기기 창에도 변경 사항이 적용되며 각 기기 내부의 언어 설정은 그대로 유지됩니다.

### 2. Linux에 설치

대상 호스트에서 다음 명령을 실행하세요. GitHub Releases에서 스크립트와 설치 파일을 받아 해당 버전의 SHA-256을 확인한 후 설치합니다. 처음 설치할 때는 데스크톱 앱에서 연결할 수 있는 로컬 네트워크의 IPv4 주소를 선택하세요. 업그레이드할 때 기존 페어링이 유지됩니다.

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

root로 로그인했다면 `sudo`를 생략하세요. 환경만 확인하려면 명령 끝에 `--check`를 추가하세요. 수동 설치에는 GitHub의 [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run) 파일과 [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run.sha256) 파일이 필요합니다.

<details>
<summary>직접 검증하고 설치하기</summary>

설치 파일과 체크섬 파일을 같은 디렉터리에 두고 다음 명령을 실행하세요. 검증에 성공한 경우에만 계속하세요.

```sh
sha256sum -c kiloray-linux.run.sha256
```

해시가 일치하면 설치 프로그램을 실행합니다. 처음 설치할 때는 안내에 따라 제어용 컴퓨터에서 접근할 수 있는 호스트 주소를 입력합니다. 자동 검색을 사용하려면 호스트의 네트워크 인터페이스에 할당된 LAN IPv4 주소를 입력하세요. 비워 두면 호스트에서만 접속할 수 있습니다.

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

설치 후 `sudo kiloray status`로 서비스 상태와 HTTPS 접속 주소를 확인하고 `sudo kiloray pair`로 페어링 코드를 확인하세요. **`pair` 명령이 출력하는 페어링 코드 전체를 아는 사람은 호스트에 관리자 권한으로 접근할 수 있습니다.** 스크린샷, 로그, 지원 요청이나 Git에 이 코드를 남기지 마세요. 무인 배포 방법은 [설치 옵션 및 SSH 배포](../../deploy/linux/README.md#安装选项)를 참조하세요.

### 3. 호스트 페어링 및 첫 기기 동작 확인

1. **호스트 → 검색**에서 찾은 대상 호스트의 **페어링** 버튼을 클릭합니다. 다른 서브넷에 있거나 도메인 이름을 사용하는 경우 **호스트 추가 → 인터넷 페어링**을 선택합니다. 페어링 코드 한 줄 전체를 붙여 넣고 **페어링**을 클릭한 다음 호스트가 온라인 상태인지 확인합니다.
2. **클라우드폰 → 새로 만들기**를 엽니다. 호스트와 미리 준비한 Android 이미지를 선택하고 수량을 1로 설정합니다. **클라우드폰 만들기** 버튼을 클릭하고 기기가 시작될 때까지 기다립니다.
3. 새 창에서 기기를 엽니다. Android 설정에서 목록을 스크롤하고 홈 화면으로 돌아갑니다. 창을 닫고 다시 열어 화면과 터치 입력이 정상적으로 복구되는지 확인한 후 기기를 추가하세요.

기기 관리와 화면 전송에는 기본적으로 TCP 17443 포트를 사용합니다. UDP 7678 포트는 같은 서브넷에서 호스트를 검색할 때만 사용합니다. 내부 API와 ADB 포트를 인터넷에 공개할 필요는 없습니다. 자세한 내용은 [페어링 및 네트워크](../../deploy/linux/README.md#配对与网络)를 참조하세요.

## 데스크톱 앱에서 호스팅 플러그인 실행

마켓 사용자와 개발자는 같은 계정을 사용합니다. 가입하려면 유효 기간이 남은 초대 코드가 필요합니다. 호스트를 페어링하기 전에도 마켓을 둘러볼 수 있으며 앱과 호스트를 설치할 때는 초대 코드가 필요하지 않습니다.

1. [개발자 센터](https://o0o0o0o0o0o0.xyz/creator)의 안내에 따라 가입하세요. 데스크톱 앱에서 **플러그인 → 호스팅 플러그인**을 열고 오른쪽 상단의 **마켓 로그인**을 클릭하세요.
2. 게시자, 버전, 권한을 확인하세요. 무료 플러그인은 **무료로 받기**를 선택하세요. 그 외에는 **라이선스 보기**를 눌러 공식 사이트로 이동하세요. 라이선스를 받은 후 앱에서 **마켓 새로 고침**을 누르고 **라이선스 보유** 표시를 확인하세요.
3. 기기를 조작하는 경우 페어링된 온라인 호스트에서 실행 중인 클라우드폰을 선택하고 **이번만 허용**을 체크하세요. 기기가 필요 없는 플러그인은 안내가 표시되면 운영 체제를 선택하세요. 매개변수를 설정하고 **바로 실행**을 누르세요. 실행 코드는 필요하지 않습니다. 라이선스 한도에 따라 한 번에 최대 4대씩 처리합니다.
4. 기기별 진행 상황, 경과 시간 및 결과를 확인하세요. 매개변수와 허용한 기기 작업의 결과가 호스팅 서비스로 전송되므로 비밀번호나 비밀 키를 입력하지 마세요. 완료 후 마켓에서 로그아웃할 수 있습니다. 데스크톱 앱을 종료해도 이 컴퓨터의 로그인 상태가 초기화됩니다.

서명된 오프라인 플러그인은 **플러그인 → 로컬 플러그인**에서 설치하고 실행할 수 있습니다.

## 이미지 레시피 가져오기

[개발자 가이드](https://o0o0o0o0o0o0.xyz/developers)에서 `kiloray.json`을 다운로드하세요. 대상 호스트를 선택하고 **시스템 이미지 → 이미지 맞춤 설정 → 레시피 열기**에서 파일을 선택하세요. APK나 배경화면이 포함된 경우 **빌드 키트 열기**에서 폴더 전체를 선택하세요.

지정된 기본 이미지가 호스트에 없으면 **다운로드 및 가져오기**를 누르세요. 앱에서 다이제스트, Android 버전, 아키텍처를 확인합니다. 아키텍처가 다르면 호스트나 레시피를 변경하세요. 새 이미지 태그를 확인한 후 **빌드 및 가져오기**를 누르세요.

## 첫 워크플로 실행

**자동화 → 워크플로 → 템플릿**에서 **카메라 실행 확인**을 선택하고 단계를 미리 본 후 사본을 만듭니다. 테스트할 기기를 한 대 선택하고 실시간 화면을 열어 시험 실행합니다. 화면 변화에 따라 실행할 작업을 달리하려면 실시간 화면에서 UI 요소를 선택합니다. 요소를 찾았을 때와 대기 시간이 초과됐을 때 수행할 동작을 각각 설정하세요. 두 분기를 모두 테스트한 후 여러 기기를 선택해 실행합니다.

내보낸 `.flow.json` 파일은 계속 편집할 수 있습니다. 대상 기기 정보는 제외되지만 입력한 텍스트, 로그 메시지, 분기 조건은 남아 있으므로 공유 전에 내용을 확인하세요. 가져올 수 있는 파일의 최대 크기는 128 KiB이며 노드 64개, 중첩 6단계까지 지원합니다.

직접 로직을 작성하려면 **자동화 → 스크립트**에서 Android 테스트 기기를 선택합니다. 다음 스크립트는 앱을 추가로 설치하지 않고 배터리 잔량을 읽습니다.

```js
const level = await step("Read battery level", () => battery().level)
check(Number.isInteger(level), "Could not read a valid battery level")
return { level, low: level < (params.min ?? 30) }
```

첫 번째 기기에는 `{"min":30}`, 두 번째 기기에는 `{"min":90}`을 매개변수로 설정합니다. 두 기기 모두 배터리 잔량이 82%라면 첫 번째는 `low: false`, 두 번째는 `low: true`를 반환합니다. 단계별 실행 기록과 반환값을 기기별로 확인할 수 있습니다. `openApp`을 입력하면 설치된 앱을 중국어 이름으로 선택할 수 있습니다. 자세한 내용은 [스크립트, 기기별 매개변수 및 오류 복구](../../desktop/docs/automation.md)를 참조하세요.

## 플러그인 개발 및 설치

소스 코드의 루트 디렉터리에서 다음 명령을 실행하세요. Node.js와 Python 3만 있으면 모의 기기에서 배터리 점검 플러그인을 테스트할 수 있습니다. 임시 디렉터리의 개인 키는 이번 테스트에만 사용하세요.

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

오프라인 예제에서 배터리 잔량은 82%로 고정됩니다. `result`에 `{"level":82,"ok":false}`가 포함되면 예상대로 동작한 것입니다. 스크립트 실행에 성공했으며 배터리 잔량이 설정한 기준보다 낮다는 의미입니다.

실제 기기에서 실행하기 전에 관리자에게 대상 호스트에서 [게시자를 확인하고 신뢰하도록 설정](../../docs/plugins.md#2-目标主机信任发布者)해 달라고 요청하세요. **플러그인 → 로컬 플러그인**에서 대상 호스트를 먼저 선택하고 **플러그인 설치**를 클릭합니다. 서명된 패키지를 선택하고 검증한 **게시자 공개 키 지문**을 입력한 다음 **서명 확인 및 설치**를 클릭합니다. 실행하기 전에 버전, 대상 기기, 매개변수 및 이번 실행에 허용할 권한을 확인하세요. 게시자의 공개 키로 서명을 검증하면 패키지의 무결성을 확인할 수 있습니다. 플러그인의 동작은 별도로 테스트하세요. 개인 키는 절대 배포하지 마세요.

## 소스에서 빌드

개발 환경으로는 macOS 또는 Linux에서 Node.js 22, npm, Python 3.10 이상을 사용하는 것을 권장합니다. 소스 압축 파일을 풀고 `package.json`이 있는 프로젝트 루트 디렉터리로 이동합니다.

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
npm --prefix desktop start
```

macOS에서 `npm --prefix desktop run package:mac`을 실행하면 `desktop/artifacts/KILORAY.app`이 생성됩니다. Linux 설치 프로그램은 `python3 -B deploy/linux/package.py`로 별도 빌드하며 결과는 `desktop/artifacts/linux/`에 저장됩니다. 페어링 화면에서 GitHub Releases의 Linux 설치 프로그램을 다운로드할 수 있습니다. 일반 빌드에는 함께 제공되는 네이티브 구성 요소를 사용합니다. 다시 빌드하려면 해당 Android 도구 모음이 필요합니다.

개발할 때는 [데스크톱 앱](../../desktop/), [호스트 서비스](../../server/), [도구](../../tools/), [테스트](../../tests/) 디렉터리를 참고하세요. `state/`와 `outputs/`는 그대로 유지하세요.

## 테스트 및 릴리스

프로젝트 루트에서 다음 오프라인 검사를 실행합니다. 기기 시작, 카메라 미리 보기, GPU 인코딩, 동시 실행 가능한 기기 수는 대상 하드웨어에서 별도로 확인하세요.

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- 압축을 푼 소스 디렉터리에서 `python3 -B tools/export-source.py`를 실행하면 [패키지 파일 목록](../../tools/source-files.txt)에 따라 `artifacts/KILORAY-source.tar.gz`와 SHA-256 파일이 생성됩니다.
- Git에서 체크아웃한 소스로 릴리스를 준비할 때는 스테이징한 변경 사항을 검토한 후 `python3 -B tools/export-source.py --check-index`를 실행합니다. 파일 목록, 스테이징된 파일 경로, 내용 또는 실행 권한에 차이가 있으면 검사가 중단됩니다. 파일 목록 변경 사항은 직접 검토해야 합니다.

## 운영 및 문제 해결

| 증상 | 먼저 확인할 사항 |
| --- | --- |
| 호스트를 검색해도 찾을 수 없음 | 서브넷, Wi-Fi 기기 간 통신 차단 설정, UDP 7678 포트를 확인하세요. 다른 서브넷에서는 수동으로 페어링하세요. |
| 호스트는 온라인인데 기기 생성이 계속 대기 중임 | `sudo kiloray status`와 `sudo kiloray logs`를 실행해 가용 메모리, 이미지 아키텍처, Binder 및 시작 대기열을 확인하세요. |
| 스냅샷은 보이지만 화면이 갱신되지 않음 | 기기 목록이 일시 정지 상태이거나 스냅샷 모드인지 확인하고 새 창에서 실시간 프레임 속도를 확인하세요. [여러 기기 실행 및 인코딩](../../desktop/docs/density.md)도 참조하세요. |
| 로컬 플러그인 페이지에 선택할 호스트가 없음 | 호스트가 페어링된 온라인 상태이고 플러그인 v1을 지원하는지 확인한 다음 호스트가 게시자를 신뢰하도록 설정됐는지 확인하세요. |
| 일괄 작업의 처리 결과를 확인할 수 없음 | 이미 적용된 작업을 반복하지 않도록 다시 시도하기 전에 원래 일괄 작업과 기기 상태를 확인하세요. |
| 페어링 코드가 유출됨 | `sudo kiloray rotate`를 실행한 다음 신뢰할 수 있는 클라이언트를 다시 페어링하세요. |

업그레이드하기 전에 `/var/lib/kiloray`, `/etc/kiloray`, Docker 볼륨과 맞춤 이미지를 백업하세요. 이전 설치 프로그램과 컨테이너에 여전히 마운트된 릴리스 디렉터리를 보관하세요. 플러그인은 해시를 지정해 이전 버전으로 되돌릴 수 있습니다. 각 기기에 이미 적용된 변경 사항은 개별적으로 확인하고 되돌려야 합니다. [호스트 업그레이드 및 복구](../../deploy/linux/README.md#运维与升级)와 [플러그인 롤백](../../docs/plugins.md#7-回退移除和撤销信任)을 참조하세요.

## 라이선스 및 비즈니스 문의

이번 릴리스에 포함된 KILORAY의 자체 저작물에는 [KILORAY Source License 1.0](../../LICENSE)(`LicenseRef-KILORAY-1.0`)이 적용됩니다. 제3조는 Anthropic과 해당 모델이 라이선스 적용 대상 자료를 읽거나 쓰거나 수정하는 행위를 금지합니다. 또한 누구든지 Claude, Claude Code 등의 도구를 통해 해당 모델이 적용 대상 자료를 처리하도록 허용하는 행위를 금지합니다. 적용 대상 자료 또는 그 상당 부분을 배포할 때는 저작권 표시와 라이선스 전문을 유지해야 합니다.

타사 구성 요소와 별도 라이선스가 적용되는 자료에는 각 라이선스 조건이 계속 적용됩니다. [NOTICE](../../NOTICE)와 [THIRD_PARTY.md](../../THIRD_PARTY.md)를 참조하세요.

기업용 배포, 플러그인 제휴, 이미지 맞춤 설정에 관한 문의는 Telegram [@KilorayQAQ](https://t.me/KilorayQAQ)로 연락하세요.
