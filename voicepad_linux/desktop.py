"""Small desktop helpers shared by the editor and windowless dictation."""

import os
import shutil
import subprocess

from gi.repository import GLib


def dispatch(fn, *args):
    def deliver():
        fn(*args)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(deliver)


def clipboard(text):
    """Keep a requested copy available after exit on Wayland, if wl-copy exists."""
    tool = shutil.which("wl-copy")
    if os.environ.get("WAYLAND_DISPLAY") and tool:
        try:
            # wl-copy detaches. Never put a transcript in the process arguments.
            result = subprocess.run(
                [tool, "--type", "text/plain;charset=utf-8"],
                input=text.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.5,
                check=False,
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return None
