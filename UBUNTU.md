# 우분투에서 Voicepad 사용하기

앱 목록에서 **Voicepad 받아쓰기**를 엽니다. 맨 위에서 입력 장치를 고른 다음 F8 또는 **녹음 시작**을 누릅니다. 말을 마치면 F8을 다시 누르세요. Esc로 녹음을 취소합니다. Ctrl+Shift+C는 선택한 부분 또는 본문 전체를, Ctrl+Shift+L은 직전 녹음을 복사합니다.

## 일상에서 쓰기

- **마이크를 고를 때** 입력 장치 오른쪽에 ‘음소거’가 보이면 시스템 소리 설정을 확인하거나 다른 마이크를 선택하세요. 새로 고침으로 장치 목록을 다시 읽습니다. 입력 장치를 자동으로 전환하거나 음소거를 해제하지 않습니다.
- **다른 앱을 쓰면서** 설정에서 전역 단축키와 녹음 종료 후 자동 복사를 켜세요. GNOME에서 Ctrl+Alt+V를 한 번 누르고 말한 뒤 다시 누르세요. 완료 알림이 오면 원하는 칸에 Ctrl+V로 붙여넣습니다. 터미널은 보통 Ctrl+Shift+V를 씁니다. 다른 창으로 명령이나 Enter를 보내지 않습니다. 자동 복사는 원래 클립보드를 바꾸며 클립보드 관리자에 남을 수 있습니다.
- **짧은 녹음과 긴 녹음** 가운데에 음량이 표시됩니다. 마이크에 대고 말하면 약 3초부터 중간 결과를 볼 수 있습니다. 긴 발화는 쉼표가 될 만한 무음이나 약 25초 안의 조용한 지점에서 나눕니다. 10분이 되거나 장치가 끊기면 그때까지의 내용을 확인할 수 있습니다. 이 경우 자동 복사를 보류합니다. 장치 연결이 끊긴 직전의 음성은 일부 손실될 수 있습니다.
- **녹음 도중 오류가 날 때** 마이크 입력이나 인식기가 멈추면 인식이 끝난 구간만 본문에 남깁니다. 복구 안내가 뜨면 빠진 내용을 확인하고 직접 복사하세요. 미리 보기에만 있던 문장과 Esc로 취소한 녹음은 남기지 않습니다.
- **글 수정** 음성 인식 후 본문 끝에 새 문단을 추가합니다. Ctrl+Z로 직전 입력을 취소하고 Ctrl+S로 TXT 파일을 저장합니다. 녹음과 받아쓴 글은 자동 저장하지 않습니다. 앱 종료 전 저장할 글을 확인하세요.
- **자막** ‘파일 열기’로 오디오·영상 또는 자막 JSON을 열면 자막 버튼이 나타납니다. 마지막 파일의 원래 구간으로 SRT·WebVTT·JSON을 만듭니다. 구간별로 고치려면 JSON을 저장하고 설정의 ‘자막 편집기 열기’에서 불러오세요. 별도 편집기 사용법은 [STUDIO.md](STUDIO.md)에 있습니다.
- **개인 단어** 이름·회사명·기술 용어를 설정에 입력해 마이크 인식 힌트로 쓸 수 있습니다. 전문 용어와 숫자는 원문을 확인하세요. 힌트는 다른 설정과 함께 `~/.config/voicepad/ubuntu.json`에 저장됩니다. 비밀번호나 민감한 내용은 등록하지 마세요.

저장 창을 열면 그때의 본문이나 자막을 저장합니다. 파일을 고르는 동안 새 글이 들어오면 미저장 표시를 유지하고 한 번 더 저장하라는 안내가 나옵니다. 자막을 내보내도 따로 수정한 본문은 미저장 상태로 남습니다.

## 설치 및 업데이트

Ubuntu 26.04 x86-64, GNOME Wayland에서 검증했습니다. 시스템 Python 3.11 이상과 PyGObject, GTK 4.12 이상, libadwaita 1.5 이상, PipeWire, Python 패키지 도구 `uv`가 필요합니다. Wayland 백그라운드 복사에는 `wl-copy`가 필요합니다. 표준 데스크톱에 구성 요소가 없다면 배포판의 `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `pipewire-bin`, `wl-clipboard`를 확인하세요. 관리자 권한은 사용하지 않습니다.

소스 폴더에서 장치에 맞는 설치 명령 하나를 실행합니다. 처음 설치할 때 Python과 패키지, 선택한 모델을 내려받습니다. 설치 후에는 네트워크 없이 작동합니다. CUDA는 NVIDIA 드라이버가 있어야 합니다.

~~~sh
# NVIDIA GPU와 빠른 모델, 일반 모델, 큰 모델을 모두 설치
./install-ubuntu.py --gpu --models turbo small large-v3

# CPU 중심으로 작게 설치
./install-ubuntu.py --models small
~~~

설치 프로그램은 패키지와 모델의 해시를 확인합니다. 기본 경로는 `~/.local/share/voicepad`이고 실행 명령은 `~/.local/bin/voicepad`입니다. 설정은 유지한 채 앱을 업데이트하려면 앱을 닫고 같은 설치 명령을 실행합니다. 이미 추가한 모델은 유지됩니다. `--offline --model-source /경로`를 사용하면 해당 폴더의 `turbo`, `small`, `large-v3`와 로컬 uv 캐시만 사용합니다. `voicepad_linux/models.json`에 필요한 파일과 버전이 있습니다.

| 작업 | 명령 |
|---|---|
| 장치, 모델, CUDA 진단 | `voicepad --doctor` |
| 녹음 시작 또는 종료 | `voicepad --toggle` |
| 진행 중인 녹음·전사 취소 | `voicepad --cancel` |
| 자막 편집기 | `voicepad --studio` |
| 기존 CPU 방식으로 파일 전사 | `voicepad --transcribe-file 회의.wav --language ko -o 회의.srt` |

## 속도와 개인정보

기본 모델은 [Whisper large-v3-turbo의 CTranslate2 변환본](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo)입니다. [faster-whisper](https://github.com/SYSTRAN/faster-whisper)로 이 컴퓨터에서 마이크와 파일을 처리합니다. GPU 가용 시 INT8과 FP16을 함께 쓰고, 사용이 어려우면 CPU에서 INT8로 처리합니다. 모델은 작업 간에 재사용하고 3분간 작업이 없으면 메모리에서 내립니다. 첫 녹음과 대기 후 첫 녹음에는 모델 준비 시간이 더 걸릴 수 있습니다.

[Google FLEURS 한국어 시험 자료](https://huggingface.co/datasets/google/fleurs/tree/main/data/ko_kr) 중 앞 32개를 설정 비교에 쓰고 나머지 350개로 확인했습니다. Ubuntu 26.04, RTX 4060에서 Turbo 모델을 준비한 뒤 약 73분 분량을 처리했습니다. 한국어 고정, 명령 프롬프트 미사용, 타임스탬프 없는 마이크 설정에서 파일당 중앙값 0.257초, 문자 오류율 4.77%였습니다. 공백과 문장부호를 제외하고 정규화한 정답 16,146자에 대한 편집 거리입니다. 입력 장치의 지연과 녹음 시간, 화면 표시 시간은 포함하지 않습니다. 일상 대화나 소음 환경에서 실제 결과는 달라집니다. 시험 자료는 포함하지 않습니다.

오디오를 임시 WAV로 저장하지 않습니다. 전역키 등록은 설정에서 켜는 경우에만 GNOME에 추가하며, 기존 키가 겹치면 등록을 거부합니다. 단축키를 끄려면 설정에서 같은 항목을 끄세요. 자동 복사, 전체 자동 입력, 상시 청취는 기본으로 동작하지 않습니다. Windows용 AutoHotkey와 Win32 제어, 음성 명령 실행은 Ubuntu 버전에서 사용하지 않습니다.

## 개발 및 검증

`voicepad_linux/session.py`에서 녹음과 전사를 시작하거나 종료하고, `protocol.py`에서 인식 프로세스와 주고받는 메시지의 형식과 음성 길이를 확인합니다. `editor.py`의 본문 편집과 `documents.py`의 파일 저장은 독립적입니다. `devices.py`는 선택한 입력 장치를 찾고, `settings.py`와 `dialogs.py`는 설정과 파일 선택 창을 담당합니다.

~~~bash
python3 -m unittest tests.test_linux tests.test_linux_boundaries -v
# GTK 화면과 임시 세션 버스를 준비한 경우
VOICEPAD_GTK_TEST=1 /usr/bin/python3 -m unittest tests.test_linux_gui -v
~~~

테스트에서 만들어진 음성 조각과 가짜 장치 목록으로 중단·재시도·원본 보호를 확인합니다. GTK 테스트는 실제 마이크나 시스템 단축키를 변경하지 않습니다.

## 제거

앱 설정에서 전역키를 끄고 종료합니다. 설치 전 다른 곳을 지정하지 않았다면 `~/.local/bin/voicepad` 바로가기, `~/.local/share/applications/io.github.PHJ2000.Voicepad.desktop`, `~/.local/share/icons/hicolor/scalable/apps/io.github.PHJ2000.Voicepad.svg`가 실행 항목입니다. 모델과 프로그램은 `~/.local/share/voicepad`, 설정과 개인 단어는 `~/.config/voicepad/ubuntu.json`에 있습니다. 자료를 따로 저장한 뒤 필요한 항목만 삭제하세요.
