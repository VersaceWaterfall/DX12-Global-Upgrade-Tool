"""
ui_kit.py  —  theme, scaling and small widgets shared by the interface.

Two rules from earlier versions that still hold:

  * ONE RULER. Every size goes through Scale.px(), fonts included. font()
    returns NEGATIVE sizes, which Tk reads as pixels. Positive sizes are
    points, which Tk multiplies by the OS DPI a second time — that is what
    made 225%+ displays look broken. Never use a positive font size.

  * FIT CAP. A scale factor the screen cannot hold breaks the layout, so the
    factor is capped by what fits.
"""

from __future__ import annotations

import os
import tkinter as tk

# ═════════════════════════════════════════════════════════════════════════════
#  PALETTE   — near-black, blood red, amber. The VERSACE WATERFALL look.
# ═════════════════════════════════════════════════════════════════════════════
BG = "#020104"
BG2 = "#06030A"
BG3 = "#0C0610"
BG4 = "#120A18"
PANEL = "#08040C"
INK = "#050003"

RED = "#EE0000"
RED2 = "#BB0000"
RED_BRIGHT = "#FF2222"
RED_DIM = "#3A0000"
RED_GLOW = "#FF5555"
BLOOD = "#770000"

AMBER = "#FF9900"
AMBER_DIM = "#7A4000"
AMBER_GLOW = "#FFBB33"

GREEN = "#00FF44"
GREEN_DIM = "#003A10"
GREEN_GLOW = "#44FF88"

BLUE = "#0099FF"
BLUE2 = "#005599"
BLUE_DIM = "#001833"
BLUE_BRIGHT = "#44BBFF"

MAGENTA = "#FF66FF"
MAGENTA_DIM = "#2A0A2A"

STEEL = "#88AACC"
STEEL_DIM = "#0C1420"

WHITE = "#FFFFFF"
TEXT = "#F0E8FF"
TEXT_DIM = "#8A8092"
TEXT_FAINT = "#3A3040"

BORDER = "#2A0A0A"
BORDER2 = "#550A0A"
BORDER3 = "#770000"


# ═════════════════════════════════════════════════════════════════════════════
#  SCALE
# ═════════════════════════════════════════════════════════════════════════════
class Scale:
    """The OS scale factor, applied to pixels — and capped by what fits.

    Override order: explicit `override` (the in-app setting) > VW_SCALE
    environment variable > what Windows reports.
    """
    _factor = 1.0
    _dpi = 96
    requested = 1.0

    # logical pixels the layout needs to stay usable
    MIN_W, MIN_H = 1040, 700

    @classmethod
    def init(cls, root, override=None):
        try:
            cls._dpi = root.winfo_fpixels("1i")
        except tk.TclError:
            cls._dpi = 96
        factor = cls._dpi / 96.0
        env = os.environ.get("VW_SCALE", "").strip()
        for candidate in (env, override):
            if candidate:
                try:
                    factor = float(candidate)
                except (TypeError, ValueError):
                    pass
        cls.requested = factor
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            factor = min(factor, sh / cls.MIN_H, sw / cls.MIN_W)
        except tk.TclError:
            pass
        cls._factor = max(0.75, min(3.0, factor))

    @classmethod
    def px(cls, base):
        return max(1, int(round(base * cls._factor)))


def font(size, bold=False, family="Courier New"):
    """Pixel-sized font. `size` is in legacy points at 96 DPI (9 ~ 12 px)."""
    return (family, -max(8, Scale.px(round(size * 4 / 3))),
            "bold" if bold else "normal")


# ═════════════════════════════════════════════════════════════════════════════
#  BUTTONS
# ═════════════════════════════════════════════════════════════════════════════
BTN = {
    "primary": dict(bg="#003312", fg=GREEN, hbg=GREEN, hfg="#000000", bd=GREEN_DIM),
    "amber":   dict(bg="#1C0A00", fg=AMBER, hbg=AMBER, hfg="#000000", bd=AMBER_DIM),
    "danger":  dict(bg=RED_DIM, fg=RED_GLOW, hbg=RED, hfg=WHITE, bd=RED2),
    "ghost":   dict(bg=BG4, fg=TEXT_DIM, hbg=BORDER2, hfg=TEXT, bd=BORDER),
    "blue":    dict(bg=BLUE_DIM, fg=BLUE_BRIGHT, hbg=BLUE_BRIGHT, hfg="#000000", bd=BLUE2),
    "magenta": dict(bg=MAGENTA_DIM, fg=MAGENTA, hbg=MAGENTA, hfg="#000000", bd="#551155"),
    "off":     dict(bg=BG3, fg=TEXT_FAINT, hbg=BG3, hfg=TEXT_FAINT, bd=BORDER),
}


def button(parent, text, command=None, kind="ghost", size=8, padx=10, pady=4,
           bold=True):
    """Flat themed button with hover. Use restyle() / set_enabled() later."""
    st = BTN[kind]
    b = tk.Button(parent, text=text, command=command, font=font(size, bold),
                  bg=st["bg"], fg=st["fg"], activebackground=st["hbg"],
                  activeforeground=st["hfg"], disabledforeground=TEXT_FAINT,
                  relief="flat", bd=0, padx=Scale.px(padx), pady=Scale.px(pady),
                  cursor="hand2", highlightbackground=st["bd"],
                  highlightthickness=Scale.px(1), takefocus=0)
    b._kind = kind
    b._on = True

    def enter(_e):
        if b._on:
            s = BTN[b._kind]
            b.config(bg=s["hbg"], fg=s["hfg"])

    def leave(_e):
        s = BTN[b._kind if b._on else "off"]
        b.config(bg=s["bg"], fg=s["fg"])

    b.bind("<Enter>", enter)
    b.bind("<Leave>", leave)
    return b


def restyle(b, kind=None, text=None):
    if kind is not None:
        b._kind = kind
    s = BTN[b._kind if b._on else "off"]
    b.config(bg=s["bg"], fg=s["fg"], activebackground=s["hbg"],
             activeforeground=s["hfg"], highlightbackground=s["bd"])
    if text is not None:
        b.config(text=text)


def set_enabled(b, on):
    b._on = bool(on)
    b.config(state="normal" if on else "disabled",
             cursor="hand2" if on else "arrow")
    restyle(b)


def hline(parent, color=BORDER2, height=1):
    return tk.Frame(parent, bg=color, height=Scale.px(height))


# ═════════════════════════════════════════════════════════════════════════════
#  DIALOGS   (themed; module-level so tests can replace them)
# ═════════════════════════════════════════════════════════════════════════════
TONES = {"amber": AMBER, "red": RED_BRIGHT, "green": GREEN, "blue": BLUE_BRIGHT,
         "magenta": MAGENTA}


class Modal(tk.Toplevel):
    """A small themed dialog that blocks its parent until answered."""

    def __init__(self, parent, title, tone="amber", width=520):
        super().__init__(parent)
        self.result = None
        self.withdraw()
        self.title(title)
        self.configure(bg=BG)
        self.transient(parent)
        self.resizable(False, False)
        # NOTE: not `_w` — tkinter stores the widget's Tcl path there
        self._width_px = Scale.px(width)
        accent = TONES.get(tone, AMBER)
        tk.Frame(self, bg=accent, height=Scale.px(3)).pack(fill="x")
        tk.Label(self, text=title.upper(), font=font(11, True), fg=accent, bg=BG,
                 anchor="w").pack(fill="x", padx=Scale.px(18),
                                  pady=(Scale.px(14), Scale.px(4)))
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, padx=Scale.px(18))
        self.bar = tk.Frame(self, bg=BG)
        self.bar.pack(fill="x", padx=Scale.px(18), pady=Scale.px(14))
        self.bind("<Escape>", lambda e: self.finish(None))
        self.protocol("WM_DELETE_WINDOW", lambda: self.finish(None))

    def text(self, message, color=TEXT, size=9, pady=4):
        tk.Label(self.body, text=message, font=font(size), fg=color, bg=BG,
                 justify="left", anchor="w",
                 wraplength=self._width_px - Scale.px(36)).pack(
            fill="x", pady=Scale.px(pady))

    def finish(self, value):
        self.result = value
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def run(self):
        self.update_idletasks()
        p = self.master
        w = max(self._width_px, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        try:
            x = p.winfo_rootx() + (p.winfo_width() - w) // 2
            y = p.winfo_rooty() + (p.winfo_height() - h) // 3
        except tk.TclError:
            x = y = 100
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_force()
        self.wait_window()
        return self.result


def confirm(parent, title, message, ok="CONTINUE", cancel="CANCEL",
            tone="amber", detail=None, ok_kind="primary"):
    m = Modal(parent, title, tone)
    m.text(message)
    if detail:
        m.text(detail, TEXT_DIM, 8)
    button(m.bar, f"  {ok}  ", lambda: m.finish(True), ok_kind, 9).pack(side="right")
    button(m.bar, f"  {cancel}  ", lambda: m.finish(False), "ghost", 9).pack(
        side="right", padx=Scale.px(8))
    m.bind("<Return>", lambda e: m.finish(True))
    return bool(m.run())


def inform(parent, title, message, tone="green", detail=None):
    m = Modal(parent, title, tone)
    m.text(message)
    if detail:
        m.text(detail, TEXT_DIM, 8)
    button(m.bar, "  OK  ", lambda: m.finish(True), "ghost", 9).pack(side="right")
    m.bind("<Return>", lambda e: m.finish(True))
    m.run()
