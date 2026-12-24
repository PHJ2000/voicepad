#!/usr/bin/python3
"""Install a private, offline-capable Voicepad application without root privileges."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
APP = DATA / "voicepad"
BIN = Path.home() / ".local/bin/voicepad"
APP_ID = "io.github.PHJ2000.Voicepad"
DESKTOP = DATA / "applications" / f"{APP_ID}.desktop"
ICON = DATA / "icons/hicolor/scalable/apps" / f"{APP_ID}.svg"
MAPPINGS = json.loads((SOURCE / "voicepad_linux/models.json").read_text())
MARKER = APP / ".voicepad-ubuntu"


def execute(*command):
    subprocess.run(command, check=True)


def check_host():
    if sys.platform != "linux" or platform.machine() != "x86_64" or os.geteuid() == 0:
        raise SystemExit("Ubuntu x86-64 일반 사용자 계정에서 실행하세요.")
    tools = ["uv", "pw-record", "pw-dump"]
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise SystemExit("필요한 명령을 설치하세요. " + ", ".join(missing))
    execute(
        "/usr/bin/python3",
        "-I",
        "-c",
        "import gi;gi.require_version('Gtk','4.0');gi.require_version('Adw','1');"
        "from gi.repository import Gtk,Adw;"
        "assert Gtk.get_minor_version()>=12 and Adw.get_minor_version()>=5,"
        "'GTK 4.12 및 libadwaita 1.5 이상이 필요합니다.'",
    )
    if APP.is_symlink() or (
        APP.is_dir() and not MARKER.is_file() and list(APP.iterdir())
    ):
        raise SystemExit(f"기존 사용자 폴더를 변경하지 않았어요. {APP}")
    if os.path.lexists(BIN) and not (
        BIN.is_symlink() and BIN.resolve() == APP / "voicepad"
    ):
        raise SystemExit(f"기존 파일을 변경하지 않았어요. {BIN}")
    if not MARKER.exists() and (os.path.lexists(DESKTOP) or os.path.lexists(ICON)):
        raise SystemExit("같은 이름의 기존 실행 항목이 있습니다.")
    if not str(DATA).startswith("/") or any(c in str(DATA) for c in "\n\r"):
        raise SystemExit("올바른 XDG_DATA_HOME 경로가 필요합니다.")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for part in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def prepare_model(name, local, offline):
    model = MAPPINGS[name]
    final = APP / "models" / name
    final.mkdir(parents=True, exist_ok=True)
    for file, sha in model["files"].items():
        path = final / file
        if path.is_file():
            if digest(path) == sha:
                continue
            raise SystemExit(
                f"기존 모델 파일이 달라요. 별도로 보관한 뒤 다시 실행하세요. {path}"
            )
        print(f"모델 준비 · {name} / {file}", flush=True)
        with tempfile.TemporaryDirectory(dir=final) as tmp:
            staged = Path(tmp) / file
            if local is not None and (local / name / file).is_file():
                shutil.copyfile(local / name / file, staged)
            elif offline:
                raise SystemExit(f"로컬 모델 파일이 없어요. {name}/{file}")
            else:
                url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{file}"
                with (
                    urllib.request.urlopen(url, timeout=90) as src,
                    staged.open("wb") as dst,
                ):
                    shutil.copyfileobj(src, dst, 1024 * 1024)
            if digest(staged) != sha:
                raise SystemExit(f"모델 검증 실패 · {file}")
            staged.replace(path)


def write_file(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        target = Path(temp) / "file"
        target.write_bytes(data)
        target.chmod(mode)
        target.replace(path)


def desktop_entry(app):
    command = str(app / "voicepad").replace("%", "%%")
    for c in ("\\", '"', "`", "$"):
        command = command.replace(c, "\\" + c)
    command = command.replace("\\", "\\\\")
    return f'''[Desktop Entry]
Type=Application
Name=Voicepad
Name[ko]=Voicepad 받아쓰기
Comment=Local microphone and file transcription
Comment[ko]=오프라인 마이크 받아쓰기와 자막 편집
Exec="{command}"
TryExec={app}/voicepad
Icon={APP_ID}
Terminal=false
Categories=AudioVideo;Audio;
Keywords=Voicepad;Whisper;Microphone;Dictation;받아쓰기;자막;보이스패드;
StartupWMClass={APP_ID}
Actions=Toggle;Captions;

[Desktop Action Toggle]
Name=Start or stop recording
Name[ko]=녹음 시작 또는 종료
Exec="{command}" --toggle

[Desktop Action Captions]
Name=Subtitle editor
Name[ko]=자막 편집기
Exec="{command}" --studio
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gpu", action="store_true", help="NVIDIA CUDA 12 사용자 라이브러리 설치"
    )
    parser.add_argument(
        "--models", choices=list(MAPPINGS), nargs="+", default=["turbo"]
    )
    parser.add_argument(
        "--model-source", type=Path, help="다운로드 대신 모델별 하위 폴더 사용"
    )
    parser.add_argument(
        "--offline", action="store_true", help="기존 uv 캐시와 로컬 모델만 사용"
    )
    opts = parser.parse_args()
    check_host()
    os.umask(0o077)
    APP.mkdir(parents=True, exist_ok=True)
    write_file(MARKER, b"Voicepad for Ubuntu\n")
    uv = ["uv"]
    if opts.offline:
        uv.append("--offline")
    venv = APP / ".venv"
    python = venv / "bin/python"
    if not python.exists():
        execute(*uv, "venv", "--python", "3.12", venv)
    lock = SOURCE / (
        "requirements-cuda.lock" if opts.gpu else "requirements-linux.lock"
    )
    execute(
        *uv,
        "pip",
        "install",
        "--python",
        python,
        "--require-hashes",
        "--only-binary",
        ":all:",
        "-r",
        lock,
    )
    execute(str(python), "-I", "-c", "import av, ctranslate2, faster_whisper, tkinter")
    for name in opts.models:
        prepare_model(name, opts.model_source, opts.offline)
    for file in [
        *SOURCE.glob("*.py"),
        *(SOURCE / "voicepad_linux").glob("*.py"),
        SOURCE / "voicepad_linux/models.json",
        SOURCE / "voicepad_linux/icon.svg",
        SOURCE / "voicepad_linux/panel.js",
        SOURCE / "LICENSE",
        SOURCE / "example-captions.json",
        SOURCE / "STUDIO.md",
        SOURCE / "README.md",
        SOURCE / "UBUNTU.md",
        SOURCE / "voicepad",
    ]:
        if file.name == "install-ubuntu.py":
            continue
        write_file(
            APP / file.relative_to(SOURCE),
            file.read_bytes(),
            0o755 if file.name == "voicepad" else 0o644,
        )
    BIN.parent.mkdir(parents=True, exist_ok=True)
    if not BIN.is_symlink():
        BIN.symlink_to(APP / "voicepad")
    write_file(ICON, (SOURCE / "voicepad_linux/icon.svg").read_bytes())
    write_file(DESKTOP, desktop_entry(APP).encode())
    if shutil.which("desktop-file-validate"):
        execute("desktop-file-validate", DESKTOP)
    print(f"Voicepad 설치 완료 · {BIN}")


if __name__ == "__main__":
    main()
