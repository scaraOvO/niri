import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time

import cairo
from popup_motion import Gdk, GLib, Gtk, GtkLayerShell
from gi.repository import Gio, GdkPixbuf

import appearance

SCREENSHOTS = Path.home() / "Pictures/Screenshots"


def run(*args, **kwargs):
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)


def surface(namespace, monitor=None):
    window = Gtk.Window()
    window.set_decorated(False)
    window.set_app_paintable(True)
    window.set_visual(window.get_screen().get_rgba_visual())
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, namespace)
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_exclusive_zone(window, -1)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.NONE)
    if monitor is not None:
        GtkLayerShell.set_monitor(window, monitor)
    return window


def anchor(window, *edges):
    for edge in edges:
        GtkLayerShell.set_anchor(window, getattr(GtkLayerShell.Edge, edge), True)


def color(key, default):
    value = appearance.current_palette().get(key, default)
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


class ScreenshotMonitor:
    def __init__(self):
        self.seen = {}
        self.pending = set()
        self.count = 0
        self.last = 0
        SCREENSHOTS.mkdir(parents=True, exist_ok=True)
        self.monitor = Gio.File.new_for_path(str(SCREENSHOTS)).monitor_directory(
            Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", self.changed)

    def changed(self, _monitor, source, destination, event):
        if event not in (Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                         Gio.FileMonitorEvent.MOVED_IN, Gio.FileMonitorEvent.RENAMED):
            return
        file = destination if event == Gio.FileMonitorEvent.RENAMED and destination else source
        path = Path(file.get_path())
        if path.suffix.lower() == ".png" and path not in self.pending:
            self.pending.add(path)
            GLib.timeout_add(200, self.show, path)

    def show(self, path):
        self.pending.discard(path)
        try:
            mtime = path.stat().st_mtime_ns
            if self.seen.get(path) == mtime:
                return False
            GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 232, 116, True)
        except (OSError, GLib.Error):
            return False
        self.seen[path] = mtime
        if len(self.seen) > 32:
            self.seen.pop(next(iter(self.seen)))
        now = time.monotonic()
        self.count = self.count + 1 if now - self.last < 8 else 1
        self.last = now
        run(sys.executable, "-B", str(Path(__file__).with_name("island.py")),
            "capture", str(path), str(self.count))
        return False


def locate(window_id):
    from desktop_tools import query

    item = next((w for w in query("windows") if w["id"] == window_id and w["is_focused"]), None)
    if not item:
        return
    space = next((w for w in query("workspaces") if w["id"] == item["workspace_id"]), None)
    output = query("outputs").get(space["output"]) if space else None
    layout = item.get("layout") or {}
    position = layout.get("tile_pos_in_workspace_view")
    size = layout.get("tile_size")
    logical = output.get("logical") if output else None
    if not (logical and position and size):
        return
    display = Gdk.Display.get_default()
    monitor = display.get_monitor_at_point(logical["x"] + logical["width"] // 2,
                                           logical["y"] + logical["height"] // 2)
    window = surface("dusk-window-locate", monitor)
    anchor(window, "TOP", "BOTTOM", "LEFT", "RIGHT")
    window.connect("realize", lambda widget: widget.get_window().input_shape_combine_region(
        cairo.Region(), 0, 0))
    start = time.monotonic()
    ink = color("accent", "#f5b895")

    def draw(widget, cr):
        t = min(1, (time.monotonic() - start) / .56)
        x, y = position
        w, h = size
        cr.set_source_rgba(*ink, (1 - t) ** 1.5 * .82)
        cr.set_line_width(3.5)
        cr.rectangle(x + 1, y + 1, max(0, w - 2), max(0, h - 2))
        cr.stroke()
        return False

    css = Gtk.CssProvider()
    css.load_from_data(b"window { background: transparent; }")
    window.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window.connect("draw", draw)
    window.add_tick_callback(lambda widget, _clock: widget.queue_draw() or True)
    window.show_all()
    GLib.timeout_add(590, Gtk.main_quit)
    Gtk.main()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "locate":
        time.sleep(.25)
        locate(int(sys.argv[2]))
    else:
        with (Path(os.environ["XDG_RUNTIME_DIR"]) / "dusk-screenshot-preview.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(0)
            monitor = ScreenshotMonitor()
            Gtk.main()
