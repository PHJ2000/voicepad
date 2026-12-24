"""A windowless client of the same capture, recognizer and dictionary as the editor."""

from __future__ import annotations

from gi.repository import GLib

from . import quick_keys
from .core import LANGUAGES, Preferences, installed_models
from .desktop import dispatch
from .quick_output import Buffer, safe_line
from .session import Session


def preferences():
    prefs = Preferences.load()
    profiles = installed_models()
    if profiles and prefs.profile not in profiles:
        prefs.profile = profiles[0]
    # No preview will ever be displayed in another app.
    prefs.live = False
    return prefs


HOLD = {
    "confirm": "한 줄 칸을 확인하세요.",
    "moved": "입력 위치가 바뀌었어요.",
    "unknown": "입력할 칸을 확인할 수 없어요.",
    "no-panel": "이 앱은 GNOME 패널 연결이 필요해요.",
    "no-terminal": "터미널 입력은 별도로 켜 주세요.",
    "selection": "선택 영역을 보호했어요.",
    "clipboard": "클립보드 원본을 보호했어요.",
    "busy": "입력 키나 메뉴가 열려 있어요.",
    "hold": "마지막 결과를 3분간 보관해요.",
    "copy-failed": "클립보드에 복사할 수 없어요.",
    "interrupt": "녹음이 중단돼 자동 입력을 막았어요.",
}


class QuickSession:
    def __init__(self, notify, copy, panel=None):
        self.notify = notify
        self.copy = copy
        self.panel = panel
        self.memory = Buffer()
        self.session = Session(preferences(), dispatch, self.event)
        self.pin = None
        self.saved = None
        self.job = 0
        self.copy_key = ""
        self.pending = False
        self.note = "대기 중"
        self.update_keys()

    def update_keys(self):
        items = quick_keys.current()
        self.copy_key = items[2].display if items else "마지막 문장 복사"
        self.key = items[0].display if items else "단축키"
        self.insert_key = items[3].display if items else "마지막 문장 입력"

    def show(self, message, recording=False):
        self.note = message
        if self.panel:
            self.panel.send("status", message=message, state=self.session.state)
        self.notify(message, recording)

    def release(self):
        if self.pending and self.panel:
            self.panel.send("discard", job=self.job)
        self.job += 1
        if self.pin:
            self.pin.close()
        self.pin = self.saved = None
        self.payload = ""
        self.pending = False

    def cancel(self, forget=False, quiet=False):
        self.release()
        self.session.cancel()
        if forget:
            self.memory.clear()
        if not quiet:
            self.show("보관한 결과를 지웠어요." if forget else "녹음을 취소했어요.")

    def close(self):
        self.release()
        self.memory.clear()
        self.session.close()

    def hold(self, reason):
        self.release()
        if reason == "confirm":
            self.show(f"가려진 칸일 수 있어요. 일반 칸이면 {self.insert_key}로 입력")
        else:
            self.show(f"{HOLD[reason]}  {self.copy_key}로 복사")

    def capture(self, manual=False):
        from . import focus

        self.release()
        self.session.prefs = preferences()
        self.saved = self.panel.focus if self.panel else (0, 0)
        self.strategy = "unknown"
        try:
            if self.panel and self.saved[1] < 0:
                raise focus.Protected()
            if self.panel and not self.saved[1]:
                return True
            self.pin = focus.Pin(self.saved[1])
            p = self.session.prefs
            self.strategy = self.pin.strategy(
                p.replace_selection,
                p.terminal,
                bool(self.panel),
                p.single_line or manual,
            )
        except focus.Protected:
            self.release()
            self.show("비밀번호 입력칸에서는 받아쓰기를 시작하지 않아요.")
            return False
        except focus.ERRORS:
            self.strategy = "unknown"
        return True

    def action(self, name):
        state = self.session.state
        if name in ("cancel", "forget"):
            self.cancel(name == "forget")
        elif self.pending or state == "finishing":
            self.show("앞선 받아쓰기를 처리하고 있어요.")
        elif name == "copy":
            self.deliver_copy(self.memory.read())
        elif name == "toggle":
            if state != "idle" or self.capture():
                self.session.toggle(remote=True)
        elif name == "insert" and state == "idle":
            if not self.memory.read():
                self.show("3분 이내에 보관한 문장이 없어요.")
            elif self.capture(manual=True):
                self.deliver(self.memory.read())
        else:
            self.show("먼저 현재 녹음을 마쳐 주세요.")

    def event(self, kind, *args):
        if kind == "state":
            if args[0] == "recording":
                self.show(f"다 말하면 {self.key}를 다시 누르세요.", True)
            elif args[0] == "finishing" and self.panel:
                self.panel.send("status", state="finishing", message="인식 중")
        elif kind == "error":
            self.release()
            self.show(args[0].replace("F8", self.key)[:160])
        elif kind in ("recovered", "text"):
            text = args[0]
            if kind == "recovered" or args[3] != "stop":
                if self.memory.remember(text):
                    self.hold("interrupt")
                else:
                    self.release()
                    self.show("녹음이 중단됐어요.")
                return
            result = self.memory.take(text, self.session.active)
            if result.action == "auto":
                self.deliver(result.value)
                return
            self.release()
            if result.action == "copy":
                self.deliver_copy(result.value)
            elif result.action == "language":
                prefs = Preferences.load()
                prefs.language = result.value
                try:
                    prefs.save()
                    self.show("다음 녹음 언어 · " + LANGUAGES[result.value])
                except OSError:
                    self.show("언어 변경을 저장할 수 없어요.")
            elif result.action == "hold":
                self.hold("hold")
            else:
                self.show(
                    {
                        "empty": "보관한 문장이 없어요.",
                        "unknown": "지원하지 않는 음성 명령이에요.",
                        "stored": f"{result.value}번에 마지막 문장을 보관했어요.",
                        "discard": "이번 녹음을 취소했어요.",
                        "unsafe": "한 줄로 안전하게 입력할 수 없어요.",
                    }[result.action]
                )

    def deliver_copy(self, text):
        if not text:
            self.show("3분 이내에 보관한 문장이 없어요.")
        elif self.panel:
            self.panel.send("copy", text=text)
            self.show("클립보드에 복사했어요.")
        elif self.copy(text):
            self.show("클립보드에 복사했어요.")
        else:
            self.show(f"{HOLD['copy-failed']} wl-copy를 확인하세요.")

    def valid(self):
        return bool(
            self.pin
            and (not self.panel or self.panel.focus == self.saved)
            and self.pin.valid()
        )

    def deliver(self, text):
        from .focus import continuation

        if not safe_line(text):
            self.release()
            self.show("입력할 수 있는 문장이 없어요.")
            return
        if self.strategy in HOLD:
            self.hold(self.strategy)
        elif not self.valid():
            self.hold("moved")
        elif self.strategy == "direct":
            before = continuation(self.pin)
            if (
                self.session.prefs.separate
                and before
                and before == self.memory.previous
            ):
                text = " " + text
            status = self.pin.insert(text)
            self.memory.previous = None
            if status == "direct" and before:
                app, path, caret, count = before
                self.memory.previous = app, path, caret + len(text), count + len(text)
            self.finish(status)
        else:
            self.pending = True
            self.payload = text
            self.panel.send(
                "prepare", job=self.job, epoch=self.saved[0], mode=self.strategy
            )
            GLib.timeout_add(2600, self.timeout, self.job)

    def timeout(self, job):
        if self.pending and job == self.job:
            self.finish("partial")
        return GLib.SOURCE_REMOVE

    def reply(self, message):
        if not self.pending or message.get("job") != self.job:
            return
        if message.get("op") == "ready":
            if not self.payload:
                return
            if not self.valid():
                self.hold("moved")
                return
            text, self.payload = self.payload, ""
            self.panel.send("write", job=self.job, text=text)
        elif message.get("op") == "result":
            self.finish(message["state"])

    def finish(self, state):
        if state in HOLD:
            self.hold(state)
            return
        self.release()
        self.show(
            {
                "direct": "커서에 입력했어요.",
                "paste": "붙여넣기 키를 보냈어요.",
                "terminal": "터미널에 붙여넣기 키를 보냈어요. 전송은 직접 해 주세요.",
            }.get(state, "일부만 입력됐을 수 있어요. 입력칸을 확인하세요.")
        )
