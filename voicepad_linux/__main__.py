from __future__ import annotations

import os
import sys

from .client import python_path, worker_env
from .core import APP_ID, PREVIEW, ROOT, Preferences, installed_models, model_dir


def doctor():
    import shutil
    import subprocess

    from .capture import InputProblem, sources

    print("Voicepad · Ubuntu", flush=True)
    print("화면", os.getenv("XDG_SESSION_TYPE", "unknown"))
    print("오프라인 모델", ", ".join(installed_models()) or "없음")
    for exe in ("pw-dump", "pw-record", "wl-copy"):
        print(exe, "준비" if shutil.which(exe) else "없음")
    try:
        devices = sources()
        for d in devices:
            print("입력", d.label)
    except InputProblem as exc:
        print(exc)
        devices = []
    if not python_path().is_file():
        print("음성 인식 환경 없음")
        return 1
    sys.stdout.flush()
    ret = subprocess.run(
        [
            str(python_path()),
            "-s",
            "-c",
            "from voicepad_linux.worker import gpu_ready; import faster_whisper; print('CUDA', '준비' if gpu_ready() else 'CPU 사용')",
        ],
        cwd=ROOT,
        env=worker_env(),
        check=False,
    )
    return int(
        ret.returncode != 0
        or not installed_models()
        or not devices
        or not shutil.which("pw-record")
    )


def main():
    args = sys.argv[1:]
    if args in (["--help"], ["-h"]):
        print(
            "voicepad [--preview | --beta] [--quick ACTION | --toggle | --cancel | --studio | --doctor | --transcribe-file FILE ...]"
        )
        print(
            "--quick setup | on | terminal-on | off | info | status | toggle | cancel | copy | insert | forget | stop | panel | remove-panel"
        )
        return 0
    if args[:1] == ["--quick"]:
        from .quick import run

        return run(args[1:])
    if args == ["--doctor"]:
        return doctor()
    if PREVIEW and not python_path().is_file():
        print(
            "미리 실행하려면 설치된 Voicepad 인식 환경이 필요해요. UBUNTU.md를 확인하세요.",
            file=sys.stderr,
        )
        return 1
    if args == ["--studio"] or "--transcribe-file" in args:
        if not python_path().is_file():
            print("음성 인식 환경이 없어요.", file=sys.stderr)
            return 1
        profile = Preferences.load().profile
        options = installed_models()
        if profile not in options and options:
            profile = options[0]
        if "--model" not in args and not any(a.startswith("--model=") for a in args):
            args.extend(["--model", str(model_dir() / profile)])
        if "--offline" not in args:
            args.append("--offline")
        os.execve(
            python_path(),
            [str(python_path()), "-s", str(ROOT / "codex_dictation.py"), *args],
            worker_env(),
        )
    if args and args not in (["--toggle"], ["--cancel"]):
        print("voicepad --help 로 명령을 확인하세요.", file=sys.stderr)
        return 2
    from .gui import App, GLib

    GLib.set_application_name("Voicepad")
    GLib.set_prgname(APP_ID)
    return App().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
