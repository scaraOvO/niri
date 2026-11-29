from concurrent.futures import ThreadPoolExecutor
import re
import subprocess

from hotkeys import Gtk, label
from gi.repository import GLib, Pango

from daily_tools import audio_state, run


def output_selector(max_chars):
    combo = Gtk.ComboBoxText()
    combo.set_popup_fixed_width(True)
    for renderer in combo.get_cells():
        if isinstance(renderer, Gtk.CellRendererText):
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_property("width-chars", min(12, max_chars))
            renderer.set_property("max-width-chars", max_chars)
    combo.connect("changed", lambda widget: widget.set_tooltip_text(widget.get_active_text()))
    return combo


class ApplicationAudio(Gtk.Expander):
    def __init__(self):
        super().__init__(label="应用独立音量与输出设备")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(self.body)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.widgets = {}
        self.signature = None
        self.updating = False
        self.closed = False
        self.timer = GLib.timeout_add_seconds(2, self.refresh)
        self.connect("notify::expanded", lambda *_: self.refresh())
        self.connect("destroy", self.close)

    def close(self, *_):
        self.closed = True
        GLib.source_remove(self.timer)
        for row in self.widgets.values():
            row.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def refresh(self):
        if not self.closed and self.get_expanded() and self.pending is None:
            self.pending = self.pool.submit(self.snapshot)
            self.pending.add_done_callback(lambda future: GLib.idle_add(self.update, future))
        return True

    @staticmethod
    def snapshot():
        streams, sinks = audio_state()
        try:
            default = run("pactl", "get-default-sink")
        except (OSError, subprocess.SubprocessError):
            default = ""
        return streams, sinks, default

    def command(self, *arguments):
        if not self.closed:
            def execute():
                try:
                    run("pactl", *map(str, arguments))
                except (OSError, subprocess.SubprocessError):
                    GLib.idle_add(self.status.set_text, "设备或应用已断开，或音频服务拒绝了操作。")
                GLib.idle_add(self.refresh)
            self.pool.submit(execute)

    def update(self, future):
        self.pending = None
        if self.closed:
            return False
        streams, sinks, default = future.result()
        signature = (tuple((s["index"], self.name(s)) for s in streams),
                     tuple((s["name"], s["description"]) for s in sinks))
        self.updating = True
        if signature != self.signature:
            for row in self.widgets.values():
                row.cancel()
            self.widgets.clear()
            for widget in self.body.get_children():
                widget.destroy()
            self.signature = signature
            header = Gtk.Box(spacing=10)
            header.pack_start(label("默认输出"), False, False, 0)
            self.outputs = output_selector(36)
            for sink in sinks:
                self.outputs.append(sink["name"], sink["description"])
            self.outputs.connect("changed", self.default_changed)
            header.pack_start(self.outputs, True, True, 0)
            self.body.pack_start(header, False, False, 0)
            self.status = label("" if streams else "当前没有播放音频的应用", "muted")
            self.body.pack_start(self.status, False, False, 0)
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroll.set_max_content_height(250)
            scroll.set_propagate_natural_height(True)
            rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            scroll.add(rows)
            self.body.pack_start(scroll, False, False, 0)
            for stream in streams:
                row = StreamRow(self, stream, sinks)
                self.widgets[stream["index"]] = row
                rows.pack_start(row, False, False, 0)
            self.body.show_all()
        self.outputs.set_active_id(default)
        for stream in streams:
            self.widgets[stream["index"]].sync(stream)
        self.updating = False
        return False

    @staticmethod
    def name(stream):
        props = stream["properties"]
        return props.get("application.name") or props.get("media.name") or f"音频流 {stream['index']}"

    def default_changed(self, combo):
        if not self.updating and combo.get_active_id():
            self.command("set-default-sink", combo.get_active_id())


class StreamRow(Gtk.Box):
    def __init__(self, owner, stream, sinks):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.owner = owner
        self.index = stream["index"]
        self.write_timer = 0
        self.dragging = False
        title = Gtk.Box(spacing=7)
        name = label(owner.name(stream))
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_max_width_chars(34)
        name.set_tooltip_text(name.get_text())
        title.pack_start(name, True, True, 0)
        self.mute = Gtk.ToggleButton(label="静音")
        self.mute.connect("toggled", lambda button: self.change("set-sink-input-mute", int(button.get_active())))
        title.pack_end(self.mute, False, False, 0)
        self.pack_start(title, False, False, 0)
        controls = Gtk.Box(spacing=7)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
        self.scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale.connect("format-value", lambda _w, value: f"{value:.0f}%")
        self.scale.connect("value-changed", self.changed_volume)
        self.scale.connect("button-press-event", self.drag, True)
        self.scale.connect("button-release-event", self.drag, False)
        self.scale.connect("grab-broken-event", self.drag, False)
        controls.pack_start(self.scale, True, True, 0)
        self.route = output_selector(22)
        for sink in sinks:
            self.route.append(str(sink["index"]), sink["description"])
        self.route.connect("changed", lambda combo: self.change("move-sink-input", combo.get_active_id()))
        controls.pack_end(self.route, False, False, 0)
        self.pack_start(controls, False, False, 0)

    def drag(self, _widget, _event, pressed):
        self.dragging = pressed
        return False

    def cancel(self):
        if self.write_timer:
            GLib.source_remove(self.write_timer)
            self.write_timer = 0

    def change(self, command, value):
        if not self.owner.updating and value is not None:
            self.owner.command(command, self.index, value)

    def changed_volume(self, _scale):
        if not self.owner.updating:
            self.cancel()
            self.write_timer = GLib.timeout_add(85, self.write)

    def write(self):
        self.write_timer = 0
        self.change("set-sink-input-volume", f"{self.scale.get_value():.0f}%")
        return False

    def sync(self, stream):
        values = [int(match[0]) for data in stream.get("volume", {}).values()
                  if (match := re.search(r"\d+", data.get("value_percent", "")))]
        if values and not (self.dragging or self.write_timer):
            self.scale.set_value(sum(values) / len(values))
        self.route.set_active_id(str(stream["sink"]))
        self.mute.set_active(stream["mute"])
