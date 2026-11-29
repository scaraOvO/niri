import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell


class AnimatedSurface(Gtk.Bin):
    def __init__(self, content):
        super().__init__()
        self.set_has_window(False)
        self.add(content)
        self.width = self.height = 1
        self.target_width = self.target_height = 1
        self.animating = True

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_get_preferred_width(self):
        return self.width, self.width

    def do_get_preferred_height(self):
        if not self.animating:
            return self.get_child().get_preferred_height_for_width(self.target_width)
        return self.height, self.height

    def do_size_allocate(self, allocation):
        self.set_allocation(allocation)
        child_allocation = Gdk.Rectangle()
        child_allocation.x = allocation.x
        child_allocation.y = allocation.y
        child_allocation.width = self.target_width
        child_allocation.height = self.target_height if self.animating else allocation.height
        self.get_child().size_allocate(child_allocation)
        self.set_clip(allocation)

    def do_draw(self, cr):
        cr.save()
        if self.animating:
            cr.translate(max(0, self.get_allocated_width() - self.width), 0)
            cr.scale(self.width / self.target_width, self.height / self.target_height)
        self.propagate_draw(self.get_child(), cr)
        cr.restore()
        return False

    def update_size(self, width, height):
        self.width = width
        self.height = height
        self.queue_resize()
        self.queue_draw()


class PopupMotion:
    def __init__(self, window, content, duration, *, grow_width):
        self.window = window
        self.content = content
        self.duration = duration
        self.closing = False
        self.grow_width = grow_width
        self.resize_tick = None
        self.surfaces = []
        self.root = AnimatedSurface(content)
        window.add(self.root)
        window.connect("destroy", self.destroyed)

    def show(self):
        self.content.show_all()
        width = max(1, self.content.get_preferred_width()[1])
        height = max(1, self.content.get_preferred_height_for_width(width)[1])
        self.root.target_width, self.root.target_height = width, height
        self.root.update_size(max(1, width // 3) if self.grow_width else width, max(1, height // 4))
        self.window.show_all()
        GLib.idle_add(self.open)

    def open(self):
        if not self.closing and self.window.get_mapped():
            self.watch_desktop()
            self.animate(True)
        return False

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.destroy_surfaces()
        self.animate(False)

    def destroyed(self, *_):
        if self.resize_tick is not None:
            GLib.source_remove(self.resize_tick)
            self.resize_tick = None
        self.destroy_surfaces()

    def animate(self, opening):
        if self.resize_tick is not None:
            GLib.source_remove(self.resize_tick)
            self.resize_tick = None
        root = self.root
        start_width = root.width
        start_height = root.height if root.animating else self.window.get_allocated_height()
        root.target_height = start_height if not opening else root.target_height
        root.animating = True
        if opening:
            end_width, end_height = root.target_width, root.target_height
        else:
            end_width = max(1, start_width // 3) if self.grow_width else start_width
            end_height = max(1, start_height // 4)
        if not self.window.get_settings().get_property("gtk-enable-animations"):
            if opening:
                root.animating = False
                root.update_size(end_width, end_height)
                self.window.resize(end_width, end_height)
            else:
                self.window.destroy()
            return
        start = GLib.get_monotonic_time()
        initial_opacity = .65 if opening else self.content.get_opacity()
        target_opacity = 1 if opening else .25

        def frame():
            progress = min(1, (GLib.get_monotonic_time() - start) / (self.duration * 1000))
            eased = 1 - (1 - progress) ** 3 if opening else progress ** 2
            width = round(start_width + (end_width - start_width) * eased)
            height = round(start_height + (end_height - start_height) * eased)
            self.content.set_opacity(initial_opacity + (target_opacity - initial_opacity) * eased)
            root.update_size(width, height)
            self.window.resize(width, height)
            if progress < 1:
                return True
            self.resize_tick = None
            root.animating = False
            root.queue_resize()
            if not opening:
                self.window.destroy()
            return False

        self.resize_tick = GLib.timeout_add(16, frame)

    def watch_desktop(self):
        display = self.window.get_display()
        provider = Gtk.CssProvider()
        provider.load_from_data(b"#dusk-popup-dismiss { background-color: transparent; }")
        for index in range(display.get_n_monitors()):
            surface = Gtk.Window(name="dusk-popup-dismiss")
            surface.set_decorated(False)
            surface.set_accept_focus(False)
            surface.set_app_paintable(True)
            surface.set_visual(surface.get_screen().get_rgba_visual())
            surface.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            GtkLayerShell.init_for_window(surface)
            GtkLayerShell.set_namespace(surface, "dusk-popup-dismiss")
            GtkLayerShell.set_layer(surface, GtkLayerShell.Layer.BOTTOM)
            GtkLayerShell.set_monitor(surface, display.get_monitor(index))
            GtkLayerShell.set_exclusive_zone(surface, -1)
            GtkLayerShell.set_keyboard_mode(surface, GtkLayerShell.KeyboardMode.NONE)
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                         GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(surface, edge, True)
            surface.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            surface.connect("button-press-event", self.blank_click)
            self.surfaces.append(surface)
            surface.show()

    def blank_click(self, *_):
        if Gtk.grab_get_current() is None:
            self.close()
        return True

    def destroy_surfaces(self, *_):
        for surface in self.surfaces:
            surface.destroy()
        self.surfaces.clear()
