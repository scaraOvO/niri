import json
from pathlib import Path
from urllib.parse import urlsplit

import appearance

SHELF = appearance.STATE / "file-shelf.json"


def items():
    result = appearance.wallpaper_colors.read_json(SHELF, {}).get("paths", [])
    if not isinstance(result, list):
        return ()
    return tuple(path for path in result if isinstance(path, str) and Path(path).is_absolute())


def update(paths):
    SHELF.parent.mkdir(parents=True, exist_ok=True)
    appearance.wallpaper_colors.save(SHELF, json.dumps({"paths": list(dict.fromkeys(paths))}))


def local_paths(uris):
    from gi.repository import Gio

    for uri in uris:
        try:
            parts = urlsplit(uri)
        except ValueError:
            continue
        if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
            continue
        path = Gio.File.new_for_uri(uri).get_path()
        if path and Path(path).is_absolute() and Path(path).exists():
            yield path


def build(Gtk, Gdk, paths, changed):
    from gi.repository import Gio, GLib, Pango

    targets = [Gtk.TargetEntry.new("text/uri-list", 0, 0)]
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    area = Gtk.EventBox()
    area.set_size_request(-1, 58)
    area.get_style_context().add_class("island-shelf-target")
    target_label = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    target_label.add(Gtk.Image.new_from_icon_name("folder-download-symbolic", Gtk.IconSize.MENU))
    target_label.add(Gtk.Label(label="\u62d6\u5165\u6587\u4ef6\u6216\u6587\u4ef6\u5939"))
    area.add(target_label)
    content.pack_start(area, False, False, 0)

    def receive(_widget, context, _x, _y, selection, _info, timestamp):
        accepted = tuple(local_paths(selection.get_uris() or ()))
        if accepted:
            update((*items(), *accepted))
        Gtk.drag_finish(context, bool(accepted), False, timestamp)
        if accepted:
            changed()

    def drop(widget, context, _x, _y, timestamp):
        target = widget.drag_dest_find_target(context, None)
        if target is None:
            return False
        widget.drag_get_data(context, target, timestamp)
        return True

    area.drag_dest_set(Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT,
                       targets, Gdk.DragAction.COPY)
    area.connect("drag-drop", drop)
    area.connect("drag-data-received", receive)

    if not paths:
        return content

    columns = 3
    tile_height = 104
    row_gap = 8
    visible_rows = min(2, (len(paths) + columns - 1) // columns)
    viewport_height = visible_rows * tile_height + (visible_rows - 1) * row_gap + 4

    grid = Gtk.FlowBox()
    grid.set_selection_mode(Gtk.SelectionMode.NONE)
    grid.set_homogeneous(True)
    grid.set_min_children_per_line(columns)
    grid.set_max_children_per_line(columns)
    grid.set_row_spacing(row_gap)
    grid.set_column_spacing(8)
    grid.set_valign(Gtk.Align.START)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(viewport_height)
    scroll.set_size_request(-1, viewport_height)
    scroll.add(grid)
    content.pack_start(scroll, False, False, 0)

    def remove(path):
        update(item for item in items() if item != path)
        changed()

    def append(path):
        name = Path(path).name or path
        try:
            icon = Gio.File.new_for_path(path).query_info(
                "standard::icon", Gio.FileQueryInfoFlags.NONE, None
            ).get_icon()
        except GLib.Error:
            icon = None
        if icon is None:
            icon = Gio.ThemedIcon.new("text-x-generic")

        def image(size):
            graphic = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG)
            graphic.set_pixel_size(size)
            return graphic

        def name_label(width):
            caption = Gtk.Label(label=name)
            caption.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            caption.set_max_width_chars(width)
            return caption

        overlay = Gtk.Overlay()
        tile = Gtk.EventBox()
        tile.get_style_context().add_class("island-shelf-item")
        tile.set_size_request(84, tile_height)
        tile.set_tooltip_text(path)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        inner.add(image(40))
        caption = name_label(12)
        caption.set_line_wrap(True)
        caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        caption.set_lines(2)
        caption.set_justify(Gtk.Justification.CENTER)
        inner.add(caption)
        tile.add(inner)
        overlay.add(tile)

        release = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
        release.get_style_context().add_class("island-shelf-release")
        release.set_halign(Gtk.Align.END)
        release.set_valign(Gtk.Align.START)
        release.set_margin_top(3)
        release.set_margin_end(3)
        release.set_tooltip_text("\u91ca\u653e\u8fd9\u4e00\u9879")
        release.connect("clicked", lambda _button: remove(path))
        overlay.add_overlay(release)
        grid.add(overlay)

        tile.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, targets, Gdk.DragAction.MOVE)
        outcome = {"failed": False, "moved": False, "preview": None}

        def began(_widget, context):
            preview = Gtk.Box(spacing=7)
            preview.get_style_context().add_class("dusk-shelf-drag")
            preview.add(image(34))
            preview.add(name_label(22))
            preview.show_all()
            Gtk.drag_set_icon_widget(context, preview, 17, 17)
            outcome.update(failed=False, moved=False, preview=preview)

        tile.connect("drag-begin", began)
        tile.connect("drag-data-get", lambda _widget, _context, data, _info, _time:
                     data.set_uris([Path(path).as_uri()]))
        tile.connect("drag-data-delete", lambda _widget, _context: outcome.update(moved=True))
        tile.connect("drag-failed", lambda _widget, _context, _result:
                     outcome.update(failed=True) or False)

        def finished(_widget, context):
            preview = outcome.pop("preview", None)
            if preview is not None:
                preview.destroy()
            if not outcome["failed"] and (outcome["moved"] or
                    context.get_selected_action() == Gdk.DragAction.MOVE):
                remove(path)

        tile.connect("drag-end", finished)

    for path in paths:
        append(path)
    release_all = Gtk.Button(label="\u5168\u90e8\u91ca\u653e")
    release_all.get_style_context().add_class("island-shelf-release-all")
    release_all.set_halign(Gtk.Align.END)
    release_all.connect("clicked", lambda _button: (update(()), changed()))
    content.pack_start(release_all, False, False, 0)
    return content
