"""Razer Control — a GTK4 / libadwaita app for Razer devices."""

from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .buttons_ui import ButtonsPage  # noqa: E402
from .protocol import (  # noqa: E402
    EFFECT_LABELS,
    EFFECTS_NEED,
    DeviceAsleep,
    RazerDevice,
    RazerError,
    Zone,
    device_db,
    open_devices,
)
from .ui import (  # noqa: E402
    COLUMN,
    CSS,
    HOUSE,
    SWATCHES,
    Details,
    Stats,
    chip,
    clear,
    column_box,
    hero,
    note_label,
    palette_css,
    scrolled,
    section,
    setting,
    stage_section,
    status,
)

APP_ID = "io.github.voidrlm.RazerControl"
CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "razer-control")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")
UDEV_RULE_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "70-razer-control.rules")
BATTERY_REFRESH_S = 60
# Below this the column on the right gives way to a line at the bottom. The pages must fit beside the
# column right down to it, or the column and the window's buttons on it are pushed out of the window.
NARROW = "max-width: 860sp"

KIND_ICONS = {
    "mouse": "input-mouse-symbolic",
    "keyboard": "input-keyboard-symbolic",
    "keypad": "input-gaming-symbolic",
    "mousemat": "input-touchpad-symbolic",
    "accessory": "applications-system-symbolic",
    "headset": "audio-headset-symbolic",
}
KIND_LABELS = {
    "mouse": "Mouse", "keyboard": "Keyboard", "keypad": "Keypad", "mousemat": "Mouse mat",
    "accessory": "Accessory", "headset": "Headset",
}


# ---------------------------------------------------------------------------
# helpers


def load_settings() -> dict:
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(data: dict):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, CONFIG_FILE)


def hex_to_rgb(s: str) -> tuple[int, int, int]:
    s = s.lstrip("#")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def rgba_from_hex(s: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(s)
    return c


def rgba_to_rgb(c: Gdk.RGBA) -> tuple[int, int, int]:
    return tuple(max(0, min(255, round(v * 255))) for v in (c.red, c.green, c.blue))


def idle_call(fn, *args):
    def _run():
        fn(*args)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(_run)


def icon_or(name: str, fallback: str) -> str:
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    return name if name and theme.has_icon(name) else fallback


class Worker:
    """Single background thread so device I/O never blocks the UI and stays in order."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, fn, done=None, error=None):
        self.q.put((fn, done, error))

    def _loop(self):
        while True:
            fn, done, error = self.q.get()
            try:
                res = fn()
            except Exception as e:  # noqa: BLE001
                if error:
                    idle_call(error, e)
                continue
            if done:
                idle_call(done, res)


class Debounce:
    def __init__(self, ms: int, fn):
        self.ms, self.fn, self.src = ms, fn, 0

    def __call__(self, *_):
        if self.src:
            GLib.source_remove(self.src)
        self.src = GLib.timeout_add(self.ms, self._fire)

    @property
    def pending(self) -> bool:
        return bool(self.src)

    def _fire(self):
        self.src = 0
        self.fn()
        return GLib.SOURCE_REMOVE


def battery_icon(level: int, charging: bool) -> str:
    step = max(0, min(100, int(round(level / 10.0)) * 10))
    return f"battery-level-{step}{'-charging' if charging else ''}-symbolic"


# ---------------------------------------------------------------------------
# small controls


class ColourPick(Gtk.Box):
    """A colour: a few ready ones to click, and a button that opens the full chooser."""

    def __init__(self, hex_color: str, changed, narrow: bool):
        super().__init__(spacing=12, valign=Gtk.Align.CENTER)
        self.changed = changed
        self.swatches = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER, visible=not narrow)
        self.dots = {}
        for i, (name, colour) in enumerate(SWATCHES):
            dot = Gtk.Button(css_classes=["rz-swatch", f"rz-sw-{i}"], valign=Gtk.Align.CENTER, tooltip_text=name)
            dot.connect("clicked", lambda _b, c=colour: self.button.set_rgba(rgba_from_hex(c)))
            self.swatches.append(dot)
            self.dots[colour] = dot
        self.append(self.swatches)
        self.button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False, title="Choose color"),
                                            valign=Gtk.Align.CENTER, tooltip_text="Any color")
        self.button.set_rgba(rgba_from_hex(hex_color))
        self.button.connect("notify::rgba", self._picked)
        self.append(self.button)
        self._mark()

    def hex(self) -> str:
        return rgb_to_hex(rgba_to_rgb(self.button.get_rgba()))

    def _mark(self):
        now = self.hex()
        for colour, dot in self.dots.items():
            (dot.add_css_class if colour == now else dot.remove_css_class)("on")

    def _picked(self, *_):
        self._mark()
        self.changed()

    def set_narrow(self, narrow: bool):
        self.swatches.set_visible(not narrow)


class DpiLine(Gtk.Box):
    """A DPI figure: a slider for the rough place and a box for the exact number.  The slider is
    logarithmic, so the low figures people use get as much room as the high ones."""

    def __init__(self, view: "DeviceView", title: str, value: int, changed):
        super().__init__(spacing=12, css_classes=["rz-row"], margin_start=22, margin_end=22)
        self.changed = changed
        low = view.model.min_dpi or 100
        self.lo = max(50, low)
        self.hi = max(self.lo * 2, view.model.max_dpi or 20000)
        self.name = Gtk.Label(label=title, xalign=0, css_classes=["rz-row-text"])
        self.append(self.name)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1000, 1)
        self.scale.set_draw_value(False)
        self.scale.set_hexpand(True)
        self.scale.set_valign(Gtk.Align.CENTER)
        self.scale.connect("change-value", self._dragged)
        self.append(self.scale)
        self.spin = Gtk.SpinButton.new_with_range(low, self.hi, 50)
        self.spin.set_numeric(True)
        self.spin.set_valign(Gtk.Align.CENTER)
        self.spin.set_width_chars(6)
        self.spin.set_value(value)
        self.spin.connect("value-changed", self._typed)
        self.append(self.spin)
        self._place()
        self.set_narrow(view.win.narrow)

    @property
    def value(self) -> int:
        return int(self.spin.get_value())

    def _place(self):
        dpi = min(self.hi, max(self.lo, self.spin.get_value()))
        self.scale.set_value(1000 * math.log(dpi / self.lo) / math.log(self.hi / self.lo))

    def _dragged(self, _scale, _scroll, value):
        at = min(1000.0, max(0.0, value))
        dpi = self.lo * (self.hi / self.lo) ** (at / 1000)
        self.spin.set_value(round(dpi / 50) * 50)  # the slider follows, to the rounded figure's place
        return True

    def _typed(self, *_):
        self._place()
        self.changed(self.value)

    def set_narrow(self, narrow: bool):
        self.scale.set_visible(not narrow)
        self.name.set_hexpand(narrow)


def dropdown(labels) -> Gtk.DropDown:
    return Gtk.DropDown.new_from_strings(list(labels))


def spin(low: int, high: int) -> Gtk.SpinButton:
    s = Gtk.SpinButton.new_with_range(low, high, 1)
    s.set_numeric(True)
    return s


# ---------------------------------------------------------------------------
# lighting section (one per zone)


class LightingSection:
    SPEEDS = ["Fast", "Medium", "Slow", "Slowest"]

    def __init__(self, view: "DeviceView", zone: Zone, first: bool = False):
        self.view, self.zone = view, zone
        self.key = f"{zone.dev.pid:04x}:{zone.key}"
        settings = view.win.settings.setdefault("lighting", {})
        saved = settings.get(self.key) or settings.get(f"{zone.dev.pid:04x}", {})
        self.effects = list(zone.effects)
        eff = saved.get("effect", "static")
        self.state = {
            "effect": eff if eff in self.effects else self.effects[0],
            "color1": saved.get("color1", "#00ff40"),
            "color2": saved.get("color2", "#0060ff"),
            "speed": saved.get("speed", 2),
            "direction": saved.get("direction", 0),
        }
        self.loading = True
        narrow = view.win.narrow

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.box.append(section(zone.label, first=first))

        self.effect_drop = dropdown(EFFECT_LABELS[e] for e in self.effects)
        self.effect_drop.set_selected(self.effects.index(self.state["effect"]))
        self.effect_drop.connect("notify::selected", self._changed)
        self.box.append(setting("Effect", control=self.effect_drop))

        self.color1 = ColourPick(self.state["color1"], self._changed, narrow)
        self.color1_row = setting("Color", control=self.color1)
        self.box.append(self.color1_row)

        self.color2 = ColourPick(self.state["color2"], self._changed, narrow)
        self.color2_row = setting("Second color", control=self.color2)
        self.box.append(self.color2_row)

        self.speed_drop = dropdown(self.SPEEDS)
        self.speed_drop.set_selected(max(0, min(3, int(self.state["speed"]) - 1)))
        self.speed_drop.connect("notify::selected", self._changed)
        self.speed_row = setting("Speed", control=self.speed_drop)
        self.box.append(self.speed_row)

        self.dir_drop = dropdown(["Left to right", "Right to left"])
        self.dir_drop.set_selected(max(0, min(1, int(self.state["direction"]))))
        self.dir_drop.connect("notify::selected", self._changed)
        self.dir_row = setting("Direction", control=self.dir_drop)
        self.box.append(self.dir_row)

        self.bright_row = None
        if zone.has_brightness:
            self.bright_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            self.bright_scale.set_size_request(200, -1)
            self.bright_scale.set_draw_value(True)
            self.bright_scale.set_value_pos(Gtk.PositionType.RIGHT)
            self.bright_scale.set_format_value_func(lambda _s, v: f"{int(v)}%")
            self.bright_row = setting("Brightness", control=self.bright_scale)
            self.box.append(self.bright_row)
            self.apply_brightness = Debounce(200, self._apply_brightness)
            self.bright_scale.connect("value-changed", lambda *_: None if self.loading else self.apply_brightness())

        self.apply_effect = Debounce(250, self._apply_effect)
        self._update_visibility()
        self.loading = False

    def _effect(self) -> str:
        return self.effects[self.effect_drop.get_selected()]

    def _update_visibility(self):
        eff = self._effect()
        self.color1_row.set_visible(eff in EFFECTS_NEED["color1"])
        self.color2_row.set_visible(eff in EFFECTS_NEED["color2"])
        self.speed_row.set_visible(eff in EFFECTS_NEED["speed"])
        self.dir_row.set_visible(eff in EFFECTS_NEED["direction"])
        if self.bright_row:
            self.bright_row.set_sensitive(eff != "off")

    def _changed(self, *_):
        if self.loading:
            return
        self._update_visibility()
        self.state.update(
            effect=self._effect(),
            color1=self.color1.hex(),
            color2=self.color2.hex(),
            speed=self.speed_drop.get_selected() + 1,
            direction=self.dir_drop.get_selected(),
        )
        self.view.win.settings["lighting"][self.key] = dict(self.state)
        self.view.win.persist()
        self.view.lighting_changed()
        self.apply_effect()

    def _apply_effect(self):
        s, zone = dict(self.state), self.zone
        dirs = zone.dev.model.wave_dirs
        direction = dirs[min(s["direction"], len(dirs) - 1)]
        self.view.run(lambda: zone.apply(s["effect"], hex_to_rgb(s["color1"]), hex_to_rgb(s["color2"]), s["speed"], direction))

    def _apply_brightness(self):
        v, zone = int(self.bright_scale.get_value()), self.zone
        self.view.run(lambda: zone.set_brightness(v))

    def set_brightness(self, v: int):
        if self.bright_row:
            self.loading = True
            self.bright_scale.set_value(v)
            self.loading = False

    def set_narrow(self, narrow: bool):
        self.color1.set_narrow(narrow)
        self.color2.set_narrow(narrow)


# ---------------------------------------------------------------------------
# one device: its pages on the left, and what the column on the right says about it


class DeviceView:
    def __init__(self, win: "MainWindow", dev: RazerDevice):
        self.win, self.dev, self.model = win, dev, dev.model
        self.stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=120)
        self.pages: list[tuple[str, str]] = []  # (name, title), in the order of the tabs
        self.tab = ""
        self.lighting: list[LightingSection] = []
        self.stages: list[int] = []
        self.stage_rows: list[DpiLine] = []
        self.dpi_line: DpiLine | None = None
        self.active_stage = 1
        self.loading = False
        self.asleep_retry = 0
        self.stage_apply = Debounce(500, self._apply_stages)
        self.power_apply = Debounce(600, self._apply_power)
        self.dpi_apply = Debounce(400, self._apply_single_dpi)
        f = self.model.features
        self.has_stages = bool(f.get("dpi_stages"))
        self.has_dpi = bool(f.get("dpi") or f.get("dpi_byte"))
        self.has_power = bool(f.get("idle") or f.get("low_battery"))
        self.buttons_page = None
        # what the column says
        self.firmware = self.serial = self.dpi_now = self.poll_now = self.idle_now = "—"
        self.battery_text = ""
        self.column = self._build_column()

        if self.has_dpi or self.model.polling_rates:
            self._add("performance", "Performance", self._build_performance_page())
        if self.model.kind == "mouse":
            self.buttons_page = ButtonsPage(self, dev)
            self._add("buttons", "Buttons", self.buttons_page.widget)
        self.lighting_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.lighting_stack.add_named(status("Detecting lighting…", spinner=True), "loading")
        self.lighting_stack.add_named(
            status("No Controllable Lighting", "This device has no lighting that Razer Control can drive."), "none")
        self.lighting_page_added = False
        if self.model.has_lighting or not self.model.known:
            self._add("lighting", "Lighting", self.lighting_stack)
            self.lighting_page_added = True
        if self.has_power:
            self._add("power", "Power", self._build_power_page())
        if not self.pages:
            self.stack.add_named(
                status("Nothing to Set Up", "This device has no settings that Razer Control can change."), "nothing")
        self._show_stats()
        self._show_details()

    def _add(self, name: str, title: str, widget: Gtk.Widget):
        self.stack.add_named(widget, name)
        self.pages.append((name, title))

    # used by ButtonsPage
    def toast(self, msg):
        self.win.toast(msg)

    def run(self, fn, done=None):
        self.win.run(fn, done)

    def set_narrow(self, narrow: bool):
        for line in self.stage_rows + ([self.dpi_line] if self.dpi_line else []):
            line.set_narrow(narrow)
        for s in self.lighting:
            s.set_narrow(narrow)

    # ---- the column ------------------------------------------------------

    def _kind(self) -> str:
        return KIND_LABELS.get(self.model.kind, "Device")

    def _build_column(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sub = self._kind()
        if self.model.kind in ("mouse", "keyboard"):
            sub = f"{'Wireless' if self.model.wireless else 'Wired'} {sub.lower()}"
        box.append(hero(icon_or(KIND_ICONS.get(self.model.kind, ""), "input-mouse-symbolic"), self.dev.name, sub))

        self.batt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=24,
                                visible=self.model.has_battery)
        line = Gtk.Box(spacing=10)
        self.batt_label = Gtk.Label(label="—", xalign=0, hexpand=True, css_classes=["rz-stage-big"])
        line.append(self.batt_label)
        self.batt_icon = Gtk.Image(icon_name="battery-missing-symbolic", pixel_size=28, valign=Gtk.Align.CENTER)
        line.append(self.batt_icon)
        self.batt_box.append(line)
        self.batt_bar = Gtk.ProgressBar(margin_top=6)
        self.batt_box.append(self.batt_bar)
        self.batt_sub = Gtk.Label(label="Battery", xalign=0, wrap=True, margin_top=8, css_classes=["rz-cap"])
        self.batt_box.append(self.batt_sub)
        box.append(self.batt_box)

        self.stats = Stats(margin_top=24)
        box.append(self.stats)
        self.devices_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)  # filled by the window
        box.append(self.devices_slot)
        box.append(stage_section("DETAILS"))
        self.details = Details()
        box.append(self.details)
        return box

    def _show_stats(self):
        pairs = []
        if self.has_dpi:
            pairs.append(("DPI", self.dpi_now))
        if self.model.polling_rates:
            pairs.append(("Report rate", self.poll_now))
        if self.model.features.get("idle"):
            pairs.append(("Sleeps after", self.idle_now))
        if self.lighting:
            pairs.append(("Lighting", EFFECT_LABELS[self.lighting[0].state["effect"]].split(" (")[0]))
        self.stats.set(pairs)

    def _show_details(self):
        pairs = [("Type", self._kind())]
        if self.model.kind in ("mouse", "keyboard"):
            pairs.append(("Connection", "Wireless" if self.model.wireless else "USB cable"))
        pairs += [("Firmware", self.firmware), ("Serial number", self.serial),
                  ("USB ID", f"1532:{self.dev.pid:04x} · interface {self.dev.node.interface}")]
        if self.model.verified:
            support = "Verified on this hardware"
        elif self.model.known:
            support = "Known model, from the openrazer device database"
        else:
            support = "Unknown model: basic support, features detected automatically"
        pairs.append(("Support", support))
        self.details.set(pairs)

    def colour(self):
        """The colour of this device's light (and the second one, if its effect has two), for the
        window to wear; None when the light has no colour of its own."""
        if self.lighting:
            state = self.lighting[0].state
        else:  # not read from the device yet: what was last set from here
            pid = f"{self.dev.pid:04x}"
            saved = self.win.settings.get("lighting", {})
            state = next((v for k, v in saved.items() if k == pid or k.startswith(pid + ":")), None)
        if not isinstance(state, dict) or state.get("effect", "static") not in EFFECTS_NEED["color1"]:
            return None
        try:
            first = tuple(c / 255 for c in hex_to_rgb(state.get("color1", "")))
            second = None
            if state.get("effect") in EFFECTS_NEED["color2"]:
                second = tuple(c / 255 for c in hex_to_rgb(state.get("color2", "")))
        except (ValueError, TypeError):
            return None
        return (first, second) if len(first) == 3 else None

    def lighting_changed(self):
        self._show_stats()
        self.win.recolour(self)

    # ---- pages -----------------------------------------------------------

    def _build_performance_page(self) -> Gtk.Widget:
        box = column_box()
        first = True
        if self.has_stages:
            self.stage_add_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add stage",
                                            css_classes=["flat"])
            self.stage_add_btn.connect("clicked", self._add_stage)
            box.append(section("DPI Stages", "Use the DPI button to cycle stages. Changes apply instantly.",
                               self.stage_add_btn, first=True))
            self.stage_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(self.stage_box)
            chips = Gtk.Box(spacing=8, margin_start=22, margin_end=22, margin_top=14)
            for label, vals in (
                ("Office", [800, 1200, 1600]),
                ("Gaming", [400, 800, 1600, 3200]),
                ("Precision", [400, 800, 1200]),
                ("Default", [400, 800, 1600, 3200, 6400]),
            ):
                vals = [v for v in vals if v <= (self.model.max_dpi or 20000)]
                b = chip(label, tooltip_text=" · ".join(str(v) for v in vals))
                b.connect("clicked", self._preset, vals)
                chips.append(b)
            box.append(chips)
            first = False
        elif self.has_dpi:
            box.append(section("Sensitivity", first=True))
            self.dpi_line = DpiLine(self, "DPI", self.model.min_dpi or 100,
                                    lambda _v: None if self.loading else self.dpi_apply())
            box.append(self.dpi_line)
            first = False

        if self.model.polling_rates:
            box.append(section("Report Rate", first=first))
            self.poll_drop = dropdown(f"{hz} Hz" for hz in self.model.polling_rates)
            self.poll_drop.connect("notify::selected", self._poll_changed)
            box.append(setting("Polling rate", "Higher is smoother but uses more CPU and battery", self.poll_drop))
        return scrolled(box)

    def _fill_lighting(self, zones: list[Zone]):
        self.lighting = []
        if not zones:
            self.lighting_stack.set_visible_child_name("none")
            self.lighting_changed()
            return
        box = column_box()
        for i, z in enumerate(zones):
            s = LightingSection(self, z, first=i == 0)
            self.lighting.append(s)
            box.append(s.box)
        box.append(note_label("Effects are stored on the device and persist without this app running.",
                              margin_start=22, margin_end=22, margin_top=18))
        old = self.lighting_stack.get_child_by_name("zones")
        if old:
            self.lighting_stack.remove(old)
        self.lighting_stack.add_named(scrolled(box), "zones")
        self.lighting_stack.set_visible_child_name("zones")
        self.lighting_changed()

    def _build_power_page(self) -> Gtk.Widget:
        box = column_box()
        box.append(section("Battery Saving", first=True))
        f = self.model.features
        self.idle_spin = spin(1, 15)
        self.idle_spin.connect("value-changed", self._power_changed)
        row = setting("Sleep after", "Minutes of inactivity before the device sleeps", self.idle_spin)
        row.set_visible(bool(f.get("idle")))
        box.append(row)
        self.lowbat_spin = spin(5, 30)
        self.lowbat_spin.connect("value-changed", self._power_changed)
        row = setting("Low battery warning", "Lighting blinks red below this percentage", self.lowbat_spin)
        row.set_visible(bool(f.get("low_battery")))
        box.append(row)
        return scrolled(box)

    # ---- DPI -------------------------------------------------------------

    def _rebuild_stage_rows(self):
        self.loading = True
        clear(self.stage_box)
        self.stage_rows = []
        group = None
        for i, val in enumerate(self.stages):
            line = DpiLine(self, f"Stage {i + 1}", val, lambda v, i=i: self._stage_value(i, v))
            radio = Gtk.CheckButton(valign=Gtk.Align.CENTER, tooltip_text="Make active")
            if group:
                radio.set_group(group)
            else:
                group = radio
            radio.set_active(i + 1 == self.active_stage)
            radio.connect("toggled", self._stage_radio, i)
            line.prepend(radio)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove stage",
                            css_classes=["flat"])
            rm.set_sensitive(len(self.stages) > 1)
            rm.connect("clicked", self._remove_stage, i)
            line.append(rm)
            self.stage_box.append(line)
            self.stage_rows.append(line)
        self.stage_add_btn.set_sensitive(len(self.stages) < 5)
        self.loading = False
        self._update_dpi_now()

    def _update_dpi_now(self):
        for i, line in enumerate(self.stage_rows):
            (line.add_css_class if i + 1 == self.active_stage else line.remove_css_class)("on")
        if self.stages and 1 <= self.active_stage <= len(self.stages):
            self.dpi_now = f"{self.stages[self.active_stage - 1]} · stage {self.active_stage}"
            self._show_stats()

    def _stage_value(self, i, value):
        if self.loading:
            return
        self.stages[i] = value
        self._update_dpi_now()
        self.stage_apply()

    def _stage_radio(self, radio, i):
        if self.loading or not radio.get_active():
            return
        self.active_stage = i + 1
        self._update_dpi_now()
        self.stage_apply()

    def _add_stage(self, *_):
        if len(self.stages) >= 5:
            return
        self.stages.append(min(self.model.max_dpi or 20000, (self.stages[-1] * 2) if self.stages else 800))
        self._rebuild_stage_rows()
        self.stage_apply()

    def _remove_stage(self, _btn, i):
        if len(self.stages) <= 1:
            return
        del self.stages[i]
        if self.active_stage > len(self.stages) or self.active_stage == i + 1:
            self.active_stage = max(1, min(self.active_stage, len(self.stages)))
        elif self.active_stage > i + 1:
            self.active_stage -= 1
        self._rebuild_stage_rows()
        self.stage_apply()

    def _preset(self, _btn, vals):
        if not vals:
            return
        self.stages = list(vals)
        self.active_stage = min(2, len(vals))
        self._rebuild_stage_rows()
        self.stage_apply()

    def _apply_stages(self):
        active, stages, dev = self.active_stage, [(v, v) for v in self.stages], self.dev
        self.run(lambda: dev.set_dpi_stages(active, stages))

    def _apply_single_dpi(self):
        v, dev = self.dpi_line.value, self.dev
        self.dpi_now = str(v)
        self._show_stats()
        self.run(lambda: dev.set_dpi(v))

    # ---- polling / power -------------------------------------------------

    def _poll_changed(self, *_):
        if self.loading:
            return
        hz, dev = self.model.polling_rates[self.poll_drop.get_selected()], self.dev
        self.poll_now = f"{hz} Hz"
        self._show_stats()
        self.run(lambda: dev.set_polling_rate(hz), lambda _r: self.toast(f"Polling rate set to {hz} Hz"))

    def _power_changed(self, *_):
        if not self.loading:
            self.idle_now = f"{int(self.idle_spin.get_value())} min"
            self._show_stats()
            self.power_apply()

    def _apply_power(self):
        idle, low, dev, f = int(self.idle_spin.get_value()) * 60, int(self.lowbat_spin.get_value()), self.dev, self.model.features

        def work():
            if f.get("idle"):
                dev.set_idle_time(idle)
            if f.get("low_battery"):
                dev.set_low_battery_threshold(low)

        self.run(work)

    # ---- reading state ---------------------------------------------------

    def refresh_all(self):
        dev, f = self.dev, self.model.features
        need_zones = self.lighting_page_added and dev.zones is None

        def work():
            out = {"errors": []}

            def get(key, fn):
                if "asleep" in out:
                    return
                try:
                    out[key] = fn()
                except DeviceAsleep as e:
                    out["asleep"] = str(e)
                except RazerError as e:
                    out["errors"].append(f"{key}: {e}")

            get("firmware", dev.firmware)
            get("serial", dev.serial)
            if self.has_stages:
                get("stages", dev.dpi_stages)
            elif self.has_dpi:
                get("dpi", dev.dpi)
            if self.model.polling_rates:
                get("poll", dev.polling_rate)
            if f.get("battery"):
                get("battery", dev.battery)
            if f.get("charging"):
                get("charging", dev.charging)
            if f.get("idle"):
                get("idle", dev.idle_time)
            if f.get("low_battery"):
                get("lowbat", dev.low_battery_threshold)
            if self.lighting_page_added:
                get("zones", dev.probe_zones)
                for z in dev.zones or []:
                    if z.has_brightness:
                        get(f"bright:{z.key}", z.get_brightness)
            return out

        self.run(work, lambda out: self._apply_all(out, need_zones))
        if self.buttons_page:
            self.buttons_page.load()

    def _apply_all(self, out: dict, build_zones: bool = False):
        self.loading = True
        try:
            if "asleep" in out:
                self.batt_label.set_label("Asleep")
                self.batt_icon.set_from_icon_name("weather-clear-night-symbolic")
                self.batt_sub.set_label("Move or press the device to wake it")
                self.battery_text = "Asleep"
                self.win.device_changed(self)
                if not self.asleep_retry:
                    self.asleep_retry = GLib.timeout_add_seconds(5, self._asleep_retry)
            if "firmware" in out:
                self.firmware = out["firmware"] or "—"
            if "serial" in out:
                self.serial = out["serial"] or "—"
            if "firmware" in out or "serial" in out:
                self._show_details()
            if "stages" in out and not self.stage_apply.pending:
                active, st = out["stages"]
                stages = [x for x, _y in st] or [800]
                active = max(1, min(active, len(stages)))
                # only when something moved (the DPI button, another program): rebuilding the lines
                # would take the keyboard away from a figure being typed
                if stages != self.stages or active != self.active_stage or len(self.stage_rows) != len(stages):
                    self.stages, self.active_stage = stages, active
                    self._rebuild_stage_rows()
                    self.loading = True
            if "dpi" in out and not self.dpi_apply.pending:
                self.dpi_line.spin.set_value(out["dpi"][0])
                self.dpi_now = str(out["dpi"][0])
            if "poll" in out and out["poll"] in self.model.polling_rates:
                self.poll_drop.set_selected(self.model.polling_rates.index(out["poll"]))
                self.poll_now = f"{out['poll']} Hz"
            self._apply_battery(out)
            if "idle" in out:
                minutes = max(1, min(15, round(out["idle"] / 60)))
                self.idle_spin.set_value(minutes)
                self.idle_now = f"{minutes} min"
            if "lowbat" in out:
                self.lowbat_spin.set_value(max(5, min(30, out["lowbat"])))
            if "zones" in out and (build_zones or not self.lighting):
                self._fill_lighting(out["zones"])
            for s in self.lighting:
                if f"bright:{s.zone.key}" in out:
                    s.set_brightness(out[f"bright:{s.zone.key}"])
            self._show_stats()
        finally:
            self.loading = False
        for e in out["errors"]:
            print(f"razer-control [{self.dev.name}]:", e, file=sys.stderr)

    def _asleep_retry(self):
        self.asleep_retry = 0
        if self.win.current is self:
            self.refresh_all()
        return GLib.SOURCE_REMOVE

    def refresh_status(self):
        dev, f = self.dev, self.model.features
        if not (f.get("battery") or self.has_stages):
            return

        def work():
            out = {"errors": []}
            try:
                if f.get("battery"):
                    out["battery"] = dev.battery()
                if f.get("charging"):
                    out["charging"] = dev.charging()
                if self.has_stages:
                    out["stages"] = dev.dpi_stages()
            except DeviceAsleep as e:
                out["asleep"] = str(e)
            except RazerError as e:
                out["errors"].append(str(e))
            return out

        def done(out):
            if "asleep" not in out:
                self._apply_all(out)

        self.run(work, done)

    def _apply_battery(self, out: dict):
        if "battery" not in out:
            return
        lvl, chg = out["battery"], out.get("charging", False)
        self.batt_label.set_label(f"{lvl}%")
        self.batt_bar.set_fraction(max(0.0, min(1.0, lvl / 100)))
        (self.batt_bar.add_css_class if lvl <= 15 and not chg else self.batt_bar.remove_css_class)("low")
        self.batt_icon.set_from_icon_name(battery_icon(lvl, chg))
        if chg:
            self.batt_sub.set_label("Charging" if lvl < 100 else "Fully charged")
        else:
            self.batt_sub.set_label("On battery" + (" · charge soon" if lvl <= 15 else ""))
        self.battery_text = f"{lvl}%"
        self.win.device_changed(self)


# ---------------------------------------------------------------------------
# main window


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        settings = load_settings()
        size = settings.get("window") if isinstance(settings.get("window"), dict) else {}
        super().__init__(application=app, title="Razer Control",
                         default_width=int(size.get("width", 1100)), default_height=int(size.get("height", 740)),
                         width_request=400, height_request=480)
        self.add_css_class("rz")
        self.settings = settings
        self.worker = Worker()
        self.devices: list[RazerDevice] = []
        self.views: dict[int, DeviceView] = {}
        self.current: DeviceView | None = None
        self.tabs: dict[str, Gtk.Button] = {}
        self.narrow = False
        self.stage_open = False  # narrow window: the device has the whole window
        self.discover_src = 0
        self.battery_src = 0
        self.discovering = False

        self._static_css = Gtk.CssProvider()
        self._static_css.connect("parsing-error",
                                 lambda _p, _section, err: print("razer-control css:", err.message, file=sys.stderr))
        self._static_css.load_from_string(CSS)
        self._palette_css = Gtk.CssProvider()
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(display, self._static_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_display(display, self._palette_css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self._palette = None
        self._colours = (HOUSE, None)
        self._apply_palette(HOUSE)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._apply_palette(*self._colours))

        self._build()
        self.connect("notify::is-active", self._on_focus)
        self.connect("close-request", self._on_close)
        self.discover()

    # ---- building the window ---------------------------------------------

    def _build(self):
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        whole = Gtk.Box()
        self.toasts.set_child(whole)

        self.main = Adw.ToolbarView(hexpand=True)
        self.main.add_top_bar(self._build_header())
        self.main.add_top_bar(self._build_tabs())
        self.banner = Adw.Banner(revealed=False)
        self.main.add_top_bar(self.banner)

        self.outer = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.outer.add_named(status("Looking for Razer devices…", spinner=True), "searching")
        self.missing_page = status("No Razer Device Found",
                                   "Plug in a Razer mouse, keyboard or accessory. Searching…")
        self.outer.add_named(self.missing_page, "missing")
        self.outer.add_named(self._build_permission(), "permission")
        self.view_holder = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.outer.add_named(self.view_holder, "main")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        inner.append(self.outer)
        inner.append(self._build_mini())
        self.main.set_content(inner)
        whole.append(self.main)
        whole.append(self._build_stage())

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(NARROW))
        narrow.connect("apply", lambda _b: self._set_narrow(True))
        narrow.connect("unapply", lambda _b: self._set_narrow(False))
        self.add_breakpoint(narrow)
        self._layout()

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def _build_header(self) -> Gtk.Widget:
        self.header = Adw.HeaderBar(show_title=False, show_end_title_buttons=False)
        self.header.pack_start(Gtk.Label(label="razer control", css_classes=["rz-wordmark"], margin_start=10))
        menu = Gio.Menu()
        menu.append("Supported Devices", "app.supported")
        menu.append("About Razer Control", "app.about")
        menu.append("Quit", "app.quit")
        self.header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Main menu"))
        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Rescan devices")
        self.refresh_btn.connect("clicked", lambda *_: self.discover())
        self.header.pack_end(self.refresh_btn)
        return self.header

    def _build_tabs(self) -> Gtk.Widget:
        """The row of big words under the header: the pages of the device on show."""
        self.tab_row = Gtk.Box(spacing=4, margin_start=22, margin_end=14, margin_top=2, margin_bottom=10,
                               visible=False)
        self.tab_names = Gtk.Box(spacing=4)
        # Where the window is just too tight the names give way at their end; they never push the column.
        self.tab_row.append(Gtk.ScrolledWindow(child=self.tab_names, hexpand=True, propagate_natural_width=True,
                                               propagate_natural_height=True,
                                               hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                                               vscrollbar_policy=Gtk.PolicyType.NEVER))
        return self.tab_row

    def _build_permission(self) -> Gtk.Widget:
        command = (f"sudo install -m644 {UDEV_RULE_SRC} /etc/udev/rules.d/ "
                   "&& sudo udevadm control --reload && sudo udevadm trigger")
        page = status("Permission Needed",
                      "Razer Control needs access to your Razer devices. Run this once in a terminal, "
                      "then replug the device.")
        page.append(Gtk.Label(label=command, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                              xalign=0, max_width_chars=56, margin_top=8, css_classes=["rz-command"]))
        copy = Gtk.Button(label="Copy Command", halign=Gtk.Align.CENTER, margin_top=8,
                          css_classes=["pill", "suggested-action"])

        def copied(*_):
            self.get_clipboard().set(command)
            self.toast("Command copied")

        copy.connect("clicked", copied)
        page.append(copy)
        return page

    def _build_mini(self) -> Gtk.Widget:
        """On a narrow window the column is gone: this line stands in for it, and opens it."""
        self.mini = Gtk.Box(css_classes=["rz-mini"], visible=False)
        inner = Gtk.Box(spacing=12)
        self.mini_icon = Gtk.Image(icon_name="input-mouse-symbolic")
        inner.append(self.mini_icon)
        self.mini_name = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                   css_classes=["rz-row-text"])
        inner.append(self.mini_name)
        self.mini_end = Gtk.Label(css_classes=["rz-mini-end"])
        inner.append(self.mini_end)
        inner.append(Gtk.Image(icon_name="go-next-symbolic", css_classes=["rz-chevron"]))
        button = Gtk.Button(child=inner, hexpand=True, css_classes=["flat", "rz-mini-button"],
                            tooltip_text="Battery and details")
        button.connect("clicked", lambda *_: self.show_stage(True))
        self.mini.append(button)
        return self.mini

    def _build_stage(self) -> Gtk.Widget:
        self.stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["rz-stage"], visible=False)
        strip = Gtk.Box(margin_start=8, margin_end=6, margin_top=6)
        self.stage_back = Gtk.Button(icon_name="go-previous-symbolic", css_classes=["flat"], tooltip_text="Back",
                                     valign=Gtk.Align.CENTER)
        self.stage_back.connect("clicked", lambda *_: self.show_stage(False))
        strip.append(self.stage_back)
        strip.append(Gtk.Box(hexpand=True, height_request=34))
        strip.append(Gtk.WindowControls(side=Gtk.PackType.END))
        self.stage.append(Gtk.WindowHandle(child=strip))
        self.stage_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_start=26, margin_end=26,
                                  margin_bottom=24, margin_top=6)
        self.stage_clamp = Adw.Clamp(child=self.stage_slot, maximum_size=COLUMN, tightening_threshold=COLUMN)
        self.stage.append(Gtk.ScrolledWindow(child=self.stage_clamp, vexpand=True,
                                             hscrollbar_policy=Gtk.PolicyType.NEVER))
        return self.stage

    # ---- layout ----------------------------------------------------------

    def _set_narrow(self, narrow: bool):
        self.narrow = narrow
        (self.add_css_class if narrow else self.remove_css_class)("narrow")
        if not narrow:
            self.stage_open = False
        for view in self.views.values():
            view.set_narrow(narrow)
        self._layout()

    def _layout(self):
        have, wide = self.current is not None, not self.narrow
        if not have:
            self.stage_open = False
        self.main.set_visible(not have or wide or not self.stage_open)
        self.stage.set_visible(have and (wide or self.stage_open))
        self.stage.set_hexpand(not wide)
        self.stage.set_size_request(COLUMN if wide else -1, -1)
        for setter in (self.stage_clamp.set_maximum_size, self.stage_clamp.set_tightening_threshold):
            setter(COLUMN if wide else 560)
        self.stage_back.set_visible(not wide)
        # the window's buttons sit on the column while it is there
        self.header.set_show_end_title_buttons(not self.stage.get_visible())
        self.tab_row.set_visible(have and bool(self.current.pages))
        self.mini.set_visible(have and not wide)

    def show_stage(self, show: bool):
        self.stage_open = show and self.narrow
        self._layout()

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape and self.stage_open:
            self.show_stage(False)
            return True
        return False

    def _apply_palette(self, rgb, second=None):
        """Dress the window in the colour of the device's light."""
        self._colours = (rgb, second)
        key = (rgb, second, Adw.StyleManager.get_default().get_dark())
        if key != self._palette:  # each load restyles the whole window
            self._palette = key
            self._palette_css.load_from_string(palette_css(*key))

    def recolour(self, view: DeviceView):
        if view is self.current:
            self._apply_palette(*(view.colour() or (HOUSE, None)))

    # ---- the device on show ----------------------------------------------

    def set_tab(self, name: str):
        view = self.current
        if view is None or not view.pages:
            return
        if name not in dict(view.pages):
            name = view.pages[0][0]
        view.tab = name
        view.stack.set_visible_child_name(name)
        for n, tab in self.tabs.items():
            (tab.add_css_class if n == name else tab.remove_css_class)("on")
        self.settings["tab"] = name  # saved when the window closes

    def _fill_tabs(self, view: DeviceView):
        clear(self.tab_names)
        self.tabs = {}
        for name, title in view.pages:
            tab = self.tabs[name] = Gtk.Button(label=title, css_classes=["rz-tab", "rz-display"])
            tab.connect("clicked", lambda _b, n=name: self.set_tab(n))
            self.tab_names.append(tab)
        self.set_tab(view.tab or self.settings.get("tab", ""))

    def _fill_devices(self, view: DeviceView):
        """With more than one device plugged in, the column lists them: a click changes device."""
        clear(view.devices_slot)
        if len(self.devices) < 2:
            return
        view.devices_slot.append(stage_section("DEVICES"))
        for i, dev in enumerate(self.devices):
            inner = Gtk.Box(spacing=12)
            inner.append(Gtk.Image(icon_name=icon_or(KIND_ICONS.get(dev.model.kind, ""), "input-mouse-symbolic")))
            inner.append(Gtk.Label(label=dev.name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            button = Gtk.Button(child=inner, css_classes=["flat", "rz-device"] + (["on"] if dev is view.dev else []))
            button.connect("clicked", lambda _b, i=i: self._pick(i))
            view.devices_slot.append(button)

    def _show_mini(self):
        view = self.current
        if view is None:
            return
        self.mini_icon.set_from_icon_name(icon_or(KIND_ICONS.get(view.model.kind, ""), "input-mouse-symbolic"))
        self.mini_name.set_label(view.dev.name)
        self.mini_end.set_label(view.battery_text)

    def device_changed(self, view: DeviceView):
        if view is self.current:
            self._show_mini()

    # ---- plumbing --------------------------------------------------------

    def persist(self):
        try:
            save_settings(self.settings)
        except OSError as e:
            self.toast(f"Could not save settings: {e}")

    def toast(self, msg: str):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(msg), timeout=3))

    def run(self, fn, done=None):
        self.worker.submit(fn, done, self.on_error)

    def on_error(self, e: Exception):
        if isinstance(e, RazerError):  # includes DeviceAsleep
            self.toast(str(e))
        elif isinstance(e, OSError):
            self.toast("Lost connection to a device")
            self.discover()
        else:
            self.toast(f"Error: {e}")
            raise e

    def _on_focus(self, *_):
        if self.is_active() and self.current and not self.current.stage_apply.pending:
            self.current.refresh_status()

    def _on_close(self, *_):
        if not self.is_maximized():
            self.settings["window"] = {"width": self.get_width(), "height": self.get_height()}
        try:
            save_settings(self.settings)
        except OSError:
            pass
        for d in self.devices:
            d.close()
        return False

    # ---- discovery -------------------------------------------------------

    def discover(self):
        if self.discovering:
            return
        self.discovering = True
        if not self.devices:
            self.outer.set_visible_child_name("searching")
        old = list(self.devices)

        def work():
            for d in old:
                d.close()
            return open_devices()

        def done(res):
            self.discovering = False
            self._discovered(*res)

        def fail(e):
            self.discovering = False
            self.on_error(e)

        self.worker.submit(work, done, fail)

    def _discovered(self, devices, errors):
        prev_pid = self.current.dev.pid if self.current else None
        was_open = self.stage_open
        self.devices = devices
        for view in list(self.views.values()):
            self.view_holder.remove(view.stack)
        clear(self.stage_slot)
        self.views, self.current = {}, None
        if self.battery_src:
            GLib.source_remove(self.battery_src)
            self.battery_src = 0

        unsupported = list(dict.fromkeys(e.split(":", 2)[1] for e in errors if e.startswith("unsupported:")))
        for e in errors:
            print("razer-control:", e, file=sys.stderr)
        self.banner.set_title(f"Detected but not controllable: {', '.join(unsupported)}" if unsupported else "")
        self.banner.set_revealed(bool(unsupported and devices))

        if not devices:
            clear(self.tab_names)
            self.tabs = {}
            self._apply_palette(HOUSE)
            self._layout()
            if any(e.startswith("permission:") for e in errors):
                self.outer.set_visible_child_name("permission")
            else:
                desc = "Plug in a Razer mouse, keyboard or accessory. Searching…"
                if unsupported:
                    desc += "\n\nDetected but not controllable: " + ", ".join(unsupported)
                self.missing_page.text.set_label(desc)
                self.outer.set_visible_child_name("missing")
            if not self.discover_src:
                self.discover_src = GLib.timeout_add_seconds(3, self._rediscover)
            return
        if self.discover_src:
            GLib.source_remove(self.discover_src)
            self.discover_src = 0

        idx = next((i for i, d in enumerate(devices) if d.pid == prev_pid), 0)
        self.outer.set_visible_child_name("main")
        self.stage_open = was_open and self.narrow
        self._select(idx)
        self.battery_src = GLib.timeout_add_seconds(BATTERY_REFRESH_S, self._battery_tick)

    def _rediscover(self):
        self.discover_src = 0
        self.discover()
        return GLib.SOURCE_REMOVE

    def _battery_tick(self):
        if self.current:
            self.current.refresh_status()
        return GLib.SOURCE_CONTINUE

    def _pick(self, idx: int):
        if 0 <= idx < len(self.devices) and (not self.current or self.current.dev is not self.devices[idx]):
            self._select(idx)

    def _select(self, idx: int):
        dev = self.devices[idx]
        view = self.views.get(idx)
        fresh = view is None
        if fresh:
            view = DeviceView(self, dev)
            self.views[idx] = view
            self.view_holder.add_named(view.stack, f"dev{idx}")
        self.current = view
        self.view_holder.set_visible_child(view.stack)
        clear(self.stage_slot)
        self.stage_slot.append(view.column)
        self._fill_tabs(view)
        self._fill_devices(view)
        self.recolour(view)
        self._show_mini()
        self._layout()
        if fresh:
            view.refresh_all()
        else:
            view.refresh_status()


class SupportedDialog(Adw.Dialog):
    def __init__(self):
        super().__init__(title="Supported Devices", content_width=520, content_height=640)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        search = Gtk.SearchEntry(placeholder_text="Search devices", margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        tv.add_top_bar(search)
        db = device_db()
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_start=12, margin_end=12, margin_bottom=12)
        lb.add_css_class("boxed-list")
        self.search_text = {}
        for pid, e in sorted(db.items(), key=lambda kv: (kv[1]["type"], kv[1]["name"])):
            sub = f"{KIND_LABELS.get(e['type'], e['type'])} · 1532:{pid:04x}"
            if e.get("protocol") != "razer":
                sub += " · not supported (headset protocol)"
            r = Adw.ActionRow(title=GLib.markup_escape_text(e["name"]), subtitle=sub)
            r.add_prefix(Gtk.Image(icon_name=KIND_ICONS.get(e["type"], "input-mouse-symbolic")))
            self.search_text[r] = f"{e['name']} {e['type']} {pid:04x}".lower()
            lb.append(r)
        lb.set_filter_func(lambda row: search.get_text().lower() in self.search_text.get(row, ""))
        search.connect("search-changed", lambda *_: lb.invalidate_filter())
        supported = sum(1 for e in db.values() if e.get("protocol") == "razer")
        head = Gtk.Label(label=f"{supported} supported models · device data from the openrazer project",
                         margin_top=6, margin_bottom=6, wrap=True)
        head.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(head)
        box.append(lb)
        tv.set_content(Gtk.ScrolledWindow(child=box, vexpand=True))
        self.set_child(tv)


class RazerControlApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.connect("activate", self._on_activate)
        for name, cb in (("about", self._about), ("supported", self._supported), ("quit", lambda *_: self.quit())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def _on_activate(self, *_):
        win = self.get_active_window() or MainWindow(self)
        win.present()

    def _supported(self, *_):
        SupportedDialog().present(self.get_active_window())

    def _about(self, *_):
        d = Adw.AboutDialog(
            application_name="Razer Control",
            application_icon="input-mouse-symbolic",
            developer_name="Arjun Vasu",
            website="https://github.com/voidrlm/razer-control",
            issue_url="https://github.com/voidrlm/razer-control/issues",
            version="2.0",
            comments="Configure DPI, polling rate, buttons, lighting and power settings for Razer devices — no kernel driver required.",
            license_type=Gtk.License.GPL_2_0,
        )
        d.add_credit_section("Device data", ["openrazer project (GPL-2.0)"])
        d.add_credit_section("Button protocol notes", ["OpenSnek"])
        d.present(self.get_active_window())


def main():
    return RazerControlApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
