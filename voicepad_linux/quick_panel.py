"""Optional local GNOME Shell companion. No extension download or system path."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from gi.repository import Gio

from .core import BETA, ROOT
from .quick_keys import launcher

UUID = "voicepad-" + ("beta" if BETA else "cursor") + "@local"
FILES = ("metadata.json", "extension.js", "launcher.json")


def folder():
    data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "gnome-shell/extensions" / UUID


def files():
    metadata = {
        "uuid": UUID,
        "name": "Voicepad · 커서 입력",
        "description": "직접 켠 받아쓰기의 상태와 한 줄 붙여넣기를 지원합니다.",
        "shell-version": ["50"],
        "version": 1,
    }
    return dict(
        zip(
            FILES,
            (
                json.dumps(metadata, ensure_ascii=False).encode(),
                (ROOT / "voicepad_linux/panel.js").read_bytes(),
                json.dumps(launcher(), ensure_ascii=False).encode(),
            ),
            strict=True,
        )
    )


def owned():
    directory = folder()
    return (
        not directory.is_symlink()
        and directory.is_dir()
        and all(
            not (directory / name).is_symlink()
            and (directory / name).is_file()
            and (directory / name).read_bytes() == data
            for name, data in files().items()
        )
    )


def settings():
    if not Gio.SettingsSchemaSource.get_default().lookup("org.gnome.shell", True):
        raise RuntimeError("GNOME Shell 설정이 필요해요.")
    return Gio.Settings.new("org.gnome.shell")


def enabled():
    return owned() and UUID in settings()["enabled-extensions"]


def pause():
    if owned():
        shell = settings()
        if UUID in shell["enabled-extensions"]:
            shell["enabled-extensions"] = [
                x for x in shell["enabled-extensions"] if x != UUID
            ]
            Gio.Settings.sync()
            if enabled():
                raise RuntimeError("확장 프로그램에서 Voicepad를 꺼 주세요.")


def check_version():
    try:
        version = subprocess.run(
            ["gnome-shell", "--version"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout.split()
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("GNOME Shell 50 버전을 확인할 수 없어요.") from error
    if not version or version[-1].split(".")[0] != "50":
        raise RuntimeError("추가 패널은 GNOME Shell 50에서만 사용할 수 있어요.")


def configure(enable):
    target = folder()
    shell = settings()
    if not enable:
        if not owned():
            raise RuntimeError("이 베타와 일치하는 패널이 없어요. 파일을 유지했어요.")
        pause()
        if {p.name for p in target.iterdir()} != set(FILES):
            raise RuntimeError("추가된 파일이 있어 폴더를 유지했어요.")
        for name in FILES:
            (target / name).unlink()
        target.rmdir()
        return "Voicepad 패널을 제거했어요."
    check_version()
    if shell["disable-user-extensions"]:
        raise RuntimeError("GNOME의 사용자 확장이 꺼져 있어요. 기존 설정을 유지했어요.")
    if UUID in shell["disabled-extensions"]:
        raise RuntimeError("확장 프로그램에서 이 패널의 사용을 허용해 주세요.")
    if not owned():
        if (
            target.exists()
            or target.is_symlink()
            or UUID in shell["enabled-extensions"]
        ):
            raise RuntimeError("다른 설치가 있어 기존 패널을 유지했어요.")
        data = files()
        target.mkdir(mode=0o700, parents=True)
        created = []
        try:
            for name, content in data.items():
                file = target / name
                with file.open("xb") as dest:
                    created.append(file)
                    dest.write(content)
        except OSError:
            for file in created:
                file.unlink(missing_ok=True)
            raise
    if not enabled():
        shell["enabled-extensions"] = [*shell["enabled-extensions"], UUID]
        Gio.Settings.sync()
    if not enabled():
        raise RuntimeError("GNOME 확장 프로그램 설정을 확인해 주세요.")
    return (
        "패널을 켰어요. 위쪽에 마이크 메뉴가 안 보이면 로그아웃 후 다시 로그인하세요."
    )
