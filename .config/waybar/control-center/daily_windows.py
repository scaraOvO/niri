from pathlib import Path
import subprocess
from threading import Thread

from hotkeys import Gtk, Gdk, GtkLayerShell, label
import appearance
from gi.repository import GLib

from popup_motion import PopupMotion
from daily_tools import children, storage_action, usb_disks


class DailyWindow(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.scaraovo.DuskDaily.storage")
        self.busy = False
        self.provider = None

    def do_activate(self):
        if self.get_windows():
            self.motion.close()
            return
        self.window = Gtk.ApplicationWindow(application=self)
        self.window.set_decorated(False)
        self.window.set_name("dusk-control")
        self.window.get_style_context().add_class("dusk-storage")
        self.window.set_visual(self.window.get_screen().get_rgba_visual())
        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_namespace(self.window, "dusk-daily")
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(self.window, GtkLayerShell.KeyboardMode.ON_DEMAND)
        GtkLayerShell.set_exclusive_zone(self.window, -1)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.RIGHT, True)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.TOP, 59)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.RIGHT, 112)
        self.window.set_default_size(1, 1)
        self.provider = Gtk.CssProvider()
        self.theme_revision = None
        self.reload_theme()
        theme_timer = GLib.timeout_add_seconds(1, self.reload_theme)
        self.window.connect("destroy", lambda *_: GLib.source_remove(theme_timer))
        Gtk.StyleContext.add_provider_for_screen(self.window.get_screen(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, name="frame")
        self.frame.set_size_request(410, 256)
        self.motion = PopupMotion(self.window, self.frame, 225, grow_width=False)
        header = Gtk.Box(spacing=8)
        header.pack_start(label("可移动存储", "storage-title"), True, True, 0)
        close = Gtk.Button(label="关闭")
        close.connect("clicked", lambda *_: self.motion.close())
        header.pack_end(close, False, False, 0)
        self.frame.pack_start(header, False, False, 0)
        self.message = label("", "muted")
        self.message.set_line_wrap(True)
        self.frame.pack_end(self.message, False, False, 0)
        self.window.connect("key-press-event", self.keys)
        self.storage()
        self.motion.show()

    def reload_theme(self):
        here = Path(__file__).resolve().parent
        mode = appearance.effective()
        revision = (mode, (here / "wallpaper-palette.css").stat().st_mtime_ns)
        if revision != self.theme_revision:
            self.provider.load_from_path(str(here / "style.css"))
            self.window.get_settings().set_property("gtk-application-prefer-dark-theme", mode == "dark")
            self.theme_revision = revision
        return True

    def keys(self, _window, event):
        if event.keyval == Gdk.KEY_Escape:
            self.motion.close()
            return True
        return False

    def button(self, title, action, along=None):
        button = Gtk.Button(label=title)
        button.connect("clicked", lambda *_: action())
        if along is not None:
            along.pack_start(button, False, False, 0)
        return button

    def scroll(self, widget, height=180):
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_min_content_height(height)
        scroll.add(widget)
        return scroll

    def storage(self):
        self.devices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.frame.pack_start(self.scroll(self.devices, 195), True, True, 0)
        self.frame.pack_start(self.button("刷新设备", self.refresh_devices), False, False, 0)
        self.refresh_devices()

    def refresh_devices(self):
        for child in self.devices.get_children():
            child.destroy()
        disks = usb_disks()
        if not disks:
            self.devices.pack_start(label("当前没有可移动存储设备", "muted"), False, False, 0)
        for disk in disks:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("slider-card")
            name = (disk.get("model") or disk["path"]).strip()
            gigabytes = disk["size"] / 1_000_000_000
            card.pack_start(label(f"{name} · {gigabytes:.1f} GB", "track"), False, False, 0)
            for volume in children(disk):
                mounts = [path for path in volume.get("mountpoints", []) if path]
                if not volume.get("fstype") and not mounts:
                    continue
                row = Gtk.Box(spacing=7)
                row.pack_start(label(volume.get("label") or volume["path"]), True, True, 0)
                if mounts:
                    self.button("打开", lambda path=mounts[0]: subprocess.Popen(["xdg-open", path]), row)
                    self.button("卸载", lambda d=disk["path"], v=volume["path"]: self.storage_request(d, v, "unmount"), row)
                else:
                    self.button("挂载", lambda d=disk["path"], v=volume["path"]: self.storage_request(d, v, "mount"), row)
                card.pack_start(row, False, False, 0)
            card.pack_start(self.button("安全弹出", lambda dev=disk["path"]: self.storage_request(dev, dev, "power-off")), False, False, 0)
            self.devices.pack_start(card, False, False, 0)
        self.devices.show_all()

    def storage_request(self, drive, device, command):
        if self.busy:
            return
        if command == "power-off":
            prompt = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                       buttons=Gtk.ButtonsType.OK_CANCEL,
                                       text="卸载此设备上的卷并安全弹出？")
            accepted = prompt.run() == Gtk.ResponseType.OK
            prompt.destroy()
            if not accepted:
                return
        self.busy = True
        self.hold()

        def work():
            message = "操作完成"
            try:
                disk = next((disk for disk in usb_disks() if disk["path"] == drive), None)
                if not disk:
                    raise ValueError("设备已经断开。")
                volumes = list(children(disk))
                if not any(item["path"] == device for item in volumes):
                    raise ValueError("分区已经断开。")
                if command in ("power-off", "unmount"):
                    affected = volumes if command == "power-off" else [v for v in volumes if v["path"] == device]
                    for volume in affected:
                        mounts = [path for path in volume.get("mountpoints", []) if path]
                        if mounts and not all(path.startswith(("/run/media/", "/media/", "/mnt/")) for path in mounts):
                            raise ValueError("设备包含系统挂载，已取消。")
                    if command == "power-off":
                        for volume in reversed(affected):
                            if any(volume.get("mountpoints", [])):
                                storage_action("unmount", volume["path"])
                storage_action(command, device)
            except subprocess.CalledProcessError as error:
                message = (error.stderr or str(error)).strip()
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                message = str(error)
            GLib.idle_add(finished, message)

        def finished(message):
            self.busy = False
            if self.get_windows():
                self.message.set_text(message)
                self.refresh_devices()
            self.release()
            return False

        Thread(target=work, daemon=True).start()
