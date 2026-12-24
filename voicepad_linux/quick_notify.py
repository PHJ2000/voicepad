"""Short-lived status bubbles. Transcripts are never put in desktop history."""

from gi.repository import Gio, GLib


class Notice:
    def __init__(self, bus):
        self.bus = bus
        self.id = 0
        self.counter = 0

    def show(self, message, recording=False):
        self.counter += 1
        stamp = self.counter

        def done(obj, result):
            try:
                answer = obj.call_finish(result)
                if stamp == self.counter:
                    self.id = answer.unpack()[0]
            except GLib.Error:
                pass

        params = GLib.Variant(
            "(susssasa{sv}i)",
            (
                "Voicepad",
                self.id,
                "audio-input-microphone-symbolic",
                "Voicepad · 듣는 중" if recording else "Voicepad",
                GLib.markup_escape_text(message),
                [],
                {"transient": GLib.Variant("b", True)},
                2800,
            ),
        )
        self.bus.call(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            params,
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            done,
        )
