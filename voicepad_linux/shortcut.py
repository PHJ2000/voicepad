"""One opt-in GNOME custom key, removed only if it still belongs to Voicepad."""

from __future__ import annotations

import shlex

from gi.repository import Gio

from .core import PREVIEW, ROOT, SHORTCUT

MANAGER = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = MANAGER + ".custom-keybinding"
FIELD = "custom-keybindings"
SLOT = (
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/voicepad-linux/"
)
NAME = "Voicepad · 받아쓰기"
COMMAND = shlex.join([str(ROOT / "voicepad"), "--toggle"])


def manager_settings():
    schemas = Gio.SettingsSchemaSource.get_default()
    if not all(schemas.lookup(k, True) for k in (MANAGER, CUSTOM)):
        raise RuntimeError("GNOME 사용자 단축키를 사용할 수 없어요.")
    return Gio.Settings.new(MANAGER)


def _open():
    if PREVIEW:
        raise RuntimeError("미리 실행 중에는 전역 단축키를 변경할 수 없어요.")
    return manager_settings(), Gio.Settings.new_with_path(CUSTOM, SLOT)


def active():
    try:
        manager, slot = _open()
        return (
            SLOT in manager[FIELD]
            and slot["name"] == NAME
            and slot["command"] == COMMAND
            and slot["binding"] == SHORTCUT
        )
    except RuntimeError:
        return False


def occupied(manager, binding=SHORTCUT, skip=SLOT):
    from gi.repository import Gtk

    def same(a):
        return (
            isinstance(a, str)
            and a
            and Gtk.accelerator_parse(a) == Gtk.accelerator_parse(binding)
        )

    for path in manager[FIELD]:
        if path != skip and same(Gio.Settings.new_with_path(CUSTOM, path)["binding"]):
            return True
    src = Gio.SettingsSchemaSource.get_default()
    for name in (
        MANAGER,
        "org.gnome.desktop.wm.keybindings",
        "org.gnome.shell.keybindings",
        "org.gnome.mutter.keybindings",
        "org.gnome.mutter.wayland.keybindings",
    ):
        schema = src.lookup(name, True)
        if schema:
            settings = Gio.Settings.new(name)
            for key in schema.list_keys():
                val = settings[key]
                if key != FIELD and any(
                    same(a) for a in (val if isinstance(val, list) else [val])
                ):
                    return True
    return False


def set_enabled(enabled):
    manager, slot = _open()
    if active() == enabled:
        return
    if not manager.is_writable(FIELD) or not all(
        slot.is_writable(k) for k in ("name", "binding", "command")
    ):
        raise RuntimeError("GNOME 단축키 설정에 쓸 수 없어요.")
    if enabled:
        if SLOT in manager[FIELD] or any(
            slot[k] for k in ("name", "command", "binding")
        ):
            raise RuntimeError(
                "같은 위치에 사용자 단축키가 있어요. 키보드 설정에서 확인하세요."
            )
        if occupied(manager):
            raise RuntimeError(
                "Ctrl + Alt + V가 이미 사용 중이에요. 기존 단축키를 유지했어요."
            )
        slot.delay()
        slot["name"], slot["command"], slot["binding"] = NAME, COMMAND, SHORTCUT
        slot.apply()
        manager[FIELD] = [*manager[FIELD], SLOT]
    else:
        manager[FIELD] = [p for p in manager[FIELD] if p != SLOT]
        for key in ("name", "binding", "command"):
            slot.reset(key)
    Gio.Settings.sync()
    if active() != enabled:
        raise RuntimeError("GNOME 단축키 설정을 확인할 수 없어요.")
