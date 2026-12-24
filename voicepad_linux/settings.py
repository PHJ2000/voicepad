"""GTK settings and GNOME shortcut controls. No recognition or audio threads."""

from __future__ import annotations

import subprocess

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from . import shortcut
from .core import BETA, DEVICES, KEY_LABEL, PREVIEW, PROFILES, ROOT, Preferences


def show_settings(
    parent, p: Preferences, models, *, persist, update_keys, warm, set_draft
):
    dialog = Adw.PreferencesDialog(title="Voicepad 설정")
    page = Adw.PreferencesPage(title="받아쓰기")
    dialog.add(page)
    group = Adw.PreferencesGroup(
        title="인식",
        description="녹음은 PC 메모리에서 처리합니다. 대기 3분 뒤 모델을 메모리에서 내립니다.",
    )
    page.add(group)

    def combo(data, key, title):
        current = list(data).index(getattr(p, key))
        row = Adw.ComboRow(
            title=title,
            model=Gtk.StringList.new(list(data.values())),
            selected=current,
        )

        def select(*_):
            index = row.get_selected()
            if index < len(data):
                setattr(p, key, list(data)[index])
                persist()

        row.connect("notify::selected", select)
        group.add(row)

    available = {k: PROFILES[k] for k in models}
    if available:
        if p.profile not in available:
            p.profile = next(iter(available))
            persist()
        combo(available, "profile", "모델")
    combo(DEVICES, "device", "연산 장치")

    def switch(group, key, title, subtitle):
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=getattr(p, key))

        def change(*_):
            setattr(p, key, row.get_active())
            persist()

        row.connect("notify::active", change)
        group.add(row)

    switch(
        group,
        "live",
        "녹음 중 미리 보기",
        "중간 결과는 바뀔 수 있어요. 녹음을 마치면 본문에 한 번만 추가합니다.",
    )
    switch(
        group,
        "boost",
        "작은 목소리 보정",
        "작은 마이크 입력을 키워요. 주변 소리도 함께 커질 수 있어요.",
    )
    words = Adw.EntryRow(title="자주 쓰는 단어 · 쉼표로 구분")
    words.set_text(p.words)
    words.set_max_length(180)
    group.add(words)
    group = Adw.PreferencesGroup(
        title="다른 앱에서 사용",
        description="키를 한 번 누르면 시작하고 다시 누르면 종료합니다. 다른 앱에 자동으로 전송하지 않습니다.",
    )
    page.add(group)
    key = Adw.SwitchRow(
        title="전역 단축키",
        subtitle=(
            "미리 실행 중에는 이 창에서 F8을 사용하세요."
            if PREVIEW
            else KEY_LABEL + "   ·   이 앱 안에서는 F8"
        ),
        sensitive=not PREVIEW,
        active=shortcut.active(),
    )
    if BETA:
        from .quick_keys import launcher

        quick = Adw.ActionRow(
            title="창 없이 쓰기",
            subtitle="전역 단축키 · 커서 입력 · 터미널 연결",
            activatable=True,
        )
        quick.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        quick.connect(
            "activated", lambda *_: subprocess.Popen([*launcher(), "--quick", "setup"])
        )
        group.add(quick)
    else:
        group.add(key)

    def change_key(*_):
        if key.get_active() == shortcut.active():
            return
        try:
            shortcut.set_enabled(key.get_active())
        except (RuntimeError, GLib.Error, TypeError, ValueError) as exc:
            key.set_active(shortcut.active())
            dialog.add_toast(Adw.Toast(title=GLib.markup_escape_text(str(exc)[:160])))
        update_keys()

    key.connect("notify::active", change_key)
    switch(
        group,
        "auto_copy",
        "편집기에서 녹음 종료 후 자동 복사" if BETA else "녹음 종료 후 자동 복사",
        "이번에 받아쓴 글로 클립보드를 바꿉니다. 클립보드 관리자가 기록을 저장할 수 있어요.",
    )
    group = Adw.PreferencesGroup(
        title="본문 복구",
        description="이 PC에 미저장 본문 한 건을 평문으로 보관합니다. 녹음과 자막 시간은 담지 않아요. 공용 PC에서는 꺼 두세요.",
    )
    page.add(group)
    keep = Adw.SwitchRow(
        title="임시본 보관",
        subtitle="다음에 이어 쓸 수 있어요. 본문 저장·비우기 또는 이 설정을 끄면 임시본을 삭제합니다.",
        active=p.keep_draft,
    )

    def change_draft(*_):
        if keep.get_active() == p.keep_draft:
            return
        if not set_draft(keep.get_active()):
            keep.set_active(p.keep_draft)
            dialog.add_toast(
                Adw.Toast(
                    title="임시본 설정을 확인하세요. 창을 닫으면 안내가 보입니다."
                )
            )

    keep.connect("notify::active", change_draft)
    group.add(keep)
    group = Adw.PreferencesGroup(title="파일 자막")
    page.add(group)
    studio = Adw.ActionRow(
        title="자막 편집기 열기",
        subtitle="자막 JSON을 열어 구간별 시간과 글을 수정하세요.",
        activatable=True,
    )
    studio.add_suffix(Gtk.Image.new_from_icon_name("document-edit-symbolic"))
    studio.connect(
        "activated",
        lambda *_: subprocess.Popen([str(ROOT / "voicepad"), "--studio"], cwd=ROOT),
    )
    group.add(studio)

    def done(*_):
        p.words = " ".join(words.get_text().split())[:180]
        persist()
        warm()

    dialog.connect("closed", done)
    dialog.present(parent)
