"""The look of the window, and the small building blocks its pages are made of."""

from __future__ import annotations

import colorsys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango  # noqa: E402

COLUMN = 380  # px: the width of the column on the right that shows the device
WIDE = 860  # the pages stop growing at this width
HOUSE = (0.27, 0.84, 0.17)  # Razer's green, worn while the light has no colour of its own

# The colours offered next to the colour button.
SWATCHES = (
    ("Green", "#44d62c"), ("Red", "#e01b24"), ("Orange", "#ff7800"), ("Yellow", "#f6d32d"),
    ("Blue", "#3584e4"), ("Purple", "#9141ac"), ("Pink", "#ff5fa2"), ("White", "#ffffff"),
)

CSS = """
/* the window fades from the colour of the device's light into its neighbour: that gradient is
   written with the colours (see palette_css) */
window.rz {
  background-color: color-mix(in srgb, var(--window-bg-color), var(--rz-tint) 11%);
  transition: background-color 600ms ease;
}
.rz-display { font-weight: 800; letter-spacing: -0.02em; }
.rz-dim { opacity: 0.56; }
.rz-wordmark { font-size: 1.3em; font-weight: 900; letter-spacing: -0.04em; color: var(--accent-color); }

/* the names of the pages are the navigation: the one on show in full ink */
button.rz-tab { font-size: 1.7em; padding: 0 12px 0 0; min-height: 0; background: none; box-shadow: none;
  opacity: 0.32; transition: opacity 160ms ease; }
button.rz-tab:hover { opacity: 0.6; }
button.rz-tab.on { opacity: 1; }
.narrow button.rz-tab { font-size: 1.2em; padding-right: 8px; }

.rz-section { font-size: 1.15em; }
.rz-note { font-size: 0.9em; opacity: 0.56; }
.rz-row { min-height: 54px; padding: 6px 0; border-bottom: 1px solid alpha(currentColor, 0.07); }
.rz-row-text { font-size: 1.03em; }
.rz-row-sub { font-size: 0.9em; opacity: 0.56; }
.rz-row-sub.custom { color: var(--accent-color); opacity: 1; font-weight: 600; }
.rz-row.on .rz-row-text { color: var(--accent-color); font-weight: 700; }
.rz-chevron { opacity: 0.3; }
list.rz-list { background: none; }
list.rz-list > row { padding: 0 22px; border-radius: 8px; }
list.rz-list > row .rz-row { padding: 0; }

button.rz-chip { min-height: 32px; padding: 0 16px; border-radius: 999px; font-weight: 700; box-shadow: none;
  color: var(--accent-color); background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent); }
button.rz-chip:hover { filter: brightness(1.08); }
button.rz-chip.danger { color: var(--error-color); background-color: alpha(var(--error-color), 0.12); }
.narrow button.rz-chip { padding: 0 10px; }
button.rz-swatch { min-width: 22px; min-height: 22px; padding: 0; border-radius: 999px;
  box-shadow: inset 0 0 0 1px alpha(currentColor, 0.2); }
button.rz-swatch.on { outline: 2px solid currentColor; outline-offset: 2px; }
.rz-welcome-title { font-size: 2em; }
.rz-command { font-family: monospace; font-size: 0.9em; padding: 12px 14px; border-radius: 12px;
  background-color: alpha(currentColor, 0.07); }

/* the column on the right: the device, in the colour of its light */
.rz-stage { color: white;
  background-image: linear-gradient(to bottom, var(--rz-a), var(--rz-m) 46%, var(--rz-b)); }
.rz-stage button, .rz-stage windowcontrols button { color: white; box-shadow: none; }
.rz-stage button.flat:hover { background-color: alpha(white, 0.12); }
.rz-stage-title { font-size: 1.5em; line-height: 1.12; }
.rz-stage-sub { font-size: 1.02em; font-weight: 600; color: var(--rz-ink); }
.rz-stage-big { font-size: 2.6em; font-weight: 800; letter-spacing: -0.03em; font-feature-settings: "tnum"; }
.rz-hero { background-color: alpha(white, 0.12); border-radius: 22px; }
.rz-cap { font-size: 0.8em; opacity: 0.62; }
.rz-stat { font-size: 1.12em; font-weight: 700; font-feature-settings: "tnum"; }
.rz-stage-section { font-size: 0.8em; font-weight: 700; opacity: 0.62; margin-top: 22px; margin-bottom: 4px; }
.rz-key { opacity: 0.62; }
.rz-detail { border-bottom: 1px solid alpha(white, 0.1); padding: 6px 0; }
.rz-stage progressbar > trough { min-height: 6px; border-radius: 3px; background-color: alpha(white, 0.18); }
.rz-stage progressbar > trough > progress { min-height: 6px; border-radius: 3px;
  background-color: var(--rz-ink); }
.rz-stage progressbar.low > trough > progress { background-color: #ff7b63; }
.rz-stage button.rz-device { padding: 8px 10px; border-radius: 14px; font-weight: 400; }
.rz-stage button.rz-device.on { background-color: alpha(white, 0.14); font-weight: 700; }

.rz-mini { padding: 6px 8px; border-top: 1px solid alpha(currentColor, 0.1); }
button.rz-mini-button { padding: 6px 10px; border-radius: 12px; font-weight: 400; }
.rz-mini-end { opacity: 0.62; font-feature-settings: "tnum"; }
""" + "".join(f"button.rz-swatch.rz-sw-{i} {{ background-color: {colour}; }}\n"
              for i, (_name, colour) in enumerate(SWATCHES))


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(round(min(1, max(0, c)) * 255) for c in rgb)


def palette_css(rgb, second=None, dark=True) -> str:
    """The window's colours, worked out from one colour (and the one it fades into): deep in the
    column on the right, bright in the accents, a light wash over the rest."""
    h, _l, s = colorsys.rgb_to_hls(*rgb)
    s = 0.0 if s < 0.08 else min(0.82, max(0.38, s))  # a white or grey light stays grey
    top = colorsys.hls_to_rgb(h, 0.27, min(s, 0.6))
    mid = colorsys.hls_to_rgb(h, 0.19, min(s, 0.55))
    bottom = colorsys.hls_to_rgb(h, 0.1, min(s, 0.5))
    ink = colorsys.hls_to_rgb(h, 0.76, min(0.95, s + 0.15)) if s else (0.93, 0.93, 0.95)
    text = colorsys.hls_to_rgb(h, 0.72 if dark else 0.36, s)
    fill = colorsys.hls_to_rgb(h, 0.64 if dark else 0.42, s)
    on_fill = "#111114" if 0.2126 * fill[0] + 0.7152 * fill[1] + 0.0722 * fill[2] > 0.5 else "#ffffff"
    if second is not None:
        h2, _l2, s2 = colorsys.rgb_to_hls(*second)
        s2 = 0.0 if s2 < 0.08 else min(0.82, max(0.38, s2))
    else:
        h2, s2 = (h + 0.08) % 1, s
    wash = 0.34 if dark else 0.55
    wa = colorsys.hls_to_rgb(h, wash, s)
    wm = colorsys.hls_to_rgb(h, wash * (0.7 if dark else 1.2), s * 0.8)
    wb = colorsys.hls_to_rgb(h2, wash, s2)
    amount, middle = (30, 13) if dark else (22, 9)

    def mix(colour, part):
        return f"color-mix(in srgb, var(--window-bg-color), {_hex(colour)} {part}%)"

    return (
        f"window.rz {{ background-image: linear-gradient(to right, {mix(wa, amount)}, "
        f"{mix(wm, middle)} 50%, {mix(wb, amount)}); }}\n"
        f":root {{ --rz-tint: {_hex(top)}; --rz-a: {_hex(top)}; --rz-m: {_hex(mid)}; --rz-b: {_hex(bottom)}; "
        f"--rz-ink: {_hex(ink)}; --accent-color: {_hex(text)}; --accent-bg-color: {_hex(fill)}; "
        f"--accent-fg-color: {on_fill}; }}"
    )


# ---------------------------------------------------------------------------
# the pages on the left


def clear(box: Gtk.Widget):
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def scrolled(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """A page: its content in the middle, no wider than WIDE, scrolling when it is too tall."""
    return Gtk.ScrolledWindow(
        child=Adw.Clamp(child=child, maximum_size=WIDE, tightening_threshold=WIDE),
        hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
    )


def column_box() -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_bottom=28)


def section(title: str, note: str = "", end: Gtk.Widget | None = None, first: bool = False) -> Gtk.Box:
    """A heading over a group of rows, with a paler line of explanation and a button at its end."""
    box = Gtk.Box(spacing=12, margin_start=22, margin_end=22, margin_top=4 if first else 26, margin_bottom=4)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
    texts.append(Gtk.Label(label=title, xalign=0, css_classes=["rz-section", "rz-display"]))
    if note:
        texts.append(note_label(note))
    box.append(texts)
    if end is not None:
        end.set_valign(Gtk.Align.CENTER)
        box.append(end)
    return box


def note_label(text: str, **kwargs) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, css_classes=["rz-note"], **kwargs)


def setting(title: str, sub: str = "", control: Gtk.Widget | None = None) -> Gtk.Box:
    """One line of a page: what it is on the left, the thing that changes it on the right."""
    row = Gtk.Box(spacing=12, css_classes=["rz-row"], margin_start=22, margin_end=22)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER, hexpand=True)
    row.title = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["rz-row-text"])
    texts.append(row.title)
    row.sub = Gtk.Label(label=sub, xalign=0, wrap=True, css_classes=["rz-row-sub"], visible=bool(sub))
    texts.append(row.sub)
    row.append(texts)
    if control is not None:
        control.set_valign(Gtk.Align.CENTER)
        row.append(control)
    return row


def chip(label: str, danger: bool = False, **kwargs) -> Gtk.Button:
    return Gtk.Button(label=label, css_classes=["rz-chip"] + (["danger"] if danger else []),
                      valign=Gtk.Align.CENTER, **kwargs)


def status(title: str, text: str = "", spinner: bool = False) -> Gtk.Box:
    """A page with nothing on it but a few words: looking, nothing found, not available."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER,
                  halign=Gtk.Align.CENTER, vexpand=True, margin_start=28, margin_end=28, margin_top=28,
                  margin_bottom=28)
    if spinner:
        box.append(Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER, margin_bottom=6))
    box.title = Gtk.Label(label=title, wrap=True, justify=Gtk.Justification.CENTER,
                          css_classes=["rz-welcome-title", "rz-display"])
    box.append(box.title)
    box.text = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=46,
                         css_classes=["rz-dim"], visible=bool(text))
    box.append(box.text)
    return box


# ---------------------------------------------------------------------------
# the column on the right


def hero(icon_name: str, title: str, sub: str, icon_size: int = 48) -> Gtk.Box:
    """The top of the column: the device's icon on a soft square, its name and a line under it beside it.
    Nothing in here expands, so the column's spare height stays below."""
    box = Gtk.Box(spacing=16, valign=Gtk.Align.START)
    side = icon_size + 32
    tile = Gtk.Box(css_classes=["rz-hero"], halign=Gtk.Align.START, valign=Gtk.Align.CENTER,
                   width_request=side, height_request=side)
    tile.append(Gtk.Image(icon_name=icon_name, pixel_size=icon_size, halign=Gtk.Align.CENTER,
                          valign=Gtk.Align.CENTER, hexpand=True))
    box.append(tile)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
    box.title = Gtk.Label(label=title, xalign=0, wrap=True, lines=3, ellipsize=Pango.EllipsizeMode.END,
                          wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["rz-stage-title", "rz-display"])
    box.sub = Gtk.Label(label=sub, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                        css_classes=["rz-stage-sub"])
    texts.append(box.title)
    texts.append(box.sub)
    box.append(texts)
    return box


def stage_section(text: str) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, css_classes=["rz-stage-section"])


class Stats(Gtk.Grid):
    """Figures two to a line: a pale caption over a bold value."""

    def __init__(self, **kwargs):
        super().__init__(column_spacing=16, row_spacing=12, column_homogeneous=True, **kwargs)
        self._labels = []

    def set(self, pairs):
        if [cap for cap, _v in pairs] != [cap for cap, _l in self._labels]:
            clear(self)
            self._labels = []
            for i, (cap, _v) in enumerate(pairs):
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                box.append(Gtk.Label(label=cap, xalign=0, css_classes=["rz-cap"]))
                value = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["rz-stat"])
                box.append(value)
                self.attach(box, i % 2, i // 2, 1, 1)
                self._labels.append((cap, value))
        for (_cap, label), (_c, value) in zip(self._labels, pairs):
            label.set_label(value)
        self.set_visible(bool(pairs))


class Details(Gtk.Box):
    """Facts as lines: a pale name, and its value on the right (selectable, wrapped when long)."""

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)
        self._rows = []

    def set(self, pairs):
        if [k for k, _v in pairs] != [k for k, _l in self._rows]:
            clear(self)
            self._rows = []
            for key, _v in pairs:
                line = Gtk.Box(spacing=12, css_classes=["rz-detail"])
                line.append(Gtk.Label(label=key, xalign=0, valign=Gtk.Align.START, css_classes=["rz-key"]))
                value = Gtk.Label(xalign=1, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                  selectable=True, justify=Gtk.Justification.RIGHT, max_width_chars=30)
                line.append(value)
                self.append(line)
                self._rows.append((key, value))
        for (_key, label), (_k, value) in zip(self._rows, pairs):
            if label.get_label() != value:
                label.set_label(value)
