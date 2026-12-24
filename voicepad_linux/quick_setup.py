# ruff: noqa: E402 -- choose the GTK version before importing the desktop modules.
"""Opt-in controls. Only opening setup creates this window."""

from __future__ import annotations

import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import quick_keys, quick_panel
from .core import APP_ID, BETA, OUTPUTS, Preferences


def run_command(action, complete):
    """GNOME can take a moment to change a binding, never block the UI."""
    flags = Gio.SubprocessFlags
    try:
        proc = Gio.Subprocess.new(
            [*quick_keys.launcher(), "--quick", action],
            flags.STDOUT_PIPE | flags.STDERR_MERGE,
        )
    except GLib.Error:
        complete(False, "실행 경로를 확인하세요.")
        return

    def result(child, reply):
        try:
            _, out, _ = child.communicate_utf8_finish(reply)
            complete(child.get_successful(), out.strip())
        except GLib.Error:
            complete(False, "단축키 설정을 확인할 수 없어요.")

    proc.communicate_utf8_async(None, None, result)


class Setup(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(
            application=app,
            title="Voicepad · 창 없이 쓰기",
            default_width=530,
            default_height=775,
        )
        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        toolbar = Adw.ToolbarView()
        self.overlay.set_child(toolbar)
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)
        self.page = Adw.PreferencesPage()
        toolbar.set_content(self.page)
        self.prefs = Preferences.load()
        self.rows = {}
        self.busy = False
        first = Adw.PreferencesGroup(
            title="창 없이 받아쓰기" + ("  ·  독립 베타" if BETA else ""),
            description="원하는 입력칸에서 단축키로 시작하고, 같은 키로 마치세요. 이 창을 닫아도 됩니다.",
        )
        self.page.add(first)
        self.main = Adw.ActionRow(title="전역 단축키")
        self.start = Gtk.Button(valign=Gtk.Align.CENTER)
        self.start.connect(
            "clicked", lambda *_: self.command("off" if quick_keys.current() else "on")
        )
        self.main.add_suffix(self.start)
        first.add(self.main)
        self.shortcuts = Adw.ActionRow(title="녹음 취소 · 마지막 문장")
        first.add(self.shortcuts)
        output = Adw.PreferencesGroup(
            title="입력 방식",
            description="마지막 결과를 3분간 메모리에만 보관합니다. 입력 위치가 바뀌면 직접 복사하세요.",
        )
        self.page.add(output)
        self.mode = Adw.ComboRow(
            title="녹음을 마치면",
            model=Gtk.StringList.new(list(OUTPUTS.values())),
            selected=list(OUTPUTS).index(self.prefs.output),
        )
        self.mode.connect(
            "notify::selected",
            lambda row, _: self.save("output", list(OUTPUTS)[row.get_selected()]),
        )
        output.add(self.mode)
        self.switch(
            output,
            "separate",
            "이어 말할 때 한 칸 띄우기",
            "같은 커서에서 연속으로 직접 입력할 때 적용합니다.",
        )
        self.switch(
            output,
            "single_line",
            "GTK 4 한 줄 칸에도 자동 입력",
            "가려진 글자를 구분하지 못할 수 있어요. 기본은 마지막 문장 입력 단축키로 한 번 더 확인합니다.",
        )
        self.switch(
            output,
            "spoken",
            "음성 명령",
            "‘보이스패드 복사’, ‘보이스패드 영어’, ‘보이스패드 1번 복사’처럼 말하세요.",
        )
        panel = Adw.PreferencesGroup(
            title="브라우저와 터미널 · GNOME 50",
            description="추가 패널이 붙여넣기 키를 대신 누릅니다. 일반 텍스트 클립보드는 복원하지만 관리자가 사본을 남길 수 있습니다.",
        )
        self.page.add(panel)
        self.panel = Adw.ActionRow(title="GNOME 패널")
        self.connect_panel = Gtk.Button(valign=Gtk.Align.CENTER)
        self.connect_panel.connect(
            "clicked",
            lambda *_: self.command(
                "remove-panel" if quick_panel.enabled() else "panel"
            ),
        )
        self.panel.add_suffix(self.connect_panel)
        panel.add(self.panel)
        self.remove = Adw.ActionRow(title="꺼진 패널 파일 제거", activatable=True)
        self.remove.add_suffix(Gtk.Image.new_from_icon_name("user-trash-symbolic"))
        self.remove.connect("activated", lambda *_: self.command("remove-panel"))
        panel.add(self.remove)
        self.switch(
            panel,
            "terminal",
            "터미널 한 줄 붙여넣기",
            "Enter는 누르지 않습니다. 터미널의 암호 프롬프트는 감지할 수 없으니 사용하지 마세요.",
        )
        self.switch(
            panel,
            "replace_selection",
            "선택한 글을 받아쓰기로 교체",
            "같은 입력칸의 선택 범위가 유지된 경우에만 교체합니다.",
        )
        more = Adw.PreferencesGroup(title="관리")
        self.page.add(more)
        self.link(
            more,
            "마지막 문장과 번호별 보관함 비우기",
            "edit-clear-symbolic",
            lambda *_: self.command("forget"),
        )
        self.link(
            more, "편집기 · 마이크 · 언어 · 교정 사전", "go-next-symbolic", self.editor
        )
        self.refresh()

    def editor(self, *_):
        Gio.Subprocess.new(quick_keys.launcher(), Gio.SubprocessFlags.NONE)
        self.close()

    def switch(self, group, key, name, help_text):
        row = Adw.SwitchRow(
            title=name, subtitle=help_text, active=getattr(self.prefs, key)
        )
        row.connect("notify::active", lambda *_: self.save(key, row.get_active()))
        self.rows[key] = row
        group.add(row)

    def link(self, group, label, icon, action):
        row = Adw.ActionRow(title=label, activatable=True)
        row.add_suffix(Gtk.Image.new_from_icon_name(icon))
        row.connect("activated", action)
        group.add(row)

    def save(self, key, value):
        if getattr(self.prefs, key) == value:
            return
        p = Preferences.load()
        setattr(p, key, value)
        try:
            p.save()
            self.prefs = p
        except OSError:
            if key == "output":
                self.mode.set_selected(list(OUTPUTS).index(self.prefs.output))
            else:
                self.rows[key].set_active(getattr(self.prefs, key))
            self.show_note("설정을 저장하지 못했어요.")

    def show_note(self, message):
        self.overlay.add_toast(
            Adw.Toast(title=GLib.markup_escape_text(message[:180]), timeout=5)
        )

    def command(self, action):
        if self.busy:
            return
        self.busy = True
        self.page.set_sensitive(False)

        def done(success, message):
            self.busy = False
            self.page.set_sensitive(True)
            self.refresh()
            if not success:
                self.show_note(message or "연결 상태를 확인하세요.")
            else:
                self.show_note(
                    {
                        "on": "단축키를 켰어요. 이 창을 닫아도 돼요.",
                        "off": "단축키와 녹음, 패널을 껐어요.",
                        "forget": "보관한 결과를 지웠어요.",
                    }.get(action, message)
                )

        run_command(action, done)

    def refresh(self):
        items = quick_keys.current()
        self.start.set_label("끄기" if items else "켜기")
        self.start.set_css_classes(
            ["destructive-action" if items else "suggested-action"]
        )
        self.main.set_subtitle(
            (items or quick_keys.bindings())[0].display
            + ("   ·   켜짐" if items else "   ·   꺼짐")
        )
        self.shortcuts.set_visible(bool(items))
        if items:
            self.shortcuts.set_subtitle(
                "\n".join(f"{i.display}   {i.label}" for i in items[1:])
            )
        on = quick_panel.enabled()
        self.remove.set_visible(not on and quick_panel.owned())
        self.connect_panel.set_label("제거" if on else "연결")
        self.connect_panel.set_sensitive(bool(items) or on)
        for key in ("terminal", "replace_selection"):
            self.rows[key].set_sensitive(on)
        self.panel.set_subtitle(
            "먼저 전역 단축키를 켜세요."
            if not items
            else "첫 연결 후 다시 로그인하세요."
        )
        if on:

            def show_status(ok, output):
                try:
                    if ok and json.loads(output)["panel"] and quick_panel.enabled():
                        self.panel.set_subtitle(
                            "연결됨 · 상단 마이크 메뉴를 사용하세요."
                        )
                except (ValueError, KeyError, TypeError):
                    pass

            run_command("status", show_status)


def show():
    app = Adw.Application(application_id=APP_ID + ".Setup")
    app.connect(
        "activate",
        lambda active: (active.get_active_window() or Setup(active)).present(),
    )
    return app.run(["voicepad-setup"])
