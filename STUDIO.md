# Voicepad 0.2 베타 사용 안내

## 녹음이나 영상으로 자막 만들기

Windows에서는 압축을 푼 다음 `run_voicepad_studio.bat`를 실행하세요. 소스에서는 Python 3.12와 Tk, `requirements-dictation.txt`의 패키지를 설치한 다음 `python codex_dictation.py --studio`로 엽니다. Linux에서 Tk가 없다면 배포판의 Python Tk 패키지도 필요합니다. 파일 전사에는 마이크와 전역 단축키가 필요 없습니다. 실시간 모드가 이미 실행 중이면 별도로 닫아야 그 모드의 단축키도 중지됩니다.

1. **프로젝트 열기**에서 동봉된 `example-captions.json`을 선택해 편집을 먼저 체험할 수 있습니다. 이때는 모델이 필요 없습니다.
2. 내 파일로 작업하려면 **녹음 · 영상 선택**을 누릅니다. 모델 이름과 언어를 확인한 뒤 **전사 시작**을 누르세요. 한국어와 영어 중 하나를 지정하거나 자동 감지를 쓸 수 있습니다.
3. 파일 모드는 CPU와 `int8`, 기본 모델 `small`을 씁니다. 첫 다운로드에는 인터넷과 저장 공간이 필요합니다. 모델을 이미 받았다면 **오프라인**을 켜거나 **폴더**에서 CTranslate2 형식의 Whisper 모델 폴더를 선택하세요. 녹음과 자막은 이 PC에서 처리됩니다.
4. 구간을 선택하고 아래에서 본문이나 시각을 수정하세요. 예를 들어 `00:01:02.340`은 1분 2초 340밀리초입니다. `Ctrl+Enter`나 다른 행 선택으로 수정 사항을 적용합니다. **나누기**는 글자 수에 비례해 시간을 추정합니다. 실제 발음에 맞게 검토하세요. **다음과 합치기**와 **삭제**를 되돌릴 수 있습니다.
5. **프로젝트 저장** 또는 `Ctrl+S`로 JSON을 저장합니다. 내보낸 TXT에는 본문만 있고 SRT와 WebVTT에는 구간 시간이 포함됩니다. 다시 편집할 때는 JSON을 여세요. 원본 파일 경로와 음성은 JSON에 들어가지 않습니다. 결과물은 평문 파일입니다.
6. 작업 중 **취소**를 누르면 현재 모델 로드 또는 구간 처리를 마친 뒤 멈춥니다. 이전 편집 결과가 남습니다. 작업 중 창 닫기도 취소를 요청합니다. 저장하지 않은 편집은 프로그램이나 PC가 비정상 종료되면 사라질 수 있습니다.

입력 파일의 첫 오디오 트랙을 16 kHz 모노로 읽습니다. 약 5분마다 조용한 지점을 찾아 나누므로 긴 파일의 경계, 겹친 발화와 무음 주변에서 누락이나 오인식이 생길 수 있습니다. 시각은 디코딩한 음성의 시작을 기준으로 합니다. 지연된 오디오 트랙이나 시각이 불연속인 영상은 동기화를 확인하세요. 한 프로젝트는 50,000구간, 구간은 10,000자, JSON은 16 MiB까지입니다.

## 명령줄

출력 확장자로 형식을 선택합니다. 폴더는 먼저 만들어 두세요. 파이썬 실행 시 출력 파일을 생략하면 기본 TXT가 표준 출력으로 나갑니다. 창 모드 실행 파일에는 `-o`를 지정하세요.

~~~powershell
python codex_dictation.py --transcribe-file example-captions.json -o demo.vtt
python codex_dictation.py --transcribe-file "weekly.wav" --model small --language ko -o weekly.json
python codex_dictation.py --transcribe-file weekly.json --format srt -o weekly.srt
.\dist\Voicepad.exe --transcribe-file "weekly.wav" --model "D:\Models\whisper-small" --offline -o weekly.txt
~~~

기존 파일이 있으면 거절합니다. `--overwrite`는 지정한 출력만 교체합니다. 입력과 동일한 파일은 보호됩니다.

## Windows 실시간 받아쓰기

- 수동 녹음은 F8입니다. 새 설치에서는 항상 듣기와 기록 저장이 꺼져 있습니다. **먼저 검토하기**를 켜면 인식한 발화를 본문에 모으고 자동 입력, 자동 복사와 음성 명령 실행을 멈춥니다. 본문을 다듬어 직접 복사하세요. F9나 기록 탭의 **대상에 입력**은 사용자가 직접 실행하는 입력 동작입니다.
- 자동 입력 모드에서는 음성 명령이 현재 창의 텍스트를 바꾸거나 Enter를 보낼 수 있습니다. 중요한 입력 전에 빈 문서에서 시험하세요. 항상 듣기는 F7로 전환합니다. **설정 저장 및 적용**을 눌러 마이크, 단축키와 교정 옵션 변경을 적용하세요.
- 기존 설치의 명시적인 항상 듣기 설정은 유지됩니다. 검토와 기록 설정이 없던 버전에서 옮기면 검토가 켜지고 새 기록 저장이 꺼집니다. 기존 기록은 남습니다. 기록 탭은 최근 200개 중 최대 80개를 표시합니다. **모두 삭제**는 현재 검색 범위 밖을 포함해 현재 기록 파일 전체를 비웁니다. 이전 버전 원본, 직접 저장한 사본, 현재 본문과 클립보드는 따로 관리해야 합니다.
- 인식 중에는 임시 WAV 파일을 사용하고 처리가 끝나면 삭제합니다. 설정과 선택한 기록, 활동 로그는 Windows 사용자 데이터 폴더에 평문으로 저장됩니다. 손상된 설정 파일은 이름에 `.invalid-`가 붙은 파일로 옮기고 초기화합니다. 설정과 자막 파일은 같은 폴더의 임시 파일을 완전히 기록한 뒤 교체합니다.
- 교정은 기본 꺼짐입니다. 켜면 **정정**을 말하기 전에도 교정안을 준비할 수 있습니다. 기본 주소는 이 PC의 Ollama입니다. 별도로 원격 전송을 허용하고 HTTPS 주소를 지정하면 외부 서버로 본문이 전달될 수 있습니다. 서버가 리디렉션하면 중단합니다. 파일 모드는 교정 기능을 쓰지 않습니다.
- 환경 점검의 원문은 창 제목과 장치 이름을 포함할 수 있습니다. 외부 공유가 필요하면 **점검 요약 복사** 또는 **진단 ZIP 저장**을 쓰고 직접 내용을 확인하세요. 자동으로 전송하지 않습니다.

## 빌드와 확인 범위

64비트 Windows Python 3.12의 빌드 스크립트는 해시가 고정된 `requirements-win312.lock`을 사용합니다. 모델은 포함되지 않습니다. Windows에서는 Microsoft Visual C++ 2015–2022 x64 런타임이 필요할 수 있습니다.

~~~powershell
$env:VOICEPAD_GUI_TEST = "1"
python -m unittest discover -v
.\build_codex_dictation_exe.ps1
.\package_codex_dictation_release.ps1 -SkipBuild
~~~

Linux와 Wine의 Windows용 Python 환경에서 자동 검사와 합성 음성 파일 전사, 프로젝트 다시 열기, 네 형식 저장을 확인했습니다. Wine에서 실행한 Windows 테스트 빌드는 서명하지 않았습니다. 실제 Windows 마이크, 전역 단축키, 여러 앱의 입력 포커스, 원격 교정과 새 PC에서 모델 다운로드는 정식 배포 전에 별도로 검증해야 합니다. [정식 릴리즈 기준](./docs/beta-release-gate.md)을 참고하세요.

### 빌드 환경 고지문

빌드하면 `dist/notices`에 Python 설치본과 패키지에 들어 있는 고지문 및 `build-environment.json` 목록을 만듭니다. 별도의 빌드 가상환경을 사용하세요. Windows wheel에 파일이 없는 [CTranslate2 4.9.2](https://github.com/OpenNMT/CTranslate2/blob/v4.9.2/LICENSE)와 [tokenizers 0.23.3](https://github.com/huggingface/tokenizers/blob/v0.23.3/LICENSE)는 해당 버전 원문을 `tools/upstream`에 보관하고 해시를 확인합니다. 버전 변경 시 고지문도 다시 점검하세요.

기존 빌드에서는 같은 빌드 가상환경으로 `python tools/release_notices.py dist/notices`를 먼저 실행합니다. 변경된 파일과 이름이 겹치면 이전 폴더를 보관하고 새 폴더에 수집하세요. 기존 릴리즈 폴더나 ZIP이 있으면 다음 패키지에 새 이름을 붙입니다. 실제 배포 전 모델, 네이티브 라이브러리와 포함된 도구의 권리 및 제공 조건을 별도로 확인하세요.
