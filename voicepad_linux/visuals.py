"""Native widgets for the meter and recording controls."""

from __future__ import annotations

import math
from collections import deque

import gi

gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gtk, Pango

from .core import BOOST_FLOOR, BOOST_LIMIT, LIMIT

CSS = b"""
.vp-hero { background: #28204f; color: #faf9ff; border-radius: 20px; padding: 18px 22px; }
.vp-hero.recording { background: #431934; }
.vp-hero .time { font-size: 32px; font-weight: 700; font-feature-settings: "tnum"; }
.vp-hero .status { color: #d2ccff; font-weight: 600; }
.vp-hero.recording .status { color: #ffc3ce; }
.vp-record { color:#2c1d65; background: #edeaff; border-radius: 25px; padding: 11px 22px; font-weight: bold; }
.vp-record:hover { background: #ffffff; }
.recording .vp-record { background: #ffd9df; color: #661931; }
.vp-cancel { background: alpha(white,.13); color:white; border-radius: 24px; padding: 8px 16px; }
.vp-cancel:hover { background: alpha(white,.23); }
.vp-engine { border-radius: 11px; background: alpha(@accent_bg_color,.14); padding: 4px 10px; font-size: .9em; font-weight: 600; }
.vp-editor { font-size: 17px; line-height: 1.5; }
.vp-muted { opacity: .76; }
.vp-notice { border-radius: 12px; background: alpha(@warning_color,.12); padding: 10px 14px; }
.vp-draft { font-size: 15px; }
.vp-title { font-size: 16px; font-weight: 700; }
.vp-list { background: @card_bg_color; border: 1px solid alpha(currentColor,.12); border-radius: 14px; }
.vp-list textview, .vp-list textview text { background: transparent; }
.vp-action { border-radius: 12px; padding: 9px 15px; }
"""


def label(text, cls=None, *, expand=False, wrap=False):
    widget = Gtk.Label(label=text, xalign=0, hexpand=expand, wrap=wrap)
    if cls:
        widget.add_css_class(cls)
    return widget


def show_message(widget, text):
    """Keep the visibility of a transient label in sync with its contents."""
    widget.set_text(text)
    widget.set_visible(bool(text))


def box(*children, gap=10, column=False, **props):
    b = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL if column else Gtk.Orientation.HORIZONTAL,
        spacing=gap,
        **props,
    )
    for c in children:
        b.append(c)
    return b


def margin(w, x, y):
    w.set_margin_top(y)
    w.set_margin_bottom(y)
    w.set_margin_start(x)
    w.set_margin_end(x)
    return w


def button(icon, text, callback, *, cls=None, hint=None):
    b = Gtk.Button()
    if text:
        child = box(Gtk.Image.new_from_icon_name(icon), label(text), gap=7)
        child.set_halign(Gtk.Align.CENTER)
        b.set_child(child)
    else:
        b.set_icon_name(icon)
    if hint:
        b.set_tooltip_text(hint)
    b.update_property([Gtk.AccessibleProperty.LABEL], [text or hint or ""])
    if cls:
        b.add_css_class(cls)
    b.connect("clicked", lambda _b: callback())
    return b


class Waveform(Gtk.Widget):
    def __init__(self):
        super().__init__(hexpand=True, height_request=52)
        self.levels = deque(maxlen=115)
        self.colors = []
        for spec in ("rgba(211,201,255,0.38)", "#7af0d1", "#ff7181"):
            color = Gdk.RGBA()
            color.parse(spec)
            self.colors.append(color)
        self.rect = Graphene.Rect()

    def reset(self):
        self.levels.clear()
        self.queue_draw()

    def add(self, rms, peak):
        self.levels.append((min(1.0, math.sqrt(rms * 7)), peak > 0.985))
        self.queue_draw()

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        n = max(1, width // 6)
        vals = list(self.levels)[-n:]
        for i in range(n):
            j = i + len(vals) - n
            if j < 0:
                color, a = self.colors[0], 1.5
            else:
                e, clipped = vals[j]
                color = self.colors[2 if clipped else 1]
                a = max(1.5, (height / 2 - 3) * e)
            x = (i + 0.5) * width / n
            self.rect.init(x - 1.5, height / 2 - a, 3, 2 * a)
            snapshot.append_color(color, self.rect)


class RecordingControls:
    """Keep meter updates local to the recording panel."""

    normal = f"F8을 다시 누르면 종료합니다. 한 번에 최대 {LIMIT // 60}분까지 녹음할 수 있어요."
    loud = "입력음이 너무 커요. 마이크와 거리를 두거나 입력 음량을 낮춰 주세요."
    assisted = (
        "작은 목소리 보정이 켜져 있어요. 주변 소리가 크면 마이크에 가까이 말해 주세요."
    )
    faint = "입력음이 작아요. 말이 빠지면 설정에서 ‘작은 목소리 보정’을 켜 보세요."
    quiet = "입력음이 거의 없어요. 마이크와 음소거 상태를 확인하세요."

    def __init__(self, toggle, cancel):
        self.time = label("00:00", "time")
        self.status = label("녹음 대기", "status", expand=True)
        self.meter = Waveform()
        self.toggle_btn = button(
            "audio-input-microphone-symbolic",
            "녹음 시작",
            toggle,
            cls="vp-record",
            hint="녹음 시작 또는 종료  F8",
        )
        self.abort_btn = button(
            "process-stop-symbolic",
            "취소",
            cancel,
            cls="vp-cancel",
            hint="녹음 또는 인식 취소  Esc",
        )
        self.abort_btn.set_visible(False)
        self.key = label("", "status", expand=True)
        self.key.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero = box(
            box(self.status, self.time),
            self.meter,
            box(self.key, self.abort_btn, self.toggle_btn),
            column=True,
            gap=8,
        )
        self.hero.add_css_class("vp-hero")
        self._reset()

    def _reset(self):
        self.second = 0
        self.max_peak = 0.0
        self.loud_until = 0
        self.hint = self.normal
        self.meter.reset()
        self.time.set_text("00:00")

    def set_state(self, state):
        idle = state == "idle"
        self.toggle_btn.set_sensitive(state not in ("finishing", "file"))
        self.abort_btn.set_visible(not idle)
        self.status.set_text(
            {
                "idle": "녹음 대기",
                "starting": "마이크 연결 중",
                "recording": "듣고 있어요",
                "finishing": "받아쓰는 중",
                "file": "파일 인식 중",
            }[state]
        )
        red = state in ("starting", "recording")
        (self.hero.add_css_class if red else self.hero.remove_css_class)("recording")
        control = self.toggle_btn.get_child()
        control.get_first_child().set_from_icon_name(
            "media-playback-stop-symbolic" if red else "audio-input-microphone-symbolic"
        )
        action = "녹음 종료" if red else "녹음 시작"
        control.get_last_child().set_text(action)
        self.toggle_btn.update_property([Gtk.AccessibleProperty.LABEL], [action])
        self.key.set_visible(idle or red)
        self.toggle_btn.set_visible(idle or red)
        if idle or state in ("starting", "file"):
            self._reset()

    def level(self, seconds, rms, peak, *, boost=False):
        """Draw every sample but update the clock and guidance only on change."""
        second = int(seconds)
        if self.second != second:
            self.second = second
            self.time.set_text(f"{second // 60:02d}:{second % 60:02d}")
        self.meter.add(rms, peak)
        self.max_peak = max(self.max_peak, peak)
        if peak > 0.99:
            self.loud_until = seconds + 2
        if seconds < self.loud_until:
            hint = self.loud
        elif seconds > 3 and self.max_peak < BOOST_FLOOR:
            hint = self.quiet
        elif seconds > 3 and self.max_peak < BOOST_LIMIT:
            hint = self.assisted if boost else self.faint
        else:
            hint = self.normal
        if self.hint == hint:
            return None
        self.hint = hint
        return hint
