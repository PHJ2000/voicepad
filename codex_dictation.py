from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
from pathlib import Path

from codex_dictation_settings import (
    APP_NAME,
    APP_VERSION,
    load_settings,
    normalize_language_value,
)
from voicepad_captions import FORMATS, export, read_project, render, transcribe


def file_job(args):
    source = args.transcribe_file
    kind = args.format or (
        args.output.suffix.lower().lstrip(".") if args.output else "txt"
    )
    if kind not in FORMATS:
        raise ValueError("출력 형식을 확인하세요. txt, srt, vtt, json을 지원합니다.")
    if (
        args.output
        and (args.output.exists() or args.output.is_symlink())
        and not args.overwrite
    ):
        raise FileExistsError(
            "출력 파일이 이미 있습니다. 다른 이름을 지정하거나 --overwrite를 사용하세요."
        )
    if not args.output and sys.stdout is None:
        raise ValueError(
            "창 모드 실행 파일에서는 --output으로 저장할 파일을 지정하세요."
        )
    if source.suffix.lower() == ".json":
        cues = read_project(source)
    else:
        cues = transcribe(
            source,
            model=args.model or "small",
            language=normalize_language_value(args.language),
            offline=args.offline,
        )
    if args.output:
        export(cues, kind, args.output, source=source, overwrite=args.overwrite)
    else:
        sys.stdout.write(render(cues, kind).rstrip() + "\n")


def _notice(message, error=False):
    stream = sys.stderr if error else sys.stdout
    if stream is None:
        from tkinter import messagebox

        (messagebox.showerror if error else messagebox.showinfo)(APP_NAME, message)
    else:
        print(message, file=stream)


def main(argv=None):
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    parser = argparse.ArgumentParser(description=APP_NAME)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--version", action="store_true")
    mode.add_argument("--doctor", action="store_true")
    mode.add_argument(
        "--studio", action="store_true", help="마이크 없이 파일과 자막 편집기 열기"
    )
    mode.add_argument(
        "--transcribe-file", type=Path, metavar="FILE", help="녹음, 영상, 자막 프로젝트"
    )
    mode.add_argument("--show-window", action="store_true")
    parser.add_argument(
        "--model", help="파일 전사 모델 이름 또는 로컬 폴더 (기본 small)"
    )
    parser.add_argument("--language", help="auto, ko, en")
    parser.add_argument(
        "--offline", action="store_true", help="파일 모드에서 저장된 모델만 사용"
    )
    parser.add_argument("--format", choices=FORMATS)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument(
        "--overwrite", action="store_true", help="원본을 제외한 지정 출력 파일 교체"
    )
    args = parser.parse_args(argv)
    if args.version:
        _notice(f"{APP_NAME} {APP_VERSION}")
        return 0
    if (args.output or args.format or args.overwrite) and not args.transcribe_file:
        parser.error("파일을 --transcribe-file로 지정하세요.")
    if args.overwrite and not args.output:
        parser.error("--overwrite는 --output과 함께 사용합니다.")
    if (
        args.language
        and normalize_language_value(args.language) == "auto"
        and args.language.lower() not in {"auto", "자동"}
    ):
        parser.error("언어는 auto, ko, en 중에서 지정하세요.")
    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    if args.transcribe_file:
        try:
            file_job(args)
        except Exception as exc:  # noqa: BLE001 - CLI boundary for decoder/model errors
            _notice(f"전사 또는 저장 실패 ({type(exc).__name__})\n{exc}", error=True)
            return 1
        return 0
    if args.doctor:
        from codex_dictation_diagnostics import doctor

        _notice(doctor(load_settings()))
        return 0
    if sys.platform.startswith("linux") and not args.studio:
        launcher = Path(__file__).resolve().with_name("voicepad")
        if launcher.is_file() and (args.show_window or not (args.model or args.language or args.offline)):
            import subprocess

            env = os.environ.copy()
            if not env.get("VOICEPAD_PYTHON") and sys.prefix != sys.base_prefix:
                env["VOICEPAD_PYTHON"] = sys.executable
            return subprocess.call(["/bin/sh", str(launcher)], env=env)
    if args.studio or (os.name != "nt" and not args.show_window):
        from voicepad_studio import open_studio

        open_studio(
            args.model or "small",
            normalize_language_value(args.language),
            force_offline=args.offline,
        )
        return 0
    if os.name != "nt":
        _notice(
            "실시간 받아쓰기는 Windows에서 지원합니다. 파일 전사는 --studio를 사용하세요.",
            error=True,
        )
        return 2
    import tkinter as tk
    from tkinter import ttk

    from codex_dictation_app import App
    from codex_dictation_targeting import acquire_single_instance, fg_info
    from codex_dictation_utils import append_app_log

    if not acquire_single_instance():
        append_app_log("Another instance is already running; exiting duplicate launch")
        return 0
    launch_target = fg_info()
    root = tk.Tk()
    style = ttk.Style()
    if "vista" in style.theme_names():
        style.theme_use("vista")
    App(root, launch_target=launch_target, show_window=args.show_window)
    root.mainloop()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
