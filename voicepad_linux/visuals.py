"""Native widgets for the meter and recording controls."""

from __future__ import annotations

import math
from collections import deque

import gi

gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gtk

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
