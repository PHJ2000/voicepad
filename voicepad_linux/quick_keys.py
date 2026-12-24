"""Explicit global commands. Never migrate, remove or shadow somebody else's key."""

from __future__ import annotations

import shlex
from dataclasses import dataclass

from gi.repository import Gio

from . import shortcut
from .core import BETA, PREVIEW, ROOT


@dataclass(frozen=True)
class Binding:
    action: str
    label: str
    key: str

    @property
    def path(self):
        tag = "beta" if BETA else "linux"
        return f"{shortcut.SLOT[:-1]}-quick-{tag}-{self.action}/"

    @property
    def accelerator(self):
        return "<Control><Alt>" + self.key

    @property
    def display(self):
        prefix = "Ctrl + Alt + " + (
            "Shift + " if self.key.startswith("<Shift>") else ""
        )
        return prefix + self.key[-1].upper()

    @property
    def values(self):
        return {
            "name": "Voicepad · " + self.label,
            "command": shlex.join([*launcher(), "--quick", "key-" + self.action]),
            "binding": self.accelerator,
        }


def key_guard():
    from .quick_output import KeyGuard

    name = "org.gnome.desktop.peripherals.keyboard"
    schema = Gio.SettingsSchemaSource.get_default().lookup(name, True)
    if schema and all(
        schema.has_key(k) for k in ("delay", "repeat-interval", "repeat")
    ):
        prefs = Gio.Settings.new(name)
        if not prefs["repeat"]:
            return KeyGuard(0, 0)
        return KeyGuard(prefs["delay"], prefs["repeat-interval"])
    return KeyGuard(500, 30)


def launcher():
    return [str(ROOT / "voicepad"), *(["--beta"] if BETA else [])]


# The traditional key can keep invoking the installed editor. Offer a second
# full set for side-by-side use, chosen only when a preferred key is busy.
def bindings(extra=False):
    return (
        Binding("toggle", "창 없이 받아쓰기", "m" if extra else "v"),
        Binding("cancel", "녹음 취소", "<Shift>x" if extra else "x"),
        Binding("copy", "마지막 문장 복사", "<Shift>m" if extra else "<Shift>v"),
        Binding("insert", "마지막 문장 입력", "<Shift>b" if extra else "b"),
    )


def slot(item):
    return Gio.Settings.new_with_path(shortcut.CUSTOM, item.path)


def unsafe_on_lock(item):
    row = slot(item)
    schema = row.get_property("settings-schema")
    return schema.has_key("enable-in-lockscreen") and row["enable-in-lockscreen"]


def belongs(item):
    row = slot(item)
    return all(row[key] == value for key, value in item.values.items())


def current():
    try:
        paths = shortcut.manager_settings()[shortcut.FIELD]
        for extra in (False, True):
            items = bindings(extra)
            if all(
                i.path in paths and belongs(i) and not unsafe_on_lock(i) for i in items
            ):
                return items
    except (RuntimeError, TypeError):
        pass
    return ()


def _writable(manager, items):
    if PREVIEW and not BETA:
        raise RuntimeError("독립 베타는 --beta 로 실행해 주세요.")
    if not manager.is_writable(shortcut.FIELD) or not all(
        slot(i).is_writable(key) for i in items for key in i.values
    ):
        raise RuntimeError("이 계정에서는 GNOME 단축키를 변경할 수 없어요.")


def disable():
    manager = shortcut.manager_settings()
    owned = {
        i.path: i for group in (bindings(), bindings(True)) for i in group if belongs(i)
    }
    if not owned:
        return
    _writable(manager, owned.values())
    manager[shortcut.FIELD] = [p for p in manager[shortcut.FIELD] if p not in owned]
    for item in owned.values():
        if belongs(item):
            row = slot(item)
            row.delay()
            for key in item.values:
                row.reset(key)
            row.apply()
    Gio.Settings.sync()


def enable():
    manager = shortcut.manager_settings()
    active = current()
    if active:
        return active
    _writable(manager, bindings())
    before = manager[shortcut.FIELD]
    for item in bindings():
        if (
            item.path in before
            or unsafe_on_lock(item)
            or any(slot(item)[k] for k in item.values)
        ):
            raise RuntimeError(
                "같은 위치에 다른 단축키가 있어요. 기존 설정을 유지했어요."
            )
    for extra in (False, True):
        items = bindings(extra)
        if not any(shortcut.occupied(manager, i.accelerator, i.path) for i in items):
            break
    else:
        raise RuntimeError("두 단축키 조합 모두 사용 중이에요. 기존 설정을 유지했어요.")
    try:
        for item in items:
            row = slot(item)
            row.delay()
            for key, value in item.values.items():
                row[key] = value
            row.apply()
        if manager[shortcut.FIELD] != before:
            raise RuntimeError("키보드 설정이 변경됐어요. 다시 시도하세요.")
        manager[shortcut.FIELD] = [*before, *(i.path for i in items)]
        Gio.Settings.sync()
        if current() != items:
            raise RuntimeError("단축키를 등록할 수 없어요.")
    except Exception:
        disable()
        raise
    return items
