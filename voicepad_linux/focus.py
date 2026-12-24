"""Pin one focused AT-SPI object for the duration of a single gesture.

Only caret / selection offsets, role and state are inspected. Never fetch
an editor's contents, window title, selection contents, or clipboard here.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A  # noqa: E402
from gi.repository import Gio, GLib  # noqa: E402

S = A.StateType
ERRORS = (GLib.Error, AttributeError, TypeError, RuntimeError, ValueError, IndexError)
_ready = False


class Unavailable(RuntimeError):
    pass


class Protected(Unavailable):
    pass


def initialize():
    global _ready
    if _ready:
        return
    (address,) = (
        Gio.bus_get_sync(Gio.BusType.SESSION)
        .call_sync(
            "org.a11y.Bus",
            "/org/a11y/bus",
            "org.a11y.Bus",
            "GetAddress",
            None,
            GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NONE,
            350,
            None,
        )
        .unpack()
    )
    os.environ["AT_SPI_BUS_ADDRESS"] = address
    A.init()
    A.set_timeout(160, 300)
    _ready = True


def _focused(window, deadline):
    if window.get_collection_iface():
        match = A.CollectionMatchType.ALL
        query = A.MatchRule.new(
            A.StateSet.new([S.FOCUSED]), match, {}, match, [], match, [], match, False
        )
        return window.get_matches(query, A.CollectionSortOrder.CANONICAL, 2, True)
    # GTK 4 doesn't expose Collection. Bound tree traversal, especially for
    # apps with large lists. An incomplete answer is never an input target.
    todo = [window]
    count = 0
    result = []
    while todo:
        obj = todo.pop()
        count += 1
        if count > 1600 or time.monotonic() > deadline:
            raise Unavailable()
        if not obj:
            continue
        state = obj.get_state_set()
        if state.contains(S.FOCUSED):
            result.append(obj)
        if not state.contains(S.MANAGES_DESCENDANTS):
            size = obj.get_child_count()
            if size > 1600 - count - len(todo):
                raise Unavailable()
            todo.extend(obj.get_child_at_index(i) for i in range(size))
    return result


@dataclass(frozen=True)
class Position:
    terminal: bool
    caret: int = 0
    length: int = 0
    selection: tuple = ()
    uncertain: bool = False


def position(obj):
    role = obj.get_role()
    state = obj.get_state_set().contains
    if role == A.Role.PASSWORD_TEXT:
        raise Protected()
    if any(state(flag) for flag in (S.READ_ONLY, S.DEFUNCT, S.STALE)):
        raise Unavailable()
    if not all(state(flag) for flag in (S.FOCUSED, S.SENSITIVE, S.SHOWING, S.VISIBLE)):
        raise Unavailable()
    if role == A.Role.TERMINAL:
        return Position(True)
    if not state(S.EDITABLE) or not obj.get_text_iface():
        raise Unavailable()
    # Some browsers expose a separate focused descendant under a password.
    parent = obj
    for _ in range(48):
        if parent.get_role() == A.Role.PASSWORD_TEXT:
            raise Protected()
        parent = parent.get_parent()
        if not parent or parent.get_role() == A.Role.APPLICATION:
            break
    else:
        raise Unavailable()
    caret = A.Text.get_caret_offset(obj)
    size = A.Text.get_character_count(obj)
    count = A.Text.get_n_selections(obj)
    if not 0 <= caret <= size or count not in (0, 1):
        raise Unavailable()
    selection = ()
    if count:
        region = A.Text.get_selection(obj, 0)
        selection = region.start_offset, region.end_offset
        if min(selection) < 0 or max(selection) > size or selection[0] == selection[1]:
            raise Unavailable()
    # GtkEntry with visibility=False in GTK 4 can expose the exact same
    # role, states and actions as a plain entry. Never probe its contents.
    uncertain = (
        not state(S.MULTI_LINE)
        and not state(S.SINGLE_LINE)
        and obj.get_attributes().get("toolkit") == "GTK"
    )
    return Position(False, caret, size, selection, uncertain)


def locate(pid=0):
    initialize()
    deadline = time.monotonic() + 0.55
    windows = []
    for app in A.get_desktop(0):
        if not app or pid and app.get_process_id() != pid:
            continue
        if time.monotonic() > deadline:
            raise Unavailable()
        for win in app:
            if win and win.get_state_set().contains(S.ACTIVE):
                windows.append(win)
    if len(windows) != 1:
        raise Unavailable()
    window = windows[0]
    targets = _focused(window, deadline)
    if len(targets) != 1 or time.monotonic() > deadline:
        raise Unavailable()
    return window, targets[0], position(targets[0])


class Pin:
    """Reject a switch away and back, even if the final caret looks identical."""

    def __init__(self, pid=0):
        self.pid = pid
        self.window, self.field, self.at = locate(pid)
        self.changed = False
        self.listener = A.EventListener.new(self._watch, None)
        self.events = []
        events = ["window:deactivate", "object:state-changed:focused"]
        if not self.at.terminal:
            events.extend(("object:text-caret-moved", "object:text-selection-changed"))
        try:
            for event in events:
                if not self.listener.register_with_app(
                    event, [], self.field.get_application()
                ):
                    raise Unavailable()
                self.events.append(event)
        except ERRORS:
            self.close()
            raise

    def _watch(self, event, *_):
        if event.source == self.field or event.source == self.window:
            self.changed = True

    def close(self):
        for event in self.events:
            try:
                self.listener.deregister(event)
            except ERRORS:
                pass
        self.events.clear()
        self.listener = None

    def valid(self):
        try:
            if self.changed or not self.listener:
                return False
            window, field, at = locate(self.pid)
            return (
                not self.changed
                and window == self.window
                and field == self.field
                and at == self.at
            )
        except ERRORS:
            return False

    def strategy(self, replace, terminals, panel, single_line=False):
        if self.at.terminal:
            return "terminal" if terminals and panel else "no-terminal"
        if self.at.uncertain and not single_line:
            return "confirm"
        if self.at.selection and not replace:
            return "selection"
        if not self.at.selection and self.field.get_editable_text_iface():
            return "direct"
        return "paste" if panel else "no-panel"

    def insert(self, text):
        # There is deliberately no keystroke fallback after a write. A timeout
        # or a length limit may mean that some text has already been inserted.
        if self.at.terminal or self.at.selection or not self.valid():
            return "moved"
        at = self.at
        try:
            if not A.EditableText.insert_text(
                self.field, at.caret, text, len(text.encode("utf-8"))
            ):
                return "partial"
            if A.Text.get_character_count(self.field) != at.length + len(text):
                return "partial"
            end = at.caret + len(text)
            current = A.Text.get_caret_offset(self.field)
            if current == at.caret and self.field.get_state_set().contains(S.FOCUSED):
                A.Text.set_caret_offset(self.field, end)
            return "direct" if A.Text.get_caret_offset(self.field) == end else "partial"
        except ERRORS:
            return "partial"


def continuation(pin):
    # No reference to the accessible object survives the gesture.
    if pin.at.selection or pin.at.terminal:
        return None
    return (pin.field.app.bus_name, pin.field.path, pin.at.caret, pin.at.length)
