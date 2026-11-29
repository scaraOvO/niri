import subprocess
from threading import Thread

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell

import appearance
from desktop_tools import query
from shortcut_audit import audit, binding_key

GROUPS = (
    ("应用与终端", (
        ("Super + D", "搜索并启动应用"),
        ("Super + T", "打开 Kitty"),
        ("Super + Z", "展开或收起下拉终端"),
        ("Super + Shift + Z", "左侧停靠或恢复 Kitty"),
        ("Super + Ctrl + Space", "搜索所有工作区的窗口"),
        ("Super + Shift + D", "打开桌面快捷操作"),
    )),
    ("窗口布局", (
        ("Super + Q", "关闭当前窗口"),
        ("Super + ← / →", "聚焦左侧或右侧窗口列"),
        ("Super + Ctrl + ← / →", "向左或向右移动窗口列"),
        ("Super + R", "切换预设列宽"),
        ("Super + F", "最大化当前窗口列"),
        ("Super + [ / ]", "向左或向右并入／移出窗口"),
        ("Super + V", "在浮动和平铺间切换窗口"),
        ("Super + Shift + V", "在浮动和平铺间切换焦点"),
    )),
    ("工作区与显示器", (
        ("Super + O", "打开工作区总览"),
        ("Super + PgUp / PgDn", "切换上一个或下一个工作区"),
        ("Super + Ctrl + PgUp / PgDn", "把窗口列移到相邻工作区"),
        ("Super + Shift + 方向键", "聚焦相邻显示器"),
        ("Super + Ctrl + F8", "打开显示器预设"),
    )),
    ("桌面与系统", (
        ("PrtSc", "打开截图工具"),
        ("Super + N", "打开或关闭通知中心"),
        ("Super + Shift + N", "切换勿扰模式"),
        ("Super + Ctrl + N", "清除所有通知"),
        ("Super + Ctrl + V", "搜索剪贴板历史"),
        ("Super + Ctrl + Shift + V", "管理剪贴板历史"),
        ("Super + Shift + O", "显示或隐藏桌面小组件"),
        ("Super + Ctrl + O", "编辑桌面小组件"),
        ("Super + Alt + L", "锁屏"),
        ("Super + Shift + E", "退出 Niri"),
    )),
)

CSS = """
window { background: transparent; }
#hotkeys {
  background: SURFACE;
  color: INK;
  border: 1px solid EDGE;
  border-radius: 25px;
  padding: 23px;
  font-family: "Adwaita Sans", "Noto Sans CJK SC", sans-serif;
  font-size: 14px;
}
#hotkeys .title { font-size: 27px; font-weight: 700; }
#hotkeys .group {
  background: PANEL;
  border-radius: 16px;
  padding: 13px 15px;
}
#hotkeys .group-title { color: ACCENT; font-size: 15px; font-weight: 700; }
#hotkeys .key {
  color: INK;
  background: KEY;
  border-radius: 6px;
  padding: 3px 7px;
  font-family: "monospace", "Noto Sans CJK SC", sans-serif;
  font-size: 12px;
}
#hotkeys entry { background: PANEL; color: INK; border-color: EDGE; border-radius: 12px; padding: 6px; }
#hotkeys button { background: PANEL; color: INK; border: 0; border-radius: 15px; box-shadow: none; }
#hotkeys button:hover { background: KEY; }
#hotkeys .muted { color: MUTED; }
#hotkeys viewport { background: transparent; }
#hotkeys .audit-warning { color: WARNING; font-weight: 700; }
#hotkeys .audit-warning.key { border: 1px solid alpha(WARNING, .55); }
#hotkeys textview.audit-report, #hotkeys textview.audit-report text {
  background: transparent;
  color: INK;
}
"""


def style():
    light = appearance.effective() == "light"
    palette = appearance.current_palette() if appearance.palette_options()[0] == "wallpaper" else {}
    colors = {
        "SURFACE": f"alpha({palette.get('surface', '#f6eff8' if light else '#211d30')}, .94)",
        "PANEL": f"alpha({palette.get('panel', '#e4d6ea' if light else '#4d405c')}, .54)",
        "KEY": f"alpha({palette.get('edge', '#ac84a6' if light else '#b099cc')}, .22)",
        "INK": palette.get("ink", "#2a2036" if light else "#faf1ff"),
        "MUTED": palette.get("muted", "#695974" if light else "#cabdd6"),
        "EDGE": f"alpha({palette.get('edge', '#a78aab' if light else '#c3adda')}, .53)",
        "WARNING": "#a33242" if light else "#ff9eab",
        "ACCENT": palette.get("secondary", "#6d3d68" if light else "#e7c1f2"),
    }
    css = CSS
    for name, value in colors.items():
        css = css.replace(name, value)
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode())
    return provider


def label(text, klass=None):
    widget = Gtk.Label(label=text, xalign=0)
    if klass:
        widget.get_style_context().add_class(klass)
    return widget


class Hotkeys(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.scaraovo.DuskHotkeys",
                         flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        if self.get_active_window():
            self.get_active_window().destroy()
            return
        window = Gtk.ApplicationWindow(application=self, title="快捷键")
        window.set_decorated(False)
        window.set_resizable(False)
        window.set_visual(window.get_screen().get_rgba_visual())
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, "dusk-hotkeys")
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.EXCLUSIVE)
        GtkLayerShell.set_exclusive_zone(window, -1)

        display = window.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        try:
            output = query("focused-output")
            geometry = output["logical"] if output else None
            if geometry:
                monitor = display.get_monitor_at_point(geometry["x"] + 1, geometry["y"] + 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        if monitor:
            GtkLayerShell.set_monitor(window, monitor)
        bounds = monitor.get_geometry() if monitor else None
        width = min(925, bounds.width - 30) if bounds else 925
        height = min(660, bounds.height - 32) if bounds else 660

        provider = style()
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window.connect("destroy", lambda *_: Gtk.StyleContext.remove_provider_for_screen(
            window.get_screen(), provider))
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, name="hotkeys")
        frame.set_size_request(width, height)
        window.add(frame)

        header = Gtk.Box(spacing=12)
        header.pack_start(label("快捷键", "title"), True, True, 0)
        close = Gtk.Button(label="关闭 · Esc")
        close.connect("clicked", lambda *_: window.destroy())
        header.pack_end(close, False, False, 0)
        frame.pack_start(header, False, False, 0)
        search = Gtk.SearchEntry(placeholder_text="搜索快捷键或功能")
        frame.pack_start(search, False, False, 0)
        status = label("正在检查快捷键…", "muted")
        frame.pack_start(status, False, False, 0)
        diagnostics = Gtk.Expander(label="查看检查详情")
        diagnostics.set_no_show_all(True)
        report = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        report.get_style_context().add_class("audit-report")
        details = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        details.set_size_request(-1, 125)
        details.add(report)
        diagnostics.add(details)
        frame.pack_start(diagnostics, False, False, 0)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        results = Gtk.Box(spacing=12)
        scroll.add(results)
        frame.pack_start(scroll, True, True, 0)
        columns = [Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
                   for _ in range(2 if width >= 790 else 1)]
        for column in columns:
            results.pack_start(column, True, True, 0)
        empty = label("没有匹配的快捷键", "muted")
        frame.pack_start(empty, False, False, 0)
        groups = []
        markers = []
        for index, (title, entries) in enumerate(GROUPS):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("group")
            card.pack_start(label(title, "group-title"), False, False, 0)
            columns[index % len(columns)].pack_start(card, False, False, 0)
            rows = []
            for keys, action in entries:
                row = Gtk.Box(spacing=8)
                row.pack_start(label(action), True, True, 0)
                badge = label(keys, "key")
                row.pack_end(badge, False, False, 0)
                markers.append((keys, badge))
                card.pack_start(row, False, False, 0)
                rows.append((row, f"{title} {keys} {action}".casefold()))
            groups.append((card, rows))

        def filter_rows(*_):
            terms = search.get_text().casefold().split()
            matches = 0
            for card, rows in groups:
                count = 0
                for row, text in rows:
                    visible = all(term in text for term in terms)
                    row.set_visible(visible)
                    count += visible
                card.set_visible(count > 0)
                matches += count
            empty.set_visible(matches == 0)

        search.connect("changed", filter_rows)

        def key_pressed(_window, event):
            if event.keyval == Gdk.KEY_Escape:
                window.destroy()
                return True
            return False

        window.connect("key-press-event", key_pressed)
        window.show_all()
        filter_rows()
        search.grab_focus()

        def show_results(summary, problems):
            if not window.get_mapped():
                return False
            by_key = {}
            for key, message in problems:
                by_key.setdefault(key, []).append(message)
            for keys, badge in markers:
                modifiers, _, suffix = keys.rpartition(" + ")
                alternatives = suffix.split(" / ") if suffix != "/" else [suffix]
                candidates = [f"{modifiers} + {alternative}" if modifiers else alternative
                              for alternative in alternatives]
                messages = [message for candidate in candidates
                            for message in by_key.get(binding_key(candidate), ())]
                if messages:
                    badge.set_text(f"⚠  {keys}")
                    badge.get_style_context().add_class("audit-warning")
                    badge.set_tooltip_text("\n".join(messages))
            if problems:
                status.set_text(f"{summary} · {len(problems)} 条发现")
                status.get_style_context().add_class("audit-warning")
                report.get_buffer().set_text("\n\n".join(message for _, message in problems))
                details.show_all()
                diagnostics.show()
            else:
                status.set_text("配置有效 · 快捷键检查通过")
            return False

        def check():
            try:
                summary, problems = audit()
            except (OSError, subprocess.SubprocessError) as error:
                summary, problems = "无法完成检查", [(None, str(error))]
            GLib.idle_add(show_results, summary, problems)

        Thread(target=check, daemon=True).start()


if __name__ == "__main__":
    raise SystemExit(Hotkeys().run())
