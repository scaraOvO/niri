from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
import calendar
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from threading import Thread

import appearance
import file_shelf
from daily_tools import power_devices
from desktop_tools import active_casts, cast_details
from usage import available_usage
from weather import weather_condition
from weather_cache import cached_weather, saved_city, update_weather

MODE_FILE = appearance.STATE / "island-page"
MODE_NAMES = {"power": "电量与续航", "sharing": "屏幕共享与录制", "weather": "天气", "time": "时间", "date": "日期", "tokens": "Token 用量", "system": "系统占用"}


def pages(usage):
    return ["time", "date", "weather", *(["tokens"] if usage else []), "system", *(["power"] if power_devices() else [])]


def current_page(available):
    try:
        page = MODE_FILE.read_text().strip()
    except OSError:
        page = "time"
    return page if page in available else "time"


def cycle(amount, available):
    MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    page = available[(available.index(current_page(available)) + amount) % len(available)]
    temporary = MODE_FILE.with_name(f"{MODE_FILE.name}.{os.getpid()}.tmp")
    temporary.write_text(page)
    MODE_FILE.with_name("island-scroll-direction").write_text(str(amount))
    temporary.replace(MODE_FILE)


def cpu_ticks():
    with Path("/proc/stat").open() as source:
        ticks = [int(field) for field in source.readline().split()[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


def metrics():
    total, idle = cpu_ticks()
    time.sleep(.065)
    ending, idle_end = cpu_ticks()
    cpu = round(100 * (1 - (idle_end - idle) / max(1, ending - total)))
    memory = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name in ("MemTotal", "MemAvailable"):
            memory[name] = int(value.split()[0]) * 1024
    mem_total = memory["MemTotal"]
    mem_used = mem_total - memory["MemAvailable"]
    disk = shutil.disk_usage("/")
    return cpu, round(mem_used / mem_total * 100), mem_used, mem_total, disk


def compact(value):
    for limit, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1000, "k")):
        if value >= limit:
            return f"{value / limit:.1f}{suffix}"
    return str(value)


def clock_markup(value, mode, compact=False):
    accent = "#9b416b" if mode == "light" else "#ffd09c"
    separator = f'<span foreground="{accent}">:</span>'
    attributes = (
        'weight="750" size="12288" letter_spacing="900"'
        if compact else 'weight="750" letter_spacing="1600"'
    )
    return f'<span {attributes}>{separator.join(value.split(":"))}</span>'


def waybar_text(page, usage):
    now = datetime.now()
    if page == "sharing":
        return '<span foreground="#e66671">●</span>  共享中'
    if page == "time":
        return clock_markup(now.strftime("%H:%M"), appearance.effective(), compact=True)
    if page == "date":
        return "  " + now.strftime("%m/%d")
    if page == "weather":
        saved = cached_weather()
        if "data" in saved:
            _, now, _ = saved["data"]
            symbol, _ = weather_condition(now["weather_code"])
            temperature = f"{now['temperature_2m']:.0f}°"
        else:
            symbol, temperature = "☁", MODE_NAMES["weather"]
        icons = {
            "\u2600": 0xf0599, "\u2601": 0xf0590, "\u224b": 0xf0591,
            "\u2744": 0xf0598, "\u2602": 0xf0597, "\u03df": 0xf0593,
        }
        icon = chr(icons[symbol])
        return f'<span font_family="Symbols Nerd Font Mono" rise="0">{icon}</span>  {temperature}'
    if page == "power":
        devices = power_devices()
        return f"󰁹 {devices[0][1]}%" if devices else "电量"
    if page == "tokens":
        return "  " + "  ·  ".join(f"{short} {compact(counts['total_tokens'])}" for _, short, counts, _ in usage)
    cpu, ram, *_ = metrics()
    return f" {cpu}%   󰍛 {ram}%"


def marker():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    return runtime / "dusk-island-expanded"


def expanded():
    try:
        pid = int(marker().read_text())
        return b"island.py" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except (ValueError, OSError):
        return False


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def status_stream():
    shown_page = previous = None
    caption = old_caption = ""
    next_update = 0
    while True:
        now = time.monotonic()
        if now >= next_update:
            usage = available_usage()
            next_update = now + 1
            update_caption = True
        else:
            update_caption = False
        page = current_page(pages(usage))
        if page != shown_page:
            old_caption = caption
            caption = waybar_text(page, usage)
            try:
                direction = int(MODE_FILE.with_name("island-scroll-direction").read_text())
            except (OSError, ValueError):
                direction = 1
            started = now if shown_page is not None else now - 1
            shown_page = page
        elif update_caption:
            caption = waybar_text(page, usage)
        fraction = min(1, (now - started) / .20)
        markup = caption
        if fraction < 1:
            if fraction < .35 and old_caption:
                phase = fraction / .35
                rise = round(direction * 4500 * phase)
                alpha = round(65535 * (1 - .60 * phase))
                animated = old_caption
            else:
                phase = max(0, (fraction - .35) / .65)
                rise = round(direction * -5800 * (1 - phase) ** 2)
                alpha = round(65535 * (.48 + .52 * phase))
                animated = caption
            markup = f'<span rise="{rise}" alpha="{alpha}">{animated}</span>'
        shelf_count = len(file_shelf.items())
        if shelf_count:
            markup += f'  <span size="small">&#x25A3; {shelf_count}</span>'
        payload = {"text": markup, "class": "expanded" if expanded() else "compact"}
        if payload != previous:
            emit(payload)
            previous = payload
        time.sleep(.045 if fraction < 1 else .095)


def sharing_stream():
    active = previous = False
    leaving = 0
    next_probe = 0
    while True:
        now = time.monotonic()
        if now >= next_probe:
            found = bool(active_casts())
            if active and not found:
                leaving = now + .23
            active = found
            next_probe = now + .35
        state = "active" if active else "leaving" if now < leaving else ""
        if state != previous:
            emit({"text": "\u25cf" if state else "", "class": state,
                  "tooltip": "\u5c4f\u5e55\u5171\u4eab\u4e0e\u5f55\u5236" if active else ""})
            previous = state
        time.sleep(.06 if state == "leaving" else .16)


def show_panel(arguments):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell

    class Island(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.github.scaraovo.DuskIsland",
                             flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.panel = None
            self.closing = False
            self.displayed = None

            self.show_sharing = False
            self.capture = None
            self.capture_timer = 0
            self.shelf_mode = False
            self.shelf_timer = 0

        def open_shelf(self, automatic):
            if self.panel and self.shelf_mode and not automatic:
                self.close()
                return
            if self.capture_timer:
                GLib.source_remove(self.capture_timer)
                self.capture_timer = 0
            self.capture = None
            self.shelf_mode = True
            if self.shelf_timer:
                GLib.source_remove(self.shelf_timer)
                self.shelf_timer = 0
            if automatic and not file_shelf.items():
                self.shelf_timer = GLib.timeout_add(9500, self.expire_shelf)
            if self.panel is None:
                self.do_activate()
            elif not self.closing:
                self.resize_shelf()

        def expire_shelf(self):
            self.shelf_timer = 0
            if not file_shelf.items():
                self.close()
            return False

        def resize_shelf(self):
            if self.shelf_timer and file_shelf.items():
                GLib.source_remove(self.shelf_timer)
                self.shelf_timer = 0
            self.refresh()
            self.expanded_size = self.measure()
            if self.panel.get_mapped():
                self.content.hide()
                self.reveal()

        def do_command_line(self, command):
            args = command.get_arguments()[1:]
            if args in (["shelf"], ["shelf-drop"]):
                self.open_shelf(args == ["shelf-drop"])
                return 0
            if len(args) == 3 and args[0] == "capture":
                if self.shelf_mode:
                    return 0
                path = Path(args[1])
                if not path.is_file() or not args[2].isdecimal():
                    return 2
                self.capture = path, int(args[2])
                if self.capture_timer:
                    GLib.source_remove(self.capture_timer)
                self.capture_timer = GLib.timeout_add(8000, self.expire_capture)
                if self.panel is None:
                    self.do_activate()
                elif not self.closing:
                    self.refresh()
                    self.expanded_size = self.measure()
                    self.content.hide()
                    self.reveal()
                return 0
            self.show_sharing = args == ["sharing-panel"]
            self.do_activate()
            return 0

        def expire_capture(self):
            self.capture_timer = 0
            self.capture = None
            self.close()
            return False

        def capture_view(self, item):
            path, count = item
            caption = "\u622a\u56fe\u5df2\u4fdd\u5b58" if count == 1 else f"\u5df2\u4fdd\u5b58 {count} \u5f20\u622a\u56fe"
            self.print_line(caption, "heading")
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 302, 155, True)
            except GLib.Error:
                return
            self.content.pack_start(Gtk.Image.new_from_pixbuf(pixbuf), False, False, 0)
            row = Gtk.Box(spacing=6)
            row.get_style_context().add_class("island-capture-actions")
            for label, action in (
                ("\u590d\u5236", "copy"), ("\u6253\u5f00", "open"), ("\u76ee\u5f55", "folder"),
            ):
                button = Gtk.Button(label=label)
                button.connect("clicked", lambda _btn, value=action: self.capture_action(path, value))
                row.pack_start(button, True, True, 0)
            self.content.pack_start(row, False, False, 0)

        def capture_action(self, path, action):
            try:
                if action == "copy":
                    with path.open("rb") as source:
                        subprocess.Popen(["wl-copy", "--type", "image/png"], stdin=source)
                else:
                    subprocess.Popen(["xdg-open", str(path.parent if action == "folder" else path)])
            except OSError:
                return
            self.close()

        def do_activate(self):
            if self.panel:
                self.close()
                return
            self.panel = Gtk.ApplicationWindow(application=self)
            self.panel.set_name("dusk-island")
            self.panel.set_decorated(False)
            self.panel.set_default_size(-1, -1)
            self.panel.set_resizable(True)
            self.panel.set_app_paintable(True)
            self.panel.set_visual(self.panel.get_screen().get_rgba_visual())
            self.panel.connect("key-press-event", self.keys)
            self.panel.connect("destroy", self.closed)
            GtkLayerShell.init_for_window(self.panel)
            GtkLayerShell.set_namespace(self.panel, "dusk-island")
            GtkLayerShell.set_layer(self.panel, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_anchor(self.panel, GtkLayerShell.Edge.TOP, True)
            GtkLayerShell.set_margin(self.panel, GtkLayerShell.Edge.TOP, 8)
            GtkLayerShell.set_keyboard_mode(self.panel, GtkLayerShell.KeyboardMode.ON_DEMAND)
            GtkLayerShell.set_exclusive_zone(self.panel, -1)

            self.css = Gtk.CssProvider()
            self.css_revision = None
            Gtk.StyleContext.add_provider_for_screen(self.panel.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.frame.set_name("island-frame")
            self.frame.set_size_request(109, 36)
            self.panel.add(self.frame)
            self.head = Gtk.Button()
            self.head.set_name("island-head")
            self.head.set_size_request(107, 34)
            self.head.connect("clicked", lambda *_: self.close())
            self.frame.pack_start(self.head, False, False, 0)
            self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
            self.content.set_name("island-content")
            self.content.set_size_request(476, 150)
            self.frame.pack_start(self.content, True, True, 0)
            self.refresh()
            self.expanded_size = self.measure()
            self.content.hide()
            self.content.set_no_show_all(True)
            self.panel.show_all()
            marker().write_text(str(os.getpid()))
            GLib.idle_add(self.reveal)
            self.refresh_timer = GLib.timeout_add_seconds(1, self.refresh)

        def measure(self):
            width = self.content.get_preferred_width()[1]
            height = self.content.get_preferred_height_for_width(width)[1]
            return width + 2, self.compact_size()[1] + height

        def compact_size(self):
            return max(109, self.head.get_preferred_width()[1] + 2), 36

        def morph(self, target, duration, finished):
            initial = self.panel.get_size()
            started = GLib.get_monotonic_time()
            if not self.panel.get_settings().get_property("gtk-enable-animations"):
                self.frame.set_size_request(*target)
                finished()
                return

            def step(_widget, _clock):
                progress = min(1.0, (GLib.get_monotonic_time() - started) / (duration * 1000))
                eased = 1 - (1 - progress) ** 3
                self.frame.set_size_request(*(round(a + (b - a) * eased) for a, b in zip(initial, target)))
                if progress >= 1:
                    self.tick_id = None
                    finished()
                    return False
                return True

            if getattr(self, "tick_id", None):
                self.panel.remove_tick_callback(self.tick_id)
            self.tick_id = self.panel.add_tick_callback(step)

        def fade_content(self):
            self.content.set_opacity(0)
            self.content.show()
            started = GLib.get_monotonic_time()
            def step(_widget, _clock):
                if self.closing:
                    return False
                progress = min(1.0, (GLib.get_monotonic_time() - started) / 125000)
                self.content.set_opacity(1 - (1 - progress) ** 2)
                return progress < 1
            self.panel.add_tick_callback(step)

        def closed(self, _window):
            self.panel = None
            self.displayed = None
            self.closing = False
            if self.refresh_timer:
                GLib.source_remove(self.refresh_timer)
                self.refresh_timer = 0
            try:
                if marker().read_text() == str(os.getpid()):
                    marker().unlink()
            except OSError:
                pass
            if self.capture is not None or self.shelf_mode:
                self.do_activate()

        def reveal(self):
            if not self.closing:
                self.morph(self.expanded_size, 300, self.fade_content)
            return False

        def keys(self, _widget, event):
            if event.keyval == Gdk.KEY_Escape:
                self.close()
                return True
            return False

        def close(self):
            if self.closing:
                return
            self.closing = True
            self.shelf_mode = False
            if self.shelf_timer:
                GLib.source_remove(self.shelf_timer)
                self.shelf_timer = 0
            self.capture = None
            if self.capture_timer:
                GLib.source_remove(self.capture_timer)
                self.capture_timer = 0
            self.content.hide()
            self.morph(self.compact_size(), 245, self.panel.destroy)

        def print_line(self, line, style, parent=None):
            widget = Gtk.Label(label=line, xalign=0)
            widget.get_style_context().add_class(style)
            (parent or self.content).pack_start(widget, False, False, 0)
            return widget

        def metric(self, name, value, description):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.content.pack_start(box, False, False, 0)
            self.print_line(f"{name}  {value}%   {description}", "detail", box)
            bar = Gtk.ProgressBar(fraction=value / 100)
            box.pack_start(bar, False, False, 0)

        def weather_view(self):
            from weather_view import WeatherView

            self.content.set_size_request(704, 150)
            saved = cached_weather()
            city = saved_city()
            tools = Gtk.Box(spacing=12)
            self.print_line(MODE_NAMES["weather"], "heading", tools)
            entry = Gtk.Entry(text=city, placeholder_text="搜索城市", hexpand=True)
            query = Gtk.Button(label="查询")
            search = Gtk.ToggleButton(label="⌕")
            search.set_tooltip_text("搜索城市")
            search.get_style_context().add_class("weather-search-toggle")
            controls = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT)
            fields = Gtk.Box(spacing=8)
            fields.pack_start(entry, True, True, 0)
            fields.pack_start(query, False, False, 0)
            controls.add(fields)
            tools.pack_start(controls, True, True, 0)
            tools.pack_end(search, False, False, 0)
            search.connect("toggled", lambda button: controls.set_reveal_child(button.get_active()))
            result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            result.connect("destroy", lambda *_: setattr(result, "discarded", True))
            self.content.pack_start(tools, False, False, 0)
            self.content.pack_start(result, False, False, 0)
            result.get_style_context().add_class("island-weather")
            message_label = Gtk.Label(xalign=0, no_show_all=True)
            message_label.get_style_context().add_class("footnote")
            self.content.pack_start(message_label, False, False, 0)
            renderer = WeatherView(result)
            displayed_data = None

            def render(data, message=""):
                nonlocal displayed_data
                if data and data != displayed_data:
                    renderer.render(*data)
                    displayed_data = data
                message_label.set_text(message)
                message_label.set_visible(bool(message))

            def finish(name, data, error):
                if getattr(result, "discarded", False):
                    return False
                query.set_sensitive(True)
                if data:
                    search.set_active(False)
                render(data or cached_weather().get("data"), error)
                return False

            def load(*_):
                name = entry.get_text().strip()
                if not name or not query.get_sensitive():
                    return
                query.set_sensitive(False)
                render(cached_weather().get("data"), "正在更新…")

                def fetch():
                    try:
                        data = update_weather(name)
                    except (OSError, ValueError, KeyError):
                        GLib.idle_add(finish, name, None, "天气查询失败，请检查城市名或稍后重试。")
                    else:
                        GLib.idle_add(finish, name, data, "")
                Thread(target=fetch, daemon=True).start()

            entry.connect("activate", load)
            query.connect("clicked", load)
            render(saved.get("data"), "" if city else "点击搜索按钮，添加城市。")
            def sync():
                data = cached_weather().get("data")
                if query.get_sensitive() and data and data != displayed_data:
                    render(data)

            self.sync_weather_view = sync

        def calendar_view(self, today):
            year, month = today.year, today.month
            selected = today
            dates = []
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            card.get_style_context().add_class("month-calendar")
            header = Gtk.Box(spacing=8)
            title = Gtk.Label(hexpand=True)
            title.get_style_context().add_class("month-title")
            grid = Gtk.Grid(column_homogeneous=True, row_spacing=3)
            week = "一二三四五六日"
            for column, weekday in enumerate(week):
                label = Gtk.Label(label=weekday)
                label.get_style_context().add_class("weekday")
                grid.attach(label, column, 0, 1, 1)
            days = []

            def draw():
                nonlocal dates
                title.set_text(f"{year} 年 {month} 月")
                dates = list(calendar.Calendar().itermonthdates(year, month))
                for index, button in enumerate(days):
                    button.set_visible(index < len(dates))
                    if index >= len(dates):
                        continue
                    day = dates[index]
                    button.set_label(str(day.day))
                    button.set_tooltip_text(day.isoformat())
                    style = button.get_style_context()
                    for name, active in (("outside-month", day.month != month),
                                         ("today", day == today), ("selected", day == selected)):
                        if active:
                            style.add_class(name)
                        else:
                            style.remove_class(name)

            def move(offset):
                nonlocal year, month
                year, index = divmod(year * 12 + month - 1 + offset, 12)
                month = index + 1
                draw()

            def pick(_button, index):
                nonlocal selected
                selected = dates[index]
                draw()

            for offset, glyph, tooltip in ((-1, "‹", "上个月"), (1, "›", "下个月")):
                button = Gtk.Button(label=glyph)
                button.set_tooltip_text(tooltip)
                button.get_style_context().add_class("month-navigation")
                button.connect("clicked", lambda _button, step=offset: move(step))
                header.pack_start(button, False, False, 0)
                if offset == -1:
                    header.pack_start(title, True, True, 0)
            for index in range(42):
                button = Gtk.Button(halign=Gtk.Align.CENTER, no_show_all=True)
                button.get_style_context().add_class("calendar-day")
                button.connect("clicked", pick, index)
                grid.attach(button, index % 7, index // 7 + 1, 1, 1)
                days.append(button)
            card.pack_start(header, False, False, 0)
            card.pack_start(grid, False, False, 0)
            draw()
            return card

        def refresh(self):
            if self.closing:
                return True
            usage = available_usage()
            available = pages(usage)
            casts = active_casts() if self.show_sharing else []
            page = "sharing" if casts else current_page(available)
            now = datetime.now()
            mode = appearance.effective()
            revision = Path(__file__).with_name("island-wallpaper.css").stat().st_mtime_ns
            if revision != self.css_revision:
                self.css.load_from_path(str(Path(__file__).with_name("island.css")))
                self.css_revision = revision
            if self.shelf_mode:
                paths = file_shelf.items()
                self.head.set_label(
                    f"\u6587\u4ef6\u6682\u5b58  {len(paths)}" if paths else "\u6587\u4ef6\u6682\u5b58")
                view = "shelf", paths, mode
                if self.displayed != view:
                    self.displayed = view
                    self.palette(mode)
                    for child in self.content.get_children():
                        child.destroy()
                    self.content.set_size_request(348, -1)
                    widget = file_shelf.build(
                        Gtk, Gdk, paths, lambda: GLib.idle_add(self.resize_shelf))
                    self.content.pack_start(widget, False, False, 0)
                    widget.show_all()
                return True
            if self.capture is not None:
                headline = current_page(available)
                self.head.set_label(waybar_text(headline, usage))
                self.head.get_child().set_use_markup(headline in ("time", "weather"))
                key = "capture", self.capture, mode
                if self.displayed != key:
                    self.displayed = key
                    self.palette(mode)
                    for child in self.content.get_children():
                        child.destroy()
                    self.content.set_size_request(360, -1)
                    self.capture_view(self.capture)
                    for child in self.content.get_children():
                        child.show_all()
                return True
            if page == "sharing":
                payload = cast_details(casts)
            elif page == "power":
                payload = power_devices()
            elif page == "system":
                payload = metrics()
            elif page == "tokens":
                payload = usage
            elif page == "time":
                payload = now.strftime("%H:%M:%S")
            else:
                payload = now.date() if page == "date" else None
            caption = f" {payload[0]}%   󰍛 {payload[1]}%" if page == "system" else waybar_text(page, usage)
            self.head.set_label(caption)
            self.head.get_child().set_use_markup(page in ("time", "weather", "sharing"))
            if page == "weather" and self.displayed and self.displayed[0] == "weather":
                self.sync_weather_view()
            if (page, payload, mode) == self.displayed:
                return True
            if page in ("date", "weather") and self.displayed is not None and self.displayed[0] == page:
                if self.displayed[1] == payload:
                    self.palette(mode)
                    self.displayed = (page, payload, mode)
                    return True
            self.displayed = page, payload, mode
            self.palette(mode)
            for child in self.content.get_children():
                child.destroy()
            self.content.set_size_request(476, 150)
            if page != "weather":
                self.print_line(MODE_NAMES[page], "heading")
            weekdays = "一二三四五六日"
            if page in ("time", "date"):
                long_date = f"{now.year} 年 {now.month} 月 {now.day} 日  周{weekdays[now.weekday()]}"
                if page == "time":
                    self.print_line("", "hero").set_markup(clock_markup(payload, mode))
                    self.print_line(f"{long_date}  ·  {now.astimezone().tzname() or '本机时间'}", "detail")
                else:
                    self.print_line(long_date, "hero date")
                    self.content.pack_start(self.calendar_view(now.date()), False, False, 0)
            elif page == "weather":
                self.weather_view()
            elif page == "power":
                for name, percent, state, estimate, profile in payload:
                    self.metric(name, percent, " · ".join(filter(None, (state, estimate))))
                if payload and payload[0][-1]:
                    self.print_line("电源模式 · " + payload[0][-1], "footnote")
            elif page == "sharing":
                for label, kind in payload:
                    target = self.print_line(label, "source")
                    target.set_line_wrap(True)
                    self.print_line("PipeWire" if kind == "PipeWire" else "Wayland 捕获", "footnote")
            elif page == "tokens":
                self.print_line("各工具最新本机会话累计", "footnote")
                for name, _, counts, timestamp in payload:
                    self.print_line(f"{name}   {counts['total_tokens']:,}", "source")
                    fields = (("输入", "input_tokens"), ("缓存读取", "cached_input_tokens"),
                              ("缓存写入", "cache_write_input_tokens"), ("输出", "output_tokens"),
                              ("推理输出", "reasoning_output_tokens"))
                    for label, key in fields:
                        value = counts.get(key)
                        if isinstance(value, int):
                            self.print_line(f"{label}   {value:,}", "detail")
                    if timestamp:
                        try:
                            stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone()
                            self.print_line(stamp.strftime("更新 %m/%d %H:%M"), "footnote")
                        except ValueError:
                            pass
            else:
                cpu, ram, used, total, disk = payload
                gib = 1024 ** 3
                self.metric("CPU", cpu, f"{os.cpu_count()} 线程")
                self.metric("内存", ram, f"{used / gib:.1f} / {total / gib:.1f} GiB")
                self.metric("磁盘", round(disk.used / disk.total * 100),
                            f"{disk.used / gib:.0f} / {disk.total / gib:.0f} GiB")
                uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
                self.print_line(f"{socket.gethostname()}  ·  已运行 {uptime // 3600} 小时 {(uptime // 60) % 60} 分钟", "footnote")
            for child in self.content.get_children():
                child.show_all()
            if not self.panel.get_mapped() or self.content.get_visible():
                self.content.show()
            return True

        def palette(self, mode):
            style = self.panel.get_style_context()
            style.remove_class("light" if mode == "dark" else "dark")
            style.add_class(mode)

    return Island().run([sys.argv[0], *arguments])


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("action", choices=("status", "next", "previous", "panel", "sharing", "sharing-panel", "status-stream", "sharing-stream", "capture", "shelf", "shelf-drop"))
    parser.add_argument("capture_args", nargs="*")
    args = parser.parse_args()
    if args.action == "status-stream":
        status_stream()
    if args.action == "sharing-stream":
        sharing_stream()
    if args.action in ("panel", "sharing-panel", "capture", "shelf", "shelf-drop"):
        raise SystemExit(show_panel([args.action, *args.capture_args]))
    if args.action == "sharing":
        active = active_casts()
        print(json.dumps({
            "text": "●" if active else "",
            "tooltip": "屏幕共享与录制" if active else "",
        }, ensure_ascii=False))
        raise SystemExit
    usage = available_usage()
    available = pages(usage)
    if args.action == "status":
        print(json.dumps({"text": waybar_text(current_page(available), usage),
                          "class": "expanded" if expanded() else "compact"}, ensure_ascii=False))
    else:
        cycle(1 if args.action == "next" else -1, available)
