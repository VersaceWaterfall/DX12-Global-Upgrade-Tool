"""
DX12 Upgrade Tool v3  —  VERSACE WATERFALL

The window. Everything that decides or changes anything lives elsewhere:

    agility.py     what the Windows D3D12 loader will do with each game
    sdk_store.py   the local library of SDK builds (range-fetched from NuGet)
    engine.py      plans and performs changes, under one invariant
    game_library   launcher discovery + icons
    cover_art      box art + game/software classification
    updater.py     the tool updating itself from its GitHub releases
    ui_kit         theme, scaling, buttons, dialogs

WORKFLOW (the point of the v3 redesign): open the app and it has already read
your launchers and judged every game. One button applies everything safe.
Click a game to see, in plain language, what it asks for and what will happen.

LAYOUT: fixed chrome around ONE scrolling surface (the game grid).
    top bar      title, Windows / feed read-outs, RESCAN, MENU
    filter bar   search, status chips, kind chips, grid/list
    body         game grid (scrolls)  |  inspector (fixed, right)
    action bar   summary, the one big button, restore, log
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog

# Per-monitor DPI awareness must be set before Tk creates its first window.
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

import agility
import cover_art
import engine as engine_mod
import game_library as glib
import sdk_store
import ui_kit as ui
import updater
from agility import (ST_BROKEN, ST_CURRENT, ST_FORCED, ST_NOSDK, ST_TIDY,
                     ST_UNKNOWN, ST_UPDATE, ST_WINDOWS)
from ui_kit import Scale, font

APP_VERSION = "3.1.1"
SETTINGS_PATH = os.path.join(sdk_store.STORE_DIR, "settings.json")
LOG_DIR = os.path.join(sdk_store.STORE_DIR, "logs")
MAX_LOG_LINES = 2000

DEEP_SKIP = frozenset({
    "$recycle.bin", "system volume information", "windows", "recovery",
    "perflogs", "node_modules", ".git", "__pycache__", "winsxs", "servicing",
    "microsoft.net", "users", "programdata", "$windows.~bt", "$windows.~ws",
})


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# ═════════════════════════════════════════════════════════════════════════════
#  SETTINGS
# ═════════════════════════════════════════════════════════════════════════════
class Settings(dict):
    DEFAULTS = {
        "view": "grid",            # grid | list
        "kind": "games",           # games | software | all
        "status": "all",           # all | action | ok | nosdk
        "force_enabled": False,    # experimental cross-version upgrades
        "force_target": "preview", # preview | stable | an exact version
                                   # (preview first: the owner's standing preference)
        "scale": None,             # None = follow Windows
        "geometry": None,
        "extra_roots": [],         # installs found by deep / folder scans
        "log_open": False,
        "check_updates": True,     # ask GitHub at start-up for a newer version
    }

    def __init__(self, path=SETTINGS_PATH):
        super().__init__(self.DEFAULTS)
        self["extra_roots"] = []
        self.path = path
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                for k in self.DEFAULTS:
                    if k in d:
                        self[k] = d[k]
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(self), f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass


# ═════════════════════════════════════════════════════════════════════════════
#  MODEL
# ═════════════════════════════════════════════════════════════════════════════
class Entry:
    """One install shown in the grid."""

    __slots__ = ("key", "name", "root", "launcher", "game", "ga", "cls",
                 "appid", "icon_b64", "cover_b64", "cover_dim_b64",
                 "selected", "plan", "busy")

    def __init__(self, root, name, launcher, game, ga):
        self.root = os.path.normpath(root)
        self.key = os.path.normcase(self.root)
        self.name = name
        self.launcher = launcher
        self.game = game
        self.ga = ga
        self.cls = None            # "game" | "software" | None (unknown)
        self.appid = None
        self.icon_b64 = None
        self.cover_b64 = None
        self.cover_dim_b64 = None
        self.selected = False
        self.plan = []             # engine Actions under the current mode
        self.busy = False


# what a card shows: colour, strip background, sort rank
VS = {
    "broken":    (ui.RED_BRIGHT, "#3A0000", 0),
    "update":    (ui.AMBER, "#2A1600", 1),
    "force":     (ui.MAGENTA, ui.MAGENTA_DIM, 2),
    "tidy":      (ui.AMBER_GLOW, "#1C1000", 3),
    "unknown":   (ui.TEXT, "#1A1420", 4),
    "protected": (ui.STEEL, ui.STEEL_DIM, 5),
    "forced":    (ui.MAGENTA, ui.MAGENTA_DIM, 6),
    "current":   (ui.GREEN, "#002A0E", 7),
    "windows":   (ui.BLUE_BRIGHT, "#001828", 8),
    "nosdk":     (ui.TEXT_FAINT, "#0A060C", 9),
    "busy":      (ui.WHITE, "#202028", -1),
}

LAUNCHER_CHIP = {"Steam": "STEAM", "Epic": "EPIC", "GOG": "GOG",
                 "Ubisoft": "UBI", "EA": "EA", "Battle.net": "BNET",
                 "Riot": "RIOT", "Xbox": "XBOX", "Installed": "PC",
                 "Folder": "DIR", "Scan": "SCAN"}

KIND_VERB = {"repair": "Repairing", "update": "Updating", "tidy": "Cleaning up",
             "reset": "Restoring", "force": "Forcing"}


def view_state(e):
    """The analysis verdict, refined by what the tool intends to do."""
    if e.busy:
        return "busy"
    if any(a.kind == "force" for a in e.plan):
        return "force"
    st = e.ga.state
    if e.ga.protected and st in (ST_UPDATE, ST_TIDY) and not e.plan:
        return "protected"
    return st


def needs_attention(e):
    return bool(e.plan) or e.ga.state in (ST_BROKEN, ST_UNKNOWN)


# ═════════════════════════════════════════════════════════════════════════════
#  APP
# ═════════════════════════════════════════════════════════════════════════════
class App(tk.Tk):
    def __init__(self):
        self.settings = Settings()
        super().__init__()
        Scale.init(self, self.settings.get("scale"))
        self.title("DX12 Upgrade Tool  //  VERSACE WATERFALL")
        self.configure(bg=ui.BG)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        ww = min(sw - Scale.px(16), max(Scale.px(1180), int(sw * 0.62)))
        wh = min(sh - Scale.px(70), int(sh * 0.86))
        self.geometry(f"{ww}x{wh}+{(sw - ww) // 2}+{max(0, (sh - wh) // 2 - Scale.px(16))}")
        geo = self.settings.get("geometry")
        if isinstance(geo, str) and self._geometry_fits(geo, sw, sh):
            self.geometry(geo)
        self.minsize(min(Scale.px(980), sw - 40), min(Scale.px(600), sh - 80))
        try:
            ico = resource_path("medusa.ico")
            if os.path.exists(ico):
                self.iconbitmap(default=ico)
        except (tk.TclError, OSError):
            pass
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # ── state ──────────────────────────────────────────────────────────
        self._alive = True
        self.entries = {}                # key -> Entry
        self.focus_key = None
        self.scanning = False
        self.running = False
        self._scan_gen = 0
        self._cards = {}                 # key -> card canvas
        self._img_cache = {}             # (key, variant) -> (b64 id, PhotoImage)
        self._cols = 0
        self._search = tk.StringVar(value="")
        self._search_job = None
        self._log_lines = 0
        self._exec_total = 0
        self._exec_index = 0
        self._progress = 0.0
        self._last_summary = ""
        self._hint = ""
        self._online = None              # None unknown / True / False
        self._update = None              # updater.Release, once a newer one is known
        self._updating = False           # the tool is replacing itself
        self._glitch_next = 0.0
        self._glitch_frames = 0
        self.card_w = Scale.px(150)
        self.card_h = Scale.px(225)

        self.store = sdk_store.SdkStore()
        self.engine = engine_mod.Engine(self.store, log=self._engine_log)
        self.meta = cover_art.SteamMeta()
        self.icons = glib.IconExtractor()

        self._build_ui()
        self.bind_all("<MouseWheel>", self._on_wheel, add="+")
        self.bind_all("<F5>", lambda e: self.scan_library())
        self.bind_all("<Control-f>", lambda e: self.search_entry.focus_set())
        self.bind_all("<Escape>", lambda e: self._on_escape(e))

        self._animate_title()
        self._animate_beam()
        self._pulse_cards()
        self.after(60, self._startup)

    @staticmethod
    def _geometry_fits(geo, sw, sh):
        try:
            size, x, y = geo.replace("-", "+-").split("+", 2)
            w, h = (int(v) for v in size.split("x"))
            x, y = int(x), int(y)
            return 600 <= w <= sw and 400 <= h <= sh and -50 <= x < sw - 200 \
                and -50 <= y < sh - 200
        except (ValueError, AttributeError):
            return False

    # ══════════════════════════════════════════════════════════════════════
    #  LAYOUT
    # ══════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        px = Scale.px
        tk.Frame(self, bg=ui.RED, height=px(2)).pack(fill="x")
        self._build_topbar()
        self.beam = tk.Canvas(self, height=px(3), bg=ui.BG, highlightthickness=0)
        self.beam.pack(fill="x")
        self._build_filterbar()
        # bottom chrome is packed before the body so it claims its space first;
        # the body (and inside it, the grid) flexes into what remains
        self._build_actionbar()
        self._build_log()
        self._build_body()
        self._refresh_readouts()
        self._refresh_chips()
        self._refresh_actionbar()
        self._refresh_inspector()

    # ── top bar ─────────────────────────────────────────────────────────────
    def _build_topbar(self):
        px = Scale.px
        top = tk.Frame(self, bg=ui.BG2)
        top.pack(fill="x")
        left = tk.Frame(top, bg=ui.BG2)
        left.pack(side="left", padx=px(14), pady=(px(8), px(7)))
        self._title_text = "DX12  UPGRADE  TOOL"
        self.title_canvas = tk.Canvas(left, width=px(340), height=px(28),
                                      bg=ui.BG2, highlightthickness=0)
        self.title_canvas.pack(anchor="w")
        tf, cy = font(17, True), px(14)
        self._title_items = (
            self.title_canvas.create_text(px(2) - px(2), cy, text=self._title_text,
                                          font=tf, fill="#00293F", anchor="w"),
            self.title_canvas.create_text(px(2) + px(2), cy + 1, text=self._title_text,
                                          font=tf, fill="#4A0000", anchor="w"),
            self.title_canvas.create_text(px(2), cy, text=self._title_text,
                                          font=tf, fill=ui.RED_BRIGHT, anchor="w"),
        )
        tk.Label(left, text=f"V E R S A C E   W A T E R F A L L   ·   v{APP_VERSION}",
                 font=font(6, True), fg=ui.RED2, bg=ui.BG2).pack(anchor="w")

        right = tk.Frame(top, bg=ui.BG2)
        right.pack(side="right", padx=px(12))
        self.menu_btn = ui.button(right, " ☰ MENU ", self._open_menu, "ghost", 8)
        self.menu_btn.pack(side="right")
        self.rescan_btn = ui.button(right, " ↻ RESCAN ", self.scan_library, "ghost", 8)
        self.rescan_btn.pack(side="right", padx=px(6))
        # packed only once a newer version of the tool is known (_update_checked)
        self.update_btn = ui.button(right, "", self._update_dialog, "amber", 8)

        ro = tk.Frame(top, bg=ui.BG2)
        ro.pack(side="right", padx=px(14))
        self.ro_windows = self._readout(ro, "WINDOWS DX12")
        self.ro_feed = self._readout(ro, "LATEST SDK")

    def _readout(self, parent, label):
        f = tk.Frame(parent, bg=ui.BG2)
        f.pack(side="left", padx=Scale.px(10))
        tk.Label(f, text=label, font=font(6, True), fg=ui.TEXT_DIM,
                 bg=ui.BG2).pack(anchor="e")
        v = tk.Label(f, text="…", font=font(9, True), fg=ui.TEXT, bg=ui.BG2)
        v.pack(anchor="e")
        return v

    # ── filter bar ──────────────────────────────────────────────────────────
    def _build_filterbar(self):
        px = Scale.px
        fb = tk.Frame(self, bg=ui.BG)
        fb.pack(fill="x", padx=px(14), pady=(px(8), px(6)))
        tk.Label(fb, text="⌕", font=font(11, True), fg=ui.RED_GLOW,
                 bg=ui.BG).pack(side="left")
        self.search_entry = tk.Entry(
            fb, textvariable=self._search, font=font(9), bg="#0A0005",
            fg=ui.TEXT, insertbackground=ui.RED_GLOW, relief="flat",
            highlightbackground=ui.RED_DIM, highlightcolor=ui.RED2,
            highlightthickness=px(1), bd=px(4), width=22)
        self.search_entry.pack(side="left", padx=(px(4), px(12)), ipady=px(2))
        self._search.trace_add("write", lambda *a: self._on_search())

        self.status_chips = {}
        for mode, label in (("all", "ALL"), ("action", "NEEDS ACTION"),
                            ("ok", "HEALTHY"), ("nosdk", "NO SDK")):
            b = ui.button(fb, f" {label} ", lambda m=mode: self._set_status(m),
                          "ghost", 7, padx=7, pady=3)
            b.pack(side="left", padx=px(2))
            self.status_chips[mode] = (b, label)

        self.view_btn = ui.button(fb, " ☰ LIST ", self._toggle_view, "ghost", 7,
                                  padx=7, pady=3)
        self.view_btn.pack(side="right")
        self.kind_chips = {}
        for mode, label in (("all", "ALL"), ("software", "SOFTWARE"),
                            ("games", "GAMES")):
            b = ui.button(fb, f" {label} ", lambda m=mode: self._set_kind(m),
                          "ghost", 7, padx=6, pady=3)
            b.pack(side="right", padx=px(2))
            self.kind_chips[mode] = (b, label)
        tk.Label(fb, text="SHOW", font=font(6, True), fg=ui.TEXT_FAINT,
                 bg=ui.BG).pack(side="right", padx=px(6))

    # ── body: grid + inspector ──────────────────────────────────────────────
    def _build_body(self):
        px = Scale.px
        body = tk.Frame(self, bg=ui.BG)
        self.body = body
        self.inspector = tk.Frame(body, bg=ui.PANEL, width=px(344),
                                  highlightbackground=ui.BORDER2,
                                  highlightthickness=px(1))
        self.inspector.pack(side="right", fill="y", padx=(px(8), px(14)))
        self.inspector.pack_propagate(False)

        wrap = tk.Frame(body, bg=ui.INK, highlightbackground=ui.BORDER2,
                        highlightthickness=px(1))
        wrap.pack(side="left", fill="both", expand=True, padx=(px(14), 0))
        self.grid_canvas = tk.Canvas(wrap, bg=ui.INK, highlightthickness=0,
                                     bd=0, height=px(200))
        self.grid_canvas.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self.grid_canvas.yview,
                          bg=ui.BG3, troughcolor=ui.BG, activebackground=ui.RED2,
                          width=px(10))
        sb.pack(side="right", fill="y")
        self.grid_canvas.configure(yscrollcommand=sb.set)
        self.grid_frame = tk.Frame(self.grid_canvas, bg=ui.INK)
        self._grid_win = self.grid_canvas.create_window(0, 0, window=self.grid_frame,
                                                        anchor="nw")
        self.grid_frame.bind("<Configure>", lambda e: self.grid_canvas.configure(
            scrollregion=self.grid_canvas.bbox("all")))
        self.grid_canvas.bind("<Configure>", self._on_grid_resize)
        body.pack(fill="both", expand=True, pady=(0, px(8)))

    # ── action bar ──────────────────────────────────────────────────────────
    def _build_actionbar(self):
        px = Scale.px
        tk.Frame(self, bg=ui.RED, height=px(2)).pack(fill="x", side="bottom")
        bar = tk.Frame(self, bg=ui.BG2)
        bar.pack(fill="x", side="bottom")
        self.progress = tk.Canvas(bar, height=px(4), bg=ui.BG2, highlightthickness=0)
        self.progress.pack(fill="x")
        inner = tk.Frame(bar, bg=ui.BG2)
        inner.pack(fill="x", padx=px(14), pady=px(9))

        self.go_btn = ui.button(inner, "  …  ", self.run_bulk, "primary", 12,
                                padx=22, pady=9)
        self.go_btn.pack(side="right")
        self.restore_btn = ui.button(inner, " ⟲ RESTORE ORIGINALS ",
                                     self.run_restore_all, "blue", 8, pady=6)
        self.restore_btn.pack(side="right", padx=px(8))
        self.log_btn = ui.button(inner, " LOG ▴ ", self._toggle_log, "ghost", 8, pady=6)
        self.log_btn.pack(side="right")

        left = tk.Frame(inner, bg=ui.BG2)
        left.pack(side="left", fill="x", expand=True)
        row = tk.Frame(left, bg=ui.BG2)
        row.pack(fill="x")
        self.sum_label = tk.Label(row, text="", font=font(10, True), fg=ui.TEXT,
                                  bg=ui.BG2, anchor="w")
        self.sum_label.pack(side="left")
        self.sel_all_btn = ui.button(row, " ALL ", lambda: self._select_all(True),
                                     "ghost", 6, padx=4, pady=1)
        self.sel_none_btn = ui.button(row, " NONE ", lambda: self._select_all(False),
                                      "ghost", 6, padx=4, pady=1)
        self.sel_all_btn.pack(side="left", padx=(px(12), px(2)))
        self.sel_none_btn.pack(side="left")
        self.hint_label = tk.Label(left, text="", font=font(8), fg=ui.TEXT_DIM,
                                   bg=ui.BG2, anchor="w")
        self.hint_label.pack(fill="x", pady=(px(2), 0))

    # ── log drawer ──────────────────────────────────────────────────────────
    def _build_log(self):
        px = Scale.px
        self.log_frame = tk.Frame(self, bg=ui.BG3, highlightbackground=ui.BORDER2,
                                  highlightthickness=px(1))
        self.log_text = tk.Text(self.log_frame, height=9, bg=ui.INK, fg="#9A8AA0",
                                font=font(8), relief="flat", wrap="word",
                                bd=px(6), insertbackground=ui.RED,
                                selectbackground=ui.RED_DIM)
        self.log_text.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(self.log_frame, command=self.log_text.yview, bg=ui.BG3,
                          troughcolor=ui.BG, activebackground=ui.RED2, width=px(10))
        sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=sb.set)
        for tag, fg in (("ok", ui.GREEN), ("warn", ui.AMBER), ("err", ui.RED_BRIGHT),
                        ("dim", "#6A5A70"), ("head", ui.TEXT)):
            self.log_text.tag_config(tag, foreground=fg)
        self._log_open = False
        if self.settings.get("log_open"):
            self.after(10, self._toggle_log)

    def _toggle_log(self):
        px = Scale.px
        self._log_open = not self._log_open
        if self._log_open:
            self.log_frame.pack(side="bottom", fill="x", padx=px(14),
                                pady=(0, px(6)), before=self.body)
            self.log_btn.config(text=" LOG ▾ ")
            self.log_text.see("end")
        else:
            self.log_frame.pack_forget()
            self.log_btn.config(text=" LOG ▴ ")
        self.settings["log_open"] = self._log_open

    # ══════════════════════════════════════════════════════════════════════
    #  THREAD / LOOP HELPERS
    # ══════════════════════════════════════════════════════════════════════
    def _ui(self, fn):
        """Run fn on the Tk thread. Safe from workers and after close."""
        if not self._alive:
            return
        try:
            self.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def _loop(self, delay, fn):
        if not self._alive:
            return
        try:
            self.after(delay, fn)
        except (tk.TclError, RuntimeError):
            pass

    def log(self, msg, tag="dim"):
        line = f"[{time.strftime('%H:%M:%S')}]  {msg}"
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(os.path.join(LOG_DIR, time.strftime("dx12-%Y%m%d.log")),
                      "a", encoding="utf-8") as f:
                f.write(f"{tag:<5}{line}\n")
        except OSError:
            pass
        if not self._alive:
            return
        try:
            self.log_text.insert("end", line + "\n", tag)
            self._log_lines += 1
            if self._log_lines > MAX_LOG_LINES:
                drop = self._log_lines - MAX_LOG_LINES + 200
                self.log_text.delete("1.0", f"{drop + 1}.0")
                self._log_lines -= drop
            self.log_text.see("end")
        except tk.TclError:
            pass

    def _engine_log(self, msg, tag="dim"):
        self._ui(lambda: self.log(msg, tag))

    def _status(self, text):
        """Transient progress text from a worker thread."""
        def apply():
            self._hint = text
            self.hint_label.config(text=text, fg=ui.AMBER)
        self._ui(apply)

    def _on_wheel(self, event):
        """One scroll surface: the wheel moves the grid from anywhere in the
        window. Text and list boxes scroll themselves; other windows too."""
        w = event.widget
        try:
            if isinstance(w, (tk.Text, tk.Listbox)) or w.winfo_toplevel() is not self:
                return
        except (AttributeError, tk.TclError):
            return
        try:
            self.grid_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except tk.TclError:
            pass

    def _on_escape(self, event):
        try:
            if event.widget.winfo_toplevel() is not self:
                return
        except (AttributeError, tk.TclError):
            return
        if self._search.get():
            self._search.set("")
        elif self.focus_key:
            self._focus(None)

    # ══════════════════════════════════════════════════════════════════════
    #  ANIMATION   (three loops; all stop when the window closes)
    # ══════════════════════════════════════════════════════════════════════
    def _animate_title(self):
        """Chromatic-aberration title with an occasional glitch burst."""
        if not self._alive:
            return
        try:
            px = Scale.px
            t = time.time()
            c = self.title_canvas
            b, r2, m = self._title_items
            p = (math.sin(t * 1.4) + 1) / 2
            c.itemconfig(m, fill=f"#{int(0xCC + p * 0x33):02X}{int(p * 0x11):02X}00")
            if t >= self._glitch_next:
                self._glitch_frames = random.randint(2, 4)
                self._glitch_next = t + random.uniform(3.0, 9.0)
            x0, cy = px(2), px(14)
            if self._glitch_frames > 0:
                self._glitch_frames -= 1
                j = px(4)
                c.coords(b, x0 - px(2) + random.randint(-j, j), cy + random.randint(-2, 2))
                c.coords(r2, x0 + px(2) + random.randint(-j, j), cy + 1 + random.randint(-2, 2))
                txt = list(self._title_text)
                for _ in range(random.randint(1, 2)):
                    i = random.randrange(len(txt))
                    if txt[i] != " ":
                        txt[i] = random.choice("▓▒░╳#/")
                for it in (b, r2, m):
                    c.itemconfig(it, text="".join(txt))
            else:
                c.coords(b, x0 - px(2), cy)
                c.coords(r2, x0 + px(2), cy + 1)
                for it in (b, r2, m):
                    c.itemconfig(it, text=self._title_text)
            self._loop(60, self._animate_title)
        except tk.TclError:
            self._loop(300, self._animate_title)

    def _animate_beam(self):
        """A red scan beam under the top bar; turns into the busy indicator."""
        if not self._alive:
            return
        try:
            c = self.beam
            c.delete("all")
            w, h = c.winfo_width() or 900, c.winfo_height() or 3
            t = time.time()
            busy = self.scanning or self.running
            speed = 520 if busy else 150
            span = Scale.px(220 if busy else 140)
            x = (t * speed) % (w + span) - span
            col = ui.AMBER if busy else ui.RED
            steps = 7
            for i in range(steps):
                a = 1.0 - i / steps
                seg = span / steps
                r, g = (int(a * 0xFF), int(a * 0x99)) if busy else (int(a * 0xEE), 0)
                c.create_rectangle(x + span - (i + 1) * seg, 0, x + span - i * seg, h,
                                   fill=f"#{r:02X}{g:02X}00", outline="")
            del col
            self._loop(40 if busy else 70, self._animate_beam)
        except tk.TclError:
            self._loop(300, self._animate_beam)

    def _pulse_cards(self):
        """Selected cards breathe."""
        if not self._alive:
            return
        try:
            if self.settings["view"] == "grid" and self._cards and not self.running:
                p = (math.sin(time.time() * 2.6) + 1) / 2
                for key, cv in list(self._cards.items()):
                    e = self.entries.get(key)
                    if not e or not e.plan or not e.selected:
                        continue
                    if not cv.winfo_exists():
                        continue
                    base = VS[view_state(e)][0]
                    cv.itemconfig("ring", outline=self._shade(base, 0.55 + 0.45 * p))
            self._loop(90, self._pulse_cards)
        except tk.TclError:
            self._loop(300, self._pulse_cards)

    @staticmethod
    def _shade(color, k):
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        return f"#{int(r * k):02X}{int(g * k):02X}{int(b * k):02X}"

    # ══════════════════════════════════════════════════════════════════════
    #  STARTUP + VERSION FEED
    # ══════════════════════════════════════════════════════════════════════
    def _startup(self):
        self.log(f"DX12 Upgrade Tool v{APP_VERSION}  ·  VERSACE WATERFALL", "head")
        w = self.engine.inbox
        self.log(f"Windows' built-in DirectX 12 runtime is SDK {w}. Games that ask "
                 f"for {w} or older run on it; newer ones must carry an exact match.",
                 "dim")
        self.log(f"Display scale {Scale._factor:.2f}x "
                 f"(requested {Scale.requested:.2f}x)", "dim")
        threading.Thread(target=self._refresh_feed, daemon=True).start()
        threading.Thread(target=self._update_housekeeping, daemon=True).start()
        self.scan_library()

    # ── the tool updating itself (never silent — the rules are in updater.py) ─
    def _update_housekeeping(self):
        """Worker, at start-up: tidy up after an update, then look for one."""
        try:
            if getattr(sys, "frozen", False) and updater.cleanup(sys.executable):
                self._ui(self._just_updated)
        except Exception:
            pass
        if self.settings.get("check_updates", True):
            self._check_update()

    def _just_updated(self):
        self._last_summary = f"✓ Updated — this is now v{APP_VERSION}"
        self.log(self._last_summary, "ok")
        self._refresh_actionbar()

    def _check_update(self, announce=False):
        """Worker. `announce` = the user asked, so say what was found."""
        try:
            rel, err = updater.check(APP_VERSION), None
        except updater.UpdateError as e:
            rel, err = None, str(e)
        except Exception as e:                     # an update check must never matter
            rel, err = None, str(e) or type(e).__name__
        self._ui(lambda: self._update_checked(rel, err, announce))

    def _update_checked(self, rel, err, announce):
        if announce:
            self._hint = ""
            self._refresh_actionbar()
        if err:
            self.log(f"Could not look for a newer version of this tool ({err})", "dim")
            if announce:
                ui.inform(self, "Update check",
                          "GitHub could not be asked about a newer version.",
                          tone="amber", detail=err)
            return
        self._update = rel
        if rel is None:
            self.update_btn.pack_forget()
            if announce:
                ui.inform(self, "Up to date",
                          f"This is the newest version of the tool (v{APP_VERSION}).")
            return
        self.log(f"Version {rel.version} of this tool is available "
                 f"(this is {APP_VERSION})", "warn")
        self._paint_update_btn()
        if announce:
            self._update_dialog()

    def _paint_update_btn(self):
        rel = self._update
        if rel is None:
            return
        ui.set_enabled(self.update_btn, not self._updating)
        self.update_btn.config(text=" ↑ UPDATING… " if self._updating
                               else f" ↑ UPDATE v{rel.version} ")
        if not self.update_btn.winfo_manager():
            self.update_btn.pack(side="right")

    def _menu_update(self):
        if self._update is not None:
            self._update_dialog()
            return
        self._status("Looking for a newer version of this tool…")
        threading.Thread(target=self._check_update, args=(True,), daemon=True).start()

    def _update_dialog(self):
        rel = self._update
        if rel is None or self._updating:
            return
        exe, why = updater.install_target()
        can = exe is not None and bool(rel.exe_url)
        px = Scale.px
        m = ui.Modal(self, "Update available", "amber", width=560)
        m.text(f"Version {rel.version} of DX12 Upgrade Tool is out. "
               f"This is {APP_VERSION}.")
        if rel.summary:
            m.text(rel.summary, ui.TEXT_DIM, 8)
        if can:
            size = f" ({rel.exe_size / 1e6:.1f} MB)" if rel.exe_size else ""
            m.text(f"DOWNLOAD AND RESTART fetches {updater.ASSET_NAME}{size} from "
                   f"this project's GitHub releases, checks it against the "
                   f"published SHA-256, replaces this copy and reopens the tool. "
                   f"Your settings, SDK library and backups are not touched.",
                   ui.TEXT_DIM, 8)
            ui.button(m.bar, "  DOWNLOAD AND RESTART  ", lambda: m.finish("install"),
                      "primary", 9).pack(side="right")
        else:
            reason = why or "this release has no Windows build attached"
            m.text(f"This copy can't replace itself ({reason}). The release page "
                   f"has the download.", ui.TEXT_DIM, 8)
        ui.button(m.bar, "  RELEASE PAGE  ", lambda: self._open_url(rel.page_url),
                  "primary" if not can else "ghost", 9).pack(side="right", padx=px(8))
        ui.button(m.bar, "  NOT NOW  ", lambda: m.finish(None), "ghost", 9).pack(
            side="right")
        # deliberately no <Return> binding: installing takes a deliberate click
        if m.run() == "install":
            self._start_update(rel, exe)

    def _start_update(self, rel, exe):
        if self._updating:
            return
        if self.running:
            ui.inform(self, "One thing at a time",
                      "Games are being changed right now. Update the tool when "
                      "that has finished.", tone="amber")
            return
        self._updating = True
        self._paint_update_btn()
        self._refresh_actionbar()
        self.log(f"Downloading version {rel.version} of this tool", "head")
        threading.Thread(target=self._update_worker, args=(rel, exe),
                         daemon=True).start()

    def _update_worker(self, rel, exe):
        tmp = exe + updater.UPDATE_EXT
        try:
            def progress(done, total):
                pct = f"{done * 100 // total}%" if total else f"{done // 1024} KB"
                self._status(f"Downloading version {rel.version} of the tool…  {pct}")
            updater.download(rel, tmp, progress=progress)
        except Exception as e:                     # UpdateError or anything else
            err = str(e) or type(e).__name__
            self._ui(lambda: self._update_failed(rel, err))
            return
        self._ui(lambda: self._finish_update(rel, exe, tmp))

    def _finish_update(self, rel, exe, tmp):
        """UI thread, so nothing else can start between the swap and the exit."""
        self.log("Download matches its published SHA-256", "ok")
        try:
            if self.running:                       # guarded against; belt and braces
                raise updater.UpdateError("games are being changed right now")
            updater.swap(tmp, exe)
        except updater.UpdateError as e:
            updater._remove(tmp)
            self._update_failed(rel, str(e))
            return
        self.log(f"Version {rel.version} is in place — restarting", "ok")
        self._save_state()                         # before the new copy reads it
        try:
            updater.relaunch(exe)
        except updater.UpdateError as e:
            self._updating = False
            self._hint = ""
            self.update_btn.pack_forget()          # this copy is already replaced
            self._update = None
            self._refresh_actionbar()
            self.log(f"Could not restart: {e}", "warn")
            ui.inform(self, "Update installed",
                      f"Version {rel.version} is in place, but it could not be "
                      f"started automatically. Close this window and open the "
                      f"tool again.", tone="amber", detail=str(e))
            return
        self._quit_after_update()

    def _quit_after_update(self):
        self.destroy()

    def _update_failed(self, rel, err):
        self._updating = False
        self._hint = ""
        self._paint_update_btn()
        self._refresh_actionbar()
        self.log(f"The tool was not updated: {err}", "err")
        if ui.confirm(self, "Update not installed",
                      "The new version could not be installed. This copy is "
                      "unchanged and still works.", detail=err,
                      ok="RELEASE PAGE", cancel="CLOSE", tone="red"):
            self._open_url(rel.page_url)

    def _open_url(self, url):
        """Open a web page in the user's own browser. Explorer hands the link
        to the desktop shell, so the browser does not inherit our elevation."""
        if not url.startswith(updater.RELEASES_URL):
            url = updater.RELEASES_URL
        try:
            subprocess.Popen(["explorer.exe", url])
        except OSError:
            try:
                os.startfile(url)
            except OSError as ex:
                self.log(f"Could not open {url}: {ex}", "warn")

    def _refresh_feed(self, announce=False):
        try:
            versions = self.store.refresh_versions()
            self._online = True
            st = agility.latest_of_channel(versions, "stable")
            pv = agility.latest_of_channel(versions, "preview")
            self._engine_log(f"SDK feed: {len(versions)} builds published — newest "
                             f"stable {st}, preview {pv}", "ok")
        except sdk_store.StoreError as e:
            self._online = False
            self._engine_log(f"SDK feed unreachable ({e}). Using the cached list — "
                             f"detection still works; downloads need a connection.",
                             "warn")
        self._ui(self._feed_changed)

    def _feed_changed(self):
        self._refresh_readouts()
        if self.entries:
            for e in self.entries.values():
                self.engine.reevaluate(e.ga)
            self._replan()
            self._render()

    def _refresh_readouts(self):
        w = self.engine.inbox
        self.ro_windows.config(text=str(w) if w else "?", fg=ui.BLUE_BRIGHT)
        versions = self.store.versions()
        if not versions:
            self.ro_feed.config(text="offline" if self._online is False else "…",
                                fg=ui.AMBER)
            return
        st = agility.latest_of_channel(versions, "stable") or "?"
        txt = st if self._online is not False else f"{st} (cached)"
        self.ro_feed.config(text=txt, fg=ui.GREEN if self._online else ui.AMBER)

    # ══════════════════════════════════════════════════════════════════════
    #  SCANNING
    # ══════════════════════════════════════════════════════════════════════
    def scan_library(self):
        self._begin_scan("library", None, "Reading your launchers…")

    def scan_deep(self):
        if not ui.confirm(self, "Deep scan",
                          "Walk every drive looking for bundled DirectX 12 "
                          "runtimes? This finds installs no launcher knows about. "
                          "It can take a few minutes on large drives.",
                          ok="SCAN", tone="amber"):
            return
        self._begin_scan("deep", None, "Deep scan — walking drives…")

    def scan_folder(self):
        folder = filedialog.askdirectory(title="Choose a folder to scan for games")
        if folder:
            self._begin_scan("folder", os.path.normpath(folder),
                             f"Scanning {folder}…")

    def _begin_scan(self, kind, arg, text):
        if self.scanning or self.running:
            return
        self.scanning = True
        self._scan_gen += 1
        ui.set_enabled(self.rescan_btn, False)
        self._status(text)
        self._refresh_actionbar()
        threading.Thread(target=self._scan_worker, args=(kind, arg, self._scan_gen),
                         daemon=True).start()

    def _find_roots(self, kind, arg):
        """Install folders that contain a bundled runtime, by raw walking."""
        hits, n = [], 0
        starts = [arg] if kind == "folder" else glib._all_drives()
        want = {agility.CORE, agility.CORE + agility.BACKUP_EXT}
        for start in starts:
            for dp, dn, fn in os.walk(start, topdown=True, onerror=lambda e: None):
                if kind == "deep":
                    dn[:] = [d for d in dn if d.lower() not in DEEP_SKIP]
                n += 1
                if n % 400 == 0:
                    self._status(f"Walking… {n} folders · {len(hits)} runtimes · "
                                 f"{dp[-48:]}")
                for f in fn:
                    if f.lower() in want:
                        hits.append(os.path.join(dp, f))
                        break
        roots = {}
        for h in hits:
            if kind == "folder":
                rel = os.path.relpath(h, arg).split(os.sep)
                top_has_exe = any(x.lower().endswith(".exe")
                                  for x in self._listdir(arg))
                r = arg if (top_has_exe or len(rel) <= 2) else os.path.join(arg, rel[0])
            else:
                r = glib.app_root_for(h)
            roots[os.path.normcase(r)] = os.path.normpath(r)
        return list(roots.values())

    @staticmethod
    def _listdir(p):
        try:
            return os.listdir(p)
        except OSError:
            return []

    def _scan_worker(self, kind, arg, gen):
        try:
            specs, seen = [], set()
            if kind == "library":
                games = glib.find_games(
                    lambda label, n: self._status(f"Reading {label}… {n} found"))
                for g in games:
                    specs.append((g.install_dir, g.name, g.launcher, g))
                    seen.add(g.key)
                for r in list(self.settings["extra_roots"]):
                    k = os.path.normcase(os.path.normpath(r))
                    if k not in seen and os.path.isdir(r):
                        specs.append((r, os.path.basename(r.rstrip("\\/")) or r,
                                      "Folder", None))
                        seen.add(k)
            else:
                for r in self._find_roots(kind, arg):
                    if os.path.normcase(r) not in self.entries:
                        specs.append((r, os.path.basename(r.rstrip("\\/")) or r,
                                      "Scan", None))

            total, done = len(specs), [0]

            def work(spec):
                root, name, _launcher, game = spec
                ga = self.engine.scan(root)
                exe = (game.exe if game is not None and game.exe else None) \
                    or glib.pick_from_candidates(root, name, ga.exes)
                icon = self.icons.get(exe, Scale.px(64)) if exe else None
                done[0] += 1
                self._status(f"Checking {done[0]}/{total} · {name[:44]}")
                return spec, ga, icon

            with ThreadPoolExecutor(max_workers=4) as pool:
                out = list(pool.map(work, specs))
            self._ui(lambda: self._apply_scan(kind, out, gen))
        except Exception as e:                      # a scan must never hang the UI
            err = str(e)
            self._ui(lambda: self._scan_failed(err))

    def _scan_failed(self, err):
        self.scanning = False
        ui.set_enabled(self.rescan_btn, True)
        self.log(f"Scan failed: {err}", "err")
        self._hint = ""
        self._refresh_actionbar()

    def _apply_scan(self, kind, out, gen):
        if gen != self._scan_gen:
            return
        old = self.entries
        new = {} if kind == "library" else dict(old)
        extras = [os.path.normpath(r) for r in self.settings["extra_roots"]]
        extra_keys = {os.path.normcase(r) for r in extras}
        added = 0
        for (root, name, launcher, game), ga, icon in out:
            key = os.path.normcase(os.path.normpath(root))
            if launcher in ("Folder", "Scan") and not ga.sites:
                # a remembered folder that no longer bundles a runtime
                if key in extra_keys:
                    extras = [r for r in extras if os.path.normcase(r) != key]
                continue
            e = Entry(root, name, launcher, game, ga)
            e.icon_b64 = icon
            prev = old.get(key)
            if prev is not None:
                e.cls, e.appid = prev.cls, prev.appid
                e.cover_b64, e.cover_dim_b64 = prev.cover_b64, prev.cover_dim_b64
                e.selected = prev.selected
            new[key] = e
            if launcher == "Scan" and key not in extra_keys:
                extras.append(os.path.normpath(root))
                extra_keys.add(key)
                added += 1
        self.settings["extra_roots"] = extras
        self.settings.save()
        self.entries = new
        fresh = {k for k in new if k not in old}
        self._replan(select_new=fresh)
        if self.focus_key not in self.entries:
            self.focus_key = None
        self.scanning = False
        ui.set_enabled(self.rescan_btn, True)
        self._hint = ""

        n = len(new)
        by = {}
        for e in new.values():
            by[e.ga.state] = by.get(e.ga.state, 0) + 1
        if kind == "library":
            self.log(f"Library: {n} installs — "
                     f"{by.get(ST_BROKEN, 0)} need repair, "
                     f"{by.get(ST_UPDATE, 0)} have updates, "
                     f"{by.get(ST_TIDY, 0)} have leftovers, "
                     f"{by.get(ST_CURRENT, 0) + by.get(ST_WINDOWS, 0)} healthy, "
                     f"{by.get(ST_NOSDK, 0)} without an Agility SDK", "ok")
        else:
            self.log(f"Scan added {added} install(s) no launcher listed", "ok")
        for e in new.values():
            if e.ga.state == ST_BROKEN:
                self.log(f"  REPAIR NEEDED  {e.name}", "err")
        self._render()
        self._refresh_all()
        threading.Thread(target=self._art_worker, args=(self._scan_gen,),
                         daemon=True).start()

    # ══════════════════════════════════════════════════════════════════════
    #  ART PIPELINE  (classification + covers arrive progressively)
    # ══════════════════════════════════════════════════════════════════════
    def _art_worker(self, gen):
        try:
            meta = self.meta
            steam_root = glib._steam_root()
            items = list(self.entries.values())

            def live():
                return self._alive and self._scan_gen == gen

            for e in items:
                if not live():
                    return
                if e.appid:
                    continue
                g = e.game
                if g is not None and g.launcher == "Steam" and g.app_id:
                    e.appid = str(g.app_id)
                elif e.launcher != "Scan":
                    aid = meta.resolve_appid(e.name)
                    e.appid = str(aid) if aid else None

            changed = False
            for e in items:
                if not live():
                    return
                if not e.appid or e.cls:
                    continue
                cached = meta.known_cls(e.appid)
                e.cls = cached if cached else meta.classify(e.appid)
                changed = changed or bool(e.cls)
                if not cached:
                    time.sleep(0.12)              # be polite to the store API
            if changed:
                self._ui(self._classified)

            need = [e.appid for e in items if e.appid and not e.cover_b64
                    and not meta.cover_cached(e.appid, steam_root)
                    and not meta.cover_known_missing(e.appid)]
            assets = meta.prefetch_assets(need) if need else {}
            for e in items:
                if not live():
                    return
                if not e.appid:
                    continue
                want_dim = e.ga.state == ST_NOSDK
                if e.cover_b64 and (e.cover_dim_b64 or not want_dim):
                    continue
                if (meta.cover_known_missing(e.appid)
                        and not meta.cover_cached(e.appid, steam_root)):
                    continue
                path, _src = meta.cover_jpeg_path(e.appid, steam_root,
                                                  assets.get(e.appid))
                if not path:
                    continue
                if not e.cover_b64:
                    e.cover_b64 = cover_art.card_from_file(
                        path, self.card_w, self.card_h, dim=False)
                if want_dim and not e.cover_dim_b64:
                    e.cover_dim_b64 = cover_art.card_from_file(
                        path, self.card_w, self.card_h, dim=True)
                if not live():
                    return
                self._ui(lambda k=e.key: self._repaint_card(k))
            meta.save()
        except Exception as ex:
            self._engine_log(f"Artwork: {ex}", "warn")

    def _classified(self):
        self._render()
        self._refresh_all()

    # ══════════════════════════════════════════════════════════════════════
    #  PLANNING / VISIBILITY
    # ══════════════════════════════════════════════════════════════════════
    def _force_target(self):
        """The version the experimental mode aims for, or None when off."""
        if not self.settings["force_enabled"]:
            return None
        t = self.settings["force_target"]
        versions = self.store.versions()
        if t in ("stable", "preview"):
            return agility.latest_of_channel(versions, t)
        return t if t in versions or self.store.has(t) else None

    def _compute_plan(self, e):
        auto = self.engine.plan_auto(e.ga, e.name)
        target = self._force_target()
        if not target:
            return auto
        forced, _blocked = self.engine.plan_force(e.ga, target, e.name)
        taken = {id(a.site) for a in forced}
        return forced + [a for a in auto if id(a.site) not in taken]

    def _replan(self, select_new=None):
        for e in self.entries.values():
            had = bool(e.plan)
            e.plan = self._compute_plan(e)
            if not e.plan:
                e.selected = False
            elif (select_new is not None and e.key in select_new) or not had:
                e.selected = True

    def _visible(self):
        q = self._search.get().strip().lower()
        kind, status = self.settings["kind"], self.settings["status"]
        out = []
        for e in self.entries.values():
            cls = e.cls or "game"       # unknown counts as a game: never hide one
            if kind == "games" and cls != "game":
                continue
            if kind == "software" and cls != "software":
                continue
            st = e.ga.state
            if status == "action" and not needs_attention(e):
                continue
            if status == "ok" and (needs_attention(e) or st == ST_NOSDK):
                continue
            if status == "nosdk" and st != ST_NOSDK:
                continue
            if q and q not in e.name.lower():
                continue
            out.append(e)
        out.sort(key=lambda e: (VS[view_state(e)][2], e.name.lower()))
        return out

    def _selected_plan(self):
        """WYSIWYG: only what is visible AND ticked ever executes."""
        return [e for e in self._visible() if e.selected and e.plan]

    # ══════════════════════════════════════════════════════════════════════
    #  FILTER BAR HANDLERS
    # ══════════════════════════════════════════════════════════════════════
    def _set_status(self, mode):
        self.settings["status"] = mode
        self._render()
        self._refresh_all()

    def _set_kind(self, mode):
        self.settings["kind"] = mode
        self._render()
        self._refresh_all()

    def _toggle_view(self):
        self.settings["view"] = "list" if self.settings["view"] == "grid" else "grid"
        self.view_btn.config(text=" ▦ GRID " if self.settings["view"] == "list"
                             else " ☰ LIST ")
        self._render()

    def _on_search(self):
        if self._search_job:
            try:
                self.after_cancel(self._search_job)
            except (tk.TclError, ValueError):
                pass
        self._search_job = self.after(180, self._search_apply)

    def _search_apply(self):
        self._search_job = None
        self._render()
        self._refresh_all()

    def _refresh_chips(self):
        kind = self.settings["kind"]
        pool = [e for e in self.entries.values()
                if kind == "all" or (e.cls or "game") == ("game" if kind == "games"
                                                          else "software")]
        counts = {
            "all": len(pool),
            "action": sum(1 for e in pool if needs_attention(e)),
            "ok": sum(1 for e in pool if not needs_attention(e)
                      and e.ga.state != ST_NOSDK),
            "nosdk": sum(1 for e in pool if e.ga.state == ST_NOSDK),
        }
        for mode, (b, label) in self.status_chips.items():
            n = f" {counts[mode]}" if self.entries else ""
            active = mode == self.settings["status"]
            kindname = ("danger" if active else "ghost")
            if mode == "action" and counts["action"] and not active:
                kindname = "amber"
            ui.restyle(b, kindname, f" {label}{n} ")
        kc = {"all": len(self.entries),
              "games": sum(1 for e in self.entries.values()
                           if (e.cls or "game") == "game"),
              "software": sum(1 for e in self.entries.values()
                              if e.cls == "software")}
        for mode, (b, label) in self.kind_chips.items():
            n = f" {kc[mode]}" if self.entries else ""
            ui.restyle(b, "danger" if mode == kind else "ghost", f" {label}{n} ")

    def _refresh_all(self):
        self._refresh_chips()
        self._refresh_actionbar()
        self._refresh_inspector()

    # ══════════════════════════════════════════════════════════════════════
    #  GRID / LIST RENDERING
    # ══════════════════════════════════════════════════════════════════════
    def _card_metrics(self):
        px = Scale.px
        pad, gap, strip = px(5), px(3), px(21)
        return pad, gap, strip, self.card_w + pad * 2, \
            pad + self.card_h + gap + strip + pad

    def _on_grid_resize(self, event):
        self.grid_canvas.itemconfig(self._grid_win, width=event.width)
        _p, _g, _s, cw, _ch = self._card_metrics()
        cols = max(1, (event.width - Scale.px(8)) // (cw + Scale.px(8)))
        if cols != self._cols:
            self._cols = cols
            if self.settings["view"] == "grid" and self.entries:
                self._render()

    def _render(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self._cards.clear()
        vis = self._visible()
        if not vis:
            self._render_empty()
        elif self.settings["view"] == "grid":
            self._render_grid(vis)
        else:
            self._render_list(vis)
        try:
            self.grid_canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def _render_empty(self):
        px = Scale.px
        f = tk.Frame(self.grid_frame, bg=ui.INK)
        f.pack(fill="x", pady=px(60))
        if self.scanning:
            title, sub = "READING YOUR LIBRARY…", "This takes a second or two."
        elif not self.entries:
            title = "NO GAMES FOUND"
            sub = ("No launcher reported any installs. Use MENU → Scan a folder, "
                   "or Deep scan all drives.")
        else:
            title, sub = "NOTHING MATCHES", "Clear the search or pick another filter."
        tk.Label(f, text=title, font=font(13, True), fg=ui.RED2, bg=ui.INK).pack()
        tk.Label(f, text=sub, font=font(9), fg=ui.TEXT_DIM, bg=ui.INK,
                 wraplength=px(520), justify="center").pack(pady=px(8))
        if not self.scanning and not self.entries:
            row = tk.Frame(f, bg=ui.INK)
            row.pack(pady=px(8))
            ui.button(row, "  SCAN A FOLDER…  ", self.scan_folder, "amber", 9).pack(
                side="left", padx=px(6))
            ui.button(row, "  DEEP SCAN ALL DRIVES  ", self.scan_deep, "ghost", 9).pack(
                side="left", padx=px(6))

    def _render_grid(self, vis):
        px = Scale.px
        _pad, _gap, _strip, cw, ch = self._card_metrics()
        cols = max(1, self._cols or 4)
        for i, e in enumerate(vis):
            cv = tk.Canvas(self.grid_frame, width=cw, height=ch, bg=ui.INK,
                           highlightthickness=0, bd=0, cursor="hand2")
            cv.grid(row=i // cols, column=i % cols, padx=px(4), pady=px(4))
            self._cards[e.key] = cv
            self._paint_card(e)
            cv.bind("<Button-1>", lambda ev, k=e.key: self._card_click(ev, k))
            cv.bind("<Button-3>", lambda ev, k=e.key: self._card_menu(ev, k))
            cv.bind("<Enter>", lambda ev, k=e.key: self._card_hover(k, True))
            cv.bind("<Leave>", lambda ev, k=e.key: self._card_hover(k, False))

    def _image(self, e, variant):
        """PhotoImage for an entry, cached so re-renders don't re-decode."""
        b64 = {"cover": e.cover_b64, "dim": e.cover_dim_b64,
               "icon": e.icon_b64}.get(variant)
        if not b64:
            return None
        hit = self._img_cache.get((e.key, variant))
        if hit is not None and hit[0] is b64:
            return hit[1]
        try:
            img = tk.PhotoImage(data=b64)
        except tk.TclError:
            return None
        self._img_cache[(e.key, variant)] = (b64, img)
        return img

    def _strip_text(self, e, vs):
        s = e.ga.primary
        core = s.core if s is not None else None
        build = (core.build or f"SDK {core.line}") if core is not None else ""
        if vs == "busy":
            return "WORKING…"
        if vs == "broken":
            return "REPAIR NEEDED"
        if vs == "update":
            return f"UPDATE → {s.target}"
        if vs == "force":
            v = next((a.version for a in e.plan if a.kind == "force"), "")
            return f"FORCE → {v}"
        if vs == "tidy":
            return "LEFTOVER FILES"
        if vs == "unknown":
            return "VERIFY IN LAUNCHER"
        if vs == "protected":
            return "PROTECTED"
        if vs == "forced":
            return f"FORCED · {build}"
        if vs == "current":
            return f"UP TO DATE · {build}"
        if vs == "windows":
            return f"WINDOWS DX12 · {self.engine.inbox}"
        return "NO DX12 SDK"

    def _paint_card(self, e):
        cv = self._cards.get(e.key)
        if cv is None or not cv.winfo_exists():
            return
        px = Scale.px
        pad, gap, strip, _cw, _ch = self._card_metrics()
        w, h = self.card_w, self.card_h
        x0, y0 = pad, pad
        vs = view_state(e)
        color, strip_bg, _rank = VS[vs]
        cv.delete("all")

        img = self._image(e, "dim" if (vs == "nosdk" and e.cover_dim_b64) else "cover")
        if img is not None:
            cv.create_image(x0, y0, anchor="nw", image=img)
        else:
            cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill=ui.BG4, outline=ui.BORDER)
            cv.create_rectangle(x0, y0 + h - px(62), x0 + w, y0 + h,
                                fill="#08040A", outline="")
            icon = self._image(e, "icon")
            if icon is not None:
                cv.create_image(x0 + w // 2, y0 + int(h * 0.40), image=icon)
            else:
                cv.create_text(x0 + w // 2, y0 + int(h * 0.40), text="▦",
                               font=font(22, True), fill=ui.TEXT_FAINT)

        name = e.name if len(e.name) <= 46 else e.name[:44] + "…"
        cv.create_text(x0 + px(6), y0 + h - px(7), text=name, anchor="sw",
                       width=w - px(12), font=font(7, True),
                       fill=ui.TEXT if vs != "nosdk" else ui.TEXT_DIM)

        chip = LAUNCHER_CHIP.get(e.launcher, (e.launcher or "")[:5].upper())
        if chip:
            self._chip(cv, x0 + px(4), y0 + px(4), chip, ui.TEXT_DIM, ui.INK,
                       ui.BORDER2)
        if e.ga.protected:
            self._chip(cv, x0 + px(4), y0 + px(21), "ANTI-CHEAT", ui.STEEL,
                       ui.STEEL_DIM, "#22384C")
        if (e.cls or "game") == "software":
            cv.create_text(x0 + px(6), y0 + h - px(7) - px(30), text="SOFTWARE",
                           anchor="sw", font=font(6, True), fill=ui.AMBER_DIM)

        if e.plan and not e.busy:
            bx1, by0 = x0 + w - px(5), y0 + px(5)
            bx0, by1 = bx1 - px(22), by0 + px(22)
            if e.selected:
                cv.create_rectangle(bx0, by0, bx1, by1, fill=color, outline=color)
                cv.create_text((bx0 + bx1) // 2, (by0 + by1) // 2, text="✓",
                               font=font(11, True), fill="#000000")
            else:
                cv.create_rectangle(bx0, by0, bx1, by1, fill=ui.INK,
                                    outline=ui.TEXT_DIM, width=px(1))

        sy = y0 + h + gap
        cv.create_rectangle(x0, sy, x0 + w, sy + strip, fill=strip_bg, outline="")
        cv.create_rectangle(x0, sy, x0 + px(3), sy + strip, fill=color, outline="")
        cv.create_text(x0 + px(9), sy + strip // 2, text=self._strip_text(e, vs),
                       anchor="w", font=font(6, True), fill=color)

        focused = e.key == self.focus_key
        ring = color if (e.plan and e.selected) else ui.BORDER
        cv.create_rectangle(x0 - 2, y0 - 2, x0 + w + 1, sy + strip + 1,
                            outline=ui.WHITE if focused else ring,
                            width=px(2), tags=() if focused else ("ring",))
        if focused:
            L, x1, y1 = px(16), x0 + w + 1, sy + strip + 1
            for pts in ((x0 - 2, y0 - 2 + L, x0 - 2, y0 - 2, x0 - 2 + L, y0 - 2),
                        (x1 - L, y0 - 2, x1, y0 - 2, x1, y0 - 2 + L),
                        (x1, y1 - L, x1, y1, x1 - L, y1),
                        (x0 - 2 + L, y1, x0 - 2, y1, x0 - 2, y1 - L)):
                cv.create_line(*pts, fill=ui.WHITE, width=px(3))

    @staticmethod
    def _chip(cv, x, y, text, fg, bg, outline):
        """A small label in a box fitted to the text."""
        px = Scale.px
        t = cv.create_text(x + px(4), y + px(7), text=text, anchor="w",
                           font=font(6, True), fill=fg)
        box = cv.bbox(t)
        right = (box[2] if box else x + px(40)) + px(4)
        r = cv.create_rectangle(x, y, right, y + px(14), fill=bg, outline=outline)
        cv.tag_lower(r, t)

    def _repaint_card(self, key):
        e = self.entries.get(key)
        if e is not None and key in self._cards:
            self._paint_card(e)

    def _card_hover(self, key, entering):
        e = self.entries.get(key)
        cv = self._cards.get(key)
        if e is None or cv is None or not cv.winfo_exists():
            return
        if key != self.focus_key:
            if entering:
                cv.itemconfig("ring", outline=ui.TEXT_DIM)
            else:
                ring = VS[view_state(e)][0] if (e.plan and e.selected) else ui.BORDER
                cv.itemconfig("ring", outline=ring)
        if entering and not self.running and not self.scanning:
            self.hint_label.config(text=self._one_liner(e), fg=ui.TEXT_DIM)
        elif not entering and not self.running and not self.scanning:
            self.hint_label.config(text=self._hint or self._last_summary,
                                   fg=ui.TEXT_DIM)

    def _one_liner(self, e):
        s = e.ga.primary
        if s is None:
            return f"{e.name} — no Agility SDK; runs on Windows' built-in DirectX."
        title, _text = agility.describe(s, self.engine.inbox)
        return f"{e.name} — {title}"

    def _card_click(self, event, key):
        e = self.entries.get(key)
        if e is None:
            return
        px = Scale.px
        pad = self._card_metrics()[0]
        in_box = (e.plan and not e.busy
                  and event.x >= pad + self.card_w - px(32)
                  and event.y <= pad + px(32))
        if in_box and not self.running:
            self._toggle_select(key)
        else:
            self._focus(key)

    # ── list view ───────────────────────────────────────────────────────────
    def _render_list(self, vis):
        px = Scale.px
        for e in vis:
            vs = view_state(e)
            color = VS[vs][0]
            row = tk.Frame(self.grid_frame, bg=ui.INK if e.key != self.focus_key
                           else ui.BG4)
            row.pack(fill="x", padx=px(4), pady=px(1))
            bg = row.cget("bg")
            mark = ("☑" if e.selected else "☐") if e.plan else " "
            box = tk.Label(row, text=mark, font=font(11, True), bg=bg,
                           fg=color if e.selected else ui.TEXT_DIM, width=2,
                           cursor="hand2" if e.plan else "arrow")
            box.pack(side="left", padx=(px(4), 0))
            tk.Frame(row, bg=color, width=px(3)).pack(side="left", fill="y",
                                                      padx=px(4), pady=px(2))
            nm = tk.Label(row, text=e.name, font=font(9, True), anchor="w", bg=bg,
                          fg=ui.TEXT if vs != "nosdk" else ui.TEXT_DIM)
            nm.pack(side="left", padx=px(4), pady=px(3))
            tags = []
            if e.ga.protected:
                tags.append("ANTI-CHEAT")
            if (e.cls or "game") == "software":
                tags.append("SOFTWARE")
            if tags:
                tk.Label(row, text=" · ".join(tags), font=font(6, True), bg=bg,
                         fg=ui.STEEL).pack(side="left", padx=px(6))
            st = tk.Label(row, text=self._strip_text(e, vs), font=font(7, True),
                          bg=bg, fg=color, anchor="e")
            st.pack(side="right", padx=px(8))
            chip = LAUNCHER_CHIP.get(e.launcher, "")
            tk.Label(row, text=chip, font=font(6, True), bg=bg, fg=ui.TEXT_FAINT,
                     width=6).pack(side="right")
            for w in (row, nm, st):
                w.bind("<Button-1>", lambda ev, k=e.key: self._focus(k))
                w.bind("<Button-3>", lambda ev, k=e.key: self._card_menu(ev, k))
            if e.plan:
                box.bind("<Button-1>", lambda ev, k=e.key: self._toggle_select(k))
            tk.Frame(self.grid_frame, bg=ui.BORDER, height=1).pack(fill="x")

    # ══════════════════════════════════════════════════════════════════════
    #  SELECTION / FOCUS
    # ══════════════════════════════════════════════════════════════════════
    def _focus(self, key):
        old = self.focus_key
        self.focus_key = key if key in self.entries else None
        if self.settings["view"] == "grid":
            for k in (old, self.focus_key):
                if k:
                    self._repaint_card(k)
        else:
            self._render()
        self._refresh_inspector()

    def _toggle_select(self, key):
        e = self.entries.get(key)
        if e is None or not e.plan or self.running:
            return
        e.selected = not e.selected
        if self.settings["view"] == "grid":
            self._repaint_card(key)
        else:
            self._render()
        self._refresh_actionbar()

    def _select_all(self, on):
        if self.running:
            return
        for e in self._visible():
            if e.plan:
                e.selected = on
        if self.settings["view"] == "grid":
            for k in list(self._cards):
                self._repaint_card(k)
        else:
            self._render()
        self._refresh_actionbar()

    # ══════════════════════════════════════════════════════════════════════
    #  ACTION BAR
    # ══════════════════════════════════════════════════════════════════════
    def _refresh_actionbar(self):
        vis = self._visible()
        sel = [e for e in vis if e.selected and e.plan]
        kinds = {}
        for e in sel:
            for k in {a.kind for a in e.plan}:
                kinds[k] = kinds.get(k, 0) + 1
        offered = sum(1 for e in vis if e.plan)
        verify = sum(1 for e in vis if e.ga.state == ST_UNKNOWN)

        if self.running:
            summary = "Working…"
        elif self._updating:
            summary = "Updating the tool…"
        elif self.scanning and not self.entries:
            summary = "Reading your library…"
        elif not self.entries:
            summary = "No games found yet."
        elif not offered:
            summary = ("Everything here is in order." if not verify else
                       f"Nothing to apply · {verify} need a launcher verify")
        else:
            bits = []
            if kinds.get("repair"):
                bits.append(f"{kinds['repair']} to repair")
            if kinds.get("update"):
                bits.append(f"{kinds['update']} update" + ("s" if kinds["update"] != 1 else ""))
            if kinds.get("force"):
                bits.append(f"{kinds['force']} to force")
            if kinds.get("tidy"):
                bits.append(f"{kinds['tidy']} cleanup" + ("s" if kinds["tidy"] != 1 else ""))
            summary = " · ".join(bits) if bits else "Nothing selected"
            if len(sel) != offered:
                summary += f"   ({len(sel)} of {offered} selected)"
        self.sum_label.config(text=summary)

        if sel and not self.running and not self.scanning and not self._updating:
            verbs = []
            if kinds.get("repair"):
                verbs.append("REPAIR")
            if kinds.get("update") or kinds.get("force"):
                verbs.append("UPGRADE")
            if not verbs:
                verbs.append("CLEAN UP")
            n = len(sel)
            kind = "danger" if kinds.get("repair") else "primary"
            ui.set_enabled(self.go_btn, True)
            ui.restyle(self.go_btn, kind,
                       f"  {' & '.join(verbs)}  ·  {n} GAME{'S' if n != 1 else ''}  ")
        else:
            ui.set_enabled(self.go_btn, False)
            label = ("  WORKING…  " if self.running else
                     "  UPDATING…  " if self._updating else
                     "  ALL GOOD  ✓  " if self.entries and not offered else
                     "  NOTHING SELECTED  " if offered else "  …  ")
            ui.restyle(self.go_btn, "primary", label)

        can_sel = bool(offered) and not self.running
        ui.set_enabled(self.sel_all_btn, can_sel)
        ui.set_enabled(self.sel_none_btn, can_sel)
        modified = any(self.engine.modified(e.ga) for e in vis)
        ui.set_enabled(self.restore_btn, modified and not self.running
                       and not self.scanning and not self._updating)
        if not self.running and not self.scanning and not self._updating:
            self.hint_label.config(text=self._hint or self._last_summary,
                                   fg=ui.TEXT_DIM)
        self._draw_progress()

    def _draw_progress(self):
        c = self.progress
        try:
            c.delete("all")
            if not self.running:
                return
            w, h = c.winfo_width() or 900, c.winfo_height() or 4
            c.create_rectangle(0, 0, w, h, fill="#1A0005", outline="")
            c.create_rectangle(0, 0, int(w * max(0.02, self._progress)), h,
                               fill=ui.AMBER, outline="")
        except tk.TclError:
            pass

    # ══════════════════════════════════════════════════════════════════════
    #  INSPECTOR
    # ══════════════════════════════════════════════════════════════════════
    def _ins_wrap(self):
        return Scale.px(344) - Scale.px(30)

    def _ins_label(self, text, color=ui.TEXT, size=8, bold=False, pady=(0, 0),
                   parent=None):
        lab = tk.Label(parent or self.inspector, text=text, font=font(size, bold),
                       fg=color, bg=ui.PANEL, justify="left", anchor="w",
                       wraplength=self._ins_wrap())
        lab.pack(fill="x", padx=Scale.px(14), pady=pady)
        return lab

    def _ins_fact(self, parent, label, value, color=ui.TEXT):
        row = tk.Frame(parent, bg=ui.PANEL)
        row.pack(fill="x", pady=Scale.px(1))
        tk.Label(row, text=label, font=font(8), fg=ui.TEXT_DIM, bg=ui.PANEL,
                 anchor="w", width=15).pack(side="left")
        tk.Label(row, text=value, font=font(9, True), fg=color, bg=ui.PANEL,
                 anchor="w", justify="left",
                 wraplength=self._ins_wrap() - Scale.px(130)).pack(
            side="left", fill="x", expand=True)

    def _refresh_inspector(self):
        for w in self.inspector.winfo_children():
            w.destroy()
        e = self.entries.get(self.focus_key) if self.focus_key else None
        if e is None:
            self._inspector_overview()
        else:
            self._inspector_entry(e)

    def _inspector_overview(self):
        px = Scale.px
        self._ins_label("HOW TO READ THIS", ui.RED_BRIGHT, 10, True,
                        pady=(px(14), px(6)))
        w = self.engine.inbox
        self._ins_label(
            f"Windows has DirectX 12 SDK {w} built in. A game built for {w} or "
            f"older simply runs on it. A game built for something newer carries "
            f"its own copy — and Windows only accepts that copy if its version "
            f"matches what the game asks for, exactly.", ui.TEXT_DIM, 8,
            pady=(0, px(10)))
        ui.hline(self.inspector).pack(fill="x", padx=px(14))
        legend = (
            ("broken", "REPAIR NEEDED", "Version mismatch. The game can't start "
                                        "DirectX 12 until it's repaired."),
            ("update", "UPDATE", "Microsoft published a newer build of the same "
                                 "SDK version. Safe drop-in."),
            ("tidy", "LEFTOVER FILES", "Harmless files an older version of this "
                                       "tool left behind."),
            ("current", "UP TO DATE", "Matches, and it's the newest build."),
            ("windows", "WINDOWS DX12", "Runs on Windows' own runtime. Windows "
                                        "Update keeps it current."),
            ("unknown", "VERIFY IN LAUNCHER", "Can't be judged from disk; verify "
                                              "the game's files in its launcher."),
            ("protected", "PROTECTED", "Anti-cheat present — left alone."),
        )
        box = tk.Frame(self.inspector, bg=ui.PANEL)
        box.pack(fill="x", padx=px(14), pady=px(8))
        for vs, label, text in legend:
            row = tk.Frame(box, bg=ui.PANEL)
            row.pack(fill="x", pady=px(3))
            tk.Frame(row, bg=VS[vs][0], width=px(3)).pack(side="left", fill="y")
            col = tk.Frame(row, bg=ui.PANEL)
            col.pack(side="left", fill="x", expand=True, padx=px(8))
            tk.Label(col, text=label, font=font(7, True), fg=VS[vs][0], bg=ui.PANEL,
                     anchor="w").pack(fill="x")
            tk.Label(col, text=text, font=font(7), fg=ui.TEXT_DIM, bg=ui.PANEL,
                     anchor="w", justify="left",
                     wraplength=self._ins_wrap() - px(20)).pack(fill="x")
        ui.hline(self.inspector).pack(fill="x", padx=px(14), pady=(px(4), px(8)))
        self._ins_label("Click a game for the details and its own buttons. Tick or "
                        "untick the corner box to include it in the big button.",
                        ui.TEXT_DIM, 7)
        if self.settings["force_enabled"]:
            t = self._force_target()
            self._ins_label(f"EXPERIMENTAL FORCE MODE IS ON → {t or 'no target'}",
                            ui.MAGENTA, 7, True, pady=(px(10), 0))

    def _inspector_entry(self, e):
        px = Scale.px
        ga, s = e.ga, e.ga.primary
        vs = view_state(e)
        color = VS[vs][0]
        W = self.engine.inbox

        self._ins_label(e.name, ui.TEXT, 11, True, pady=(px(14), px(2)))
        kind = "software" if e.cls == "software" else "game"
        self._ins_label(f"{(e.launcher or '').upper()}  ·  {kind.upper()}",
                        ui.TEXT_DIM, 7, True)
        path = self._ins_label(e.root, "#6A5E74", 7, pady=(px(2), px(8)))
        path.config(cursor="hand2")
        path.bind("<Button-1>", lambda ev: self._open_folder(e.key))
        ui.hline(self.inspector).pack(fill="x", padx=px(14))

        if s is None:
            title, text = agility.describe(agility.Site(e.root), W)
        else:
            title, text = agility.describe(s, W)
        if vs == "force":
            v = next((a.version for a in e.plan if a.kind == "force"), "")
            title = f"Ready to force → {v}"
            text = (f"Experimental mode is on. This game was built for SDK "
                    f"{s.requested}; the tool will install {v} and re-declare the "
                    f"executable to match, so it truly runs on the newer runtime. "
                    f"Restore undoes it.")
        elif vs == "protected":
            title = "Protected by anti-cheat"
        self._ins_label(title.upper(), color, 10, True, pady=(px(10), px(4)))
        self._ins_label(text, ui.TEXT, 9)
        if ga.protected:
            self._ins_label(
                f"Anti-cheat detected: {', '.join(ga.anticheat)}. Anti-cheat "
                f"checks game files, so this tool leaves the install alone unless "
                f"something is actually broken.", ui.STEEL, 7, pady=(px(6), 0))
        if s is not None and "bad_backup" in s.flags:
            self._ins_label("An old backup here isn't a usable original and will "
                            "be removed on repair or restore.", ui.AMBER, 7,
                            pady=(px(6), 0))

        # ── buttons ────────────────────────────────────────────────────────
        acts = tk.Frame(self.inspector, bg=ui.PANEL)
        acts.pack(fill="x", padx=px(14), pady=(px(12), px(4)))
        idle = not self.running and not self.scanning
        if e.plan:
            kinds = {a.kind for a in e.plan}
            if "repair" in kinds:
                label, kind = "REPAIR THIS GAME", "danger"
            elif "force" in kinds:
                label, kind = "FORCE THIS GAME", "magenta"
            elif "update" in kinds:
                label, kind = f"UPDATE TO {e.plan[0].version}", "primary"
            else:
                label, kind = "CLEAN UP LEFTOVERS", "amber"
            b = ui.button(acts, f"  {label}  ", lambda: self.run_entry(e.key), kind,
                          9, pady=7)
            b.pack(fill="x")
            ui.set_enabled(b, idle)
        elif vs == "protected":
            b = ui.button(acts, "  UPDATE ANYWAY…  ",
                          lambda: self.run_entry(e.key, include_protected=True),
                          "ghost", 8, pady=6)
            b.pack(fill="x")
            ui.set_enabled(b, idle)
        steam = e.launcher == "Steam" and e.appid
        if vs == "unknown" and steam:
            ui.button(acts, "  VERIFY FILES IN STEAM  ",
                      lambda: self._steam(e.key, "validate"), "amber", 9,
                      pady=7).pack(fill="x")

        row = tk.Frame(self.inspector, bg=ui.PANEL)
        row.pack(fill="x", padx=px(14), pady=px(2))
        rb = ui.button(row, " ⟲ RESTORE ORIGINAL ", lambda: self.run_entry_reset(e.key),
                       "blue", 7, padx=6, pady=4)
        rb.pack(side="left", fill="x", expand=True)
        ui.set_enabled(rb, idle and self.engine.modified(ga))
        ui.button(row, " OPEN FOLDER ", lambda: self._open_folder(e.key), "ghost", 7,
                  padx=6, pady=4).pack(side="left", fill="x", expand=True,
                                       padx=(px(4), 0))
        # one compact row for the rest, so the facts below never get pushed
        # off a short screen
        extra = []
        if steam:
            extra.append((" ▶ LAUNCH ", lambda: self._steam(e.key, "rungameid"), True))
            if vs != "unknown":
                extra.append((" VERIFY ", lambda: self._steam(e.key, "validate"), True))
        if s is not None and s.exes:
            extra.append((" FORCE… ", lambda: self._force_dialog(e.key), idle))
        if extra:
            row2 = tk.Frame(self.inspector, bg=ui.PANEL)
            row2.pack(fill="x", padx=px(14), pady=px(2))
            for i, (label, cmd, on) in enumerate(extra):
                b = ui.button(row2, label, cmd, "ghost", 7, padx=4, pady=4)
                b.pack(side="left", fill="x", expand=True,
                       padx=(px(4) if i else 0, 0))
                ui.set_enabled(b, on)

        # ── facts ──────────────────────────────────────────────────────────
        if s is not None:
            ui.hline(self.inspector).pack(fill="x", padx=px(14), pady=(px(10), px(6)))
            facts = tk.Frame(self.inspector, bg=ui.PANEL)
            facts.pack(fill="x", padx=px(14))
            core = s.core
            if s.requested is not None:
                req = f"SDK {s.requested}"
                if s.forced:
                    req += f"  (re-declared to {s.declared})"
            else:
                req = "decided while running"
            self._ins_fact(facts, "Game asks for", req)
            if core is not None:
                have = core.build or f"SDK {core.line}"
                if agility.is_preview(have):
                    have += "  (preview)"
                ok = s.requested is None or core.line == (s.declared if s.forced
                                                          else s.requested)
                self._ins_fact(facts, "In its folder", have,
                               ui.TEXT if ok else ui.RED_GLOW)
            else:
                self._ins_fact(facts, "In its folder", "no runtime",
                               ui.TEXT_DIM)
            self._ins_fact(facts, "Windows has", f"SDK {W}", ui.BLUE_BRIGHT)
            decl = s.declared if s.forced else s.requested
            if decl is not None:
                uses = ("Windows' built-in" if decl <= (W or 0)
                        else "the copy in its folder")
                self._ins_fact(facts, "Runs on", uses)
                newest = agility.latest_in_line(self.store.versions(), decl)
                self._ins_fact(facts, f"Newest SDK {decl}", newest or "not published")
            prot = []
            if ga.anticheat:
                prot += ga.anticheat
            if any(r.packed for r in s.exes):
                prot.append("protected executable")
            self._ins_fact(facts, "Protection", ", ".join(prot) or "none detected",
                           ui.STEEL if prot else ui.TEXT_DIM)
            bak = s.backups.get(agility.CORE)
            if bak is None:
                btxt, bcol = "none", ui.TEXT_DIM
            elif s.backup_valid():
                btxt, bcol = f"original saved ({bak.build or bak.line})", ui.GREEN
            else:
                btxt, bcol = "stale — will be removed", ui.AMBER
            self._ins_fact(facts, "Backup", btxt, bcol)
            rel = os.path.relpath(s.sdk_dir, ga.root)
            self._ins_fact(facts, "Location", "." if rel == "." else rel,
                           ui.TEXT_DIM)
            others = [x for x in ga.sites if x is not s]
            if others:
                self._ins_label(f"+ {len(others)} more location"
                                f"{'s' if len(others) != 1 else ''} in this install:",
                                ui.TEXT_DIM, 7, pady=(px(8), 0))
                for o in others[:5]:
                    oc = VS.get(o.state, VS["nosdk"])[0]
                    have = (o.core.build or o.core.line) if o.core else "-"
                    self._ins_label(
                        f"  {o.state.upper():<8} {have}  "
                        f"{os.path.relpath(o.sdk_dir, ga.root)[-34:]}", oc, 6)

    # ══════════════════════════════════════════════════════════════════════
    #  PER-GAME ACTIONS
    # ══════════════════════════════════════════════════════════════════════
    def _card_menu(self, event, key):
        e = self.entries.get(key)
        if e is None:
            return
        self._focus(key)
        if self.running or self.scanning:
            return
        m = tk.Menu(self, tearoff=0, bg=ui.BG3, fg=ui.TEXT, font=font(8),
                    activebackground=ui.RED_DIM, activeforeground=ui.WHITE, bd=0)
        if e.plan:
            kinds = {a.kind for a in e.plan}
            label = ("Repair this game" if "repair" in kinds else
                     "Force this game" if "force" in kinds else
                     f"Update to {e.plan[0].version}" if "update" in kinds else
                     "Clean up leftovers")
            m.add_command(label=f"⟢  {label}", command=lambda: self.run_entry(key))
            m.add_command(label="☑  Include / exclude from the big button",
                          command=lambda: self._toggle_select(key))
        if self.engine.modified(e.ga):
            m.add_command(label="⟲  Restore original files",
                          command=lambda: self.run_entry_reset(key))
        s = e.ga.primary
        if s is not None and s.exes:
            m.add_command(label="⚠  Advanced: force a version…",
                          command=lambda: self._force_dialog(key))
        m.add_separator()
        m.add_command(label="⌗  Open install folder",
                      command=lambda: self._open_folder(key))
        if e.launcher == "Steam" and e.appid:
            m.add_command(label="▶  Launch", command=lambda: self._steam(key, "rungameid"))
            m.add_command(label="✓  Verify files in Steam",
                          command=lambda: self._steam(key, "validate"))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _open_folder(self, key):
        e = self.entries.get(key)
        if e is not None:
            try:
                os.startfile(e.root)
            except OSError as ex:
                self.log(f"Could not open folder: {ex}", "warn")

    def _steam(self, key, verb):
        """Hand a steam:// URL to the running Steam client (never launches the
        game from this elevated process)."""
        e = self.entries.get(key)
        if e is None or not e.appid:
            return
        try:
            os.startfile(f"steam://{verb}/{e.appid}")
            self.log(f"Asked Steam to {'verify' if verb == 'validate' else 'launch'} "
                     f"{e.name}", "dim")
        except OSError as ex:
            self.log(f"Steam did not respond: {ex}", "warn")

    def run_entry(self, key, include_protected=False):
        e = self.entries.get(key)
        if e is None or self.running or self.scanning:
            return
        actions = e.plan
        if include_protected:
            if not ui.confirm(
                    self, "Anti-cheat detected",
                    f"{e.name} uses {', '.join(e.ga.anticheat)}. Anti-cheat "
                    f"verifies game files; even a correct update may make it "
                    f"refuse to launch until you verify the files again.",
                    ok="UPDATE ANYWAY", tone="red", ok_kind="danger"):
                return
            actions = self.engine.plan_auto(e.ga, e.name, include_protected=True)
        if actions:
            self._execute(actions)

    def run_entry_reset(self, key):
        e = self.entries.get(key)
        if e is None or self.running or self.scanning:
            return
        actions = self.engine.plan_reset(e.ga, e.name)
        if actions:
            self._execute(actions)

    def _force_dialog(self, key):
        e = self.entries.get(key)
        if e is None or self.running or self.scanning:
            return
        versions = self.store.versions()
        stable = agility.latest_of_channel(versions, "stable")
        preview = agility.latest_of_channel(versions, "preview")
        s = e.ga.primary
        m = ui.Modal(self, "Force a version — experimental", "magenta", width=560)
        m.text(f"{e.name} was built for SDK {s.requested}. Forcing installs a "
               f"different runtime AND changes the SDK version declared inside the "
               f"game's executable so Windows accepts it. It is the only way to "
               f"genuinely run a game on a newer DirectX 12 than it shipped with.")
        m.text("The executable is modified (four bytes, restorable). Steam's "
               "'verify files' or RESTORE ORIGINAL undoes everything. Never use "
               "this on online / anti-cheat games.", ui.AMBER, 8)
        prefer = preview if self.settings["force_target"] != "stable" else stable
        choice = tk.StringVar(value=prefer or stable or preview or "")
        box = tk.Frame(m.body, bg=ui.BG)
        box.pack(fill="x", pady=Scale.px(6))
        for label, v in (("Newest preview", preview), ("Newest stable", stable)):
            if v:
                tk.Radiobutton(box, text=f"{label}:  {v}", variable=choice, value=v,
                               font=font(9, True), bg=ui.BG, fg=ui.TEXT,
                               selectcolor=ui.BG3, activebackground=ui.BG,
                               activeforeground=ui.MAGENTA, anchor="w").pack(fill="x")
        other = tk.Frame(box, bg=ui.BG)
        other.pack(fill="x", pady=Scale.px(4))
        tk.Label(other, text="or exact version:", font=font(8), fg=ui.TEXT_DIM,
                 bg=ui.BG).pack(side="left")
        ent = tk.Entry(other, font=font(9), bg="#0A0005", fg=ui.TEXT, width=20,
                       insertbackground=ui.MAGENTA, relief="flat",
                       highlightbackground=ui.BORDER2, highlightthickness=Scale.px(1))
        ent.pack(side="left", padx=Scale.px(8))
        why = tk.Label(m.body, text="", font=font(8), fg=ui.RED_GLOW, bg=ui.BG,
                       justify="left", anchor="w", wraplength=Scale.px(520))
        why.pack(fill="x")

        def go():
            v = ent.get().strip() or choice.get()
            if not v or (v not in versions and not self.store.has(v)):
                why.config(text=f"'{v}' is not a published SDK version.")
                return
            actions, blocked = self.engine.plan_force(e.ga, v, e.name)
            if blocked:
                reasons = sorted({r for rs in blocked.values() for r in rs})
                why.config(text="Not possible for this game:\n  • "
                                + "\n  • ".join(reasons))
                return
            if not actions:
                why.config(text="This game is already on that build.")
                return
            m.finish(actions)

        ui.button(m.bar, "  FORCE IT  ", go, "magenta", 9).pack(side="right")
        ui.button(m.bar, "  CANCEL  ", lambda: m.finish(None), "ghost", 9).pack(
            side="right", padx=Scale.px(8))
        actions = m.run()
        if actions:
            self._execute(actions)

    # ══════════════════════════════════════════════════════════════════════
    #  BULK ACTIONS
    # ══════════════════════════════════════════════════════════════════════
    def run_bulk(self):
        if self.running or self.scanning:
            return
        sel = self._selected_plan()
        if not sel:
            return
        actions = [a for e in sel for a in e.plan]
        n = {}
        for e in sel:
            for k in {a.kind for a in e.plan}:
                n[k] = n.get(k, 0) + 1
        lines = []
        if n.get("repair"):
            lines.append(f"• Repair {n['repair']} game(s) so DirectX 12 can start "
                         f"again (a matching runtime is put back).")
        if n.get("update"):
            lines.append(f"• Update {n['update']} game(s) to a newer build of the "
                         f"SDK version they already use.")
        if n.get("force"):
            lines.append(f"• FORCE {n['force']} game(s) to "
                         f"{self._force_target()} — experimental, changes their "
                         f"executables.")
        if n.get("tidy"):
            lines.append(f"• Clean up leftover files in {n['tidy']} install(s).")
        if not ui.confirm(self, "Apply changes", "\n".join(lines), ok="GO",
                          detail="Original files are kept as backups; RESTORE "
                                 "ORIGINALS undoes all of it.",
                          tone="red" if n.get("repair") else "green",
                          ok_kind="danger" if n.get("repair") else "primary"):
            return
        self._execute(actions)

    def run_restore_all(self):
        if self.running or self.scanning:
            return
        targets = [e for e in self._visible() if self.engine.modified(e.ga)]
        if not targets:
            return
        names = ", ".join(e.name for e in targets[:6])
        if len(targets) > 6:
            names += f" … +{len(targets) - 6} more"
        if not ui.confirm(
                self, "Restore originals",
                f"Return {len(targets)} install(s) to the developer's files?\n\n"
                f"{names}",
                detail="Backups are put back where they are valid; anything the "
                       "old tool left mismatched gets the correct build instead.",
                ok="RESTORE", tone="blue", ok_kind="blue"):
            return
        actions = [a for e in targets for a in self.engine.plan_reset(e.ga, e.name)]
        self._execute(actions)

    # ══════════════════════════════════════════════════════════════════════
    #  EXECUTION
    # ══════════════════════════════════════════════════════════════════════
    def _execute(self, actions):
        if self.running or not actions:
            return
        if self._updating:                         # about to restart; start nothing
            self._status("The tool is updating itself — one moment…")
            return
        roots = sorted({a.root for a in actions})
        for r in roots:
            e = self.entries.get(os.path.normcase(os.path.normpath(r)))
            if e is not None:
                e.busy = True
        self.running = True
        self._exec_total, self._exec_index, self._progress = len(actions), 0, 0.0
        self._hint = ""
        self.log(f"Applying {len(actions)} change(s) across {len(roots)} install(s)",
                 "head")
        for k in list(self._cards):
            self._repaint_card(k)
        self._refresh_actionbar()
        self._refresh_inspector()
        threading.Thread(target=self._exec_worker, args=(actions, roots),
                         daemon=True).start()

    def _exec_worker(self, actions, roots):
        results, fresh, crash = [], {}, None
        try:
            results = self.engine.execute(
                actions, on_event=lambda ev: self._ui(lambda ev=ev: self._on_event(ev)))
        except Exception as ex:                    # never strand the UI in "working"
            crash = str(ex)
        for r in roots:
            try:
                fresh[os.path.normcase(os.path.normpath(r))] = self.engine.scan(r)
            except Exception:
                pass
        self._ui(lambda: self._after_execute(results, fresh, crash))

    def _on_event(self, ev):
        t = ev.get("type")
        total = max(1, self._exec_total)
        if t == "action":
            self._exec_index = ev["index"]
            a = ev["action"]
            self._progress = ev["index"] / total
            self.hint_label.config(
                text=f"{KIND_VERB.get(a.kind, a.kind)} {a.name or os.path.basename(a.root)}"
                     f"  ({ev['index'] + 1}/{total})", fg=ui.AMBER)
        elif t == "download":
            frac = ev["done"] / ev["total"] if ev.get("total") else 0
            self._progress = (self._exec_index + 0.7 * frac) / total
            self.hint_label.config(
                text=f"Downloading {ev.get('label', '')}  "
                     f"{ev['done'] // 1024} / {ev['total'] // 1024} KB", fg=ui.AMBER)
        elif t == "result":
            self._progress = (ev["index"] + 1) / total
        self._draw_progress()

    def _after_execute(self, results, fresh, crash):
        for key, ga in fresh.items():
            e = self.entries.get(key)
            if e is not None:
                e.ga = ga
        for e in self.entries.values():
            e.busy = False
        self.running = False
        self._replan()
        ok = [r for r in results if r.ok and not r.skipped]
        noop = [r for r in results if r.ok and r.skipped]
        bad = [r for r in results if not r.ok]
        files = sum(r.changed for r in ok)
        if crash:
            self._last_summary = f"✗ Stopped unexpectedly: {crash}"
            self.log(self._last_summary, "err")
        else:
            bits = [f"✓ {len(ok)} done"] if ok else []
            if noop:
                bits.append(f"{len(noop)} already fine")
            if bad:
                bits.append(f"✗ {len(bad)} not changed")
            self._last_summary = (" · ".join(bits) or "Nothing was changed") + \
                f"  ·  {files} file(s) written  ·  {time.strftime('%H:%M')}"
            self.log(self._last_summary, "ok" if not bad else "warn")
        self._render()
        self._refresh_all()
        if bad or crash:
            detail = "\n".join(
                f"• {r.action.name or os.path.basename(r.action.root)} — {r.message}"
                for r in bad[:8])
            ui.inform(self, "Some games were not changed",
                      detail or crash or "", tone="red",
                      detail="Nothing was left half-done: every game is either "
                             "finished or exactly as it was. See LOG for details.")

    # ══════════════════════════════════════════════════════════════════════
    #  MENU / DIALOGS
    # ══════════════════════════════════════════════════════════════════════
    def _open_menu(self):
        m = tk.Menu(self, tearoff=0, bg=ui.BG3, fg=ui.TEXT, font=font(9),
                    activebackground=ui.RED_DIM, activeforeground=ui.WHITE, bd=0)
        m.add_command(label="↻  Rescan library              F5", command=self.scan_library)
        m.add_command(label="⌗  Scan a folder…", command=self.scan_folder)
        m.add_command(label="⟐  Deep scan all drives…", command=self.scan_deep)
        m.add_separator()
        m.add_command(label="▤  SDK versions & library…", command=self._open_versions)
        m.add_command(label="⚙  Settings…", command=self._open_settings)
        m.add_command(label=(f"↑  Update to v{self._update.version}…"
                             if self._update is not None else "↑  Check for updates"),
                      command=self._menu_update)
        m.add_separator()
        m.add_command(label="▸  Open log folder", command=lambda: self._open_path(LOG_DIR))
        m.add_command(label="?  Read me", command=lambda: self._open_path(
            resource_path("README.txt")))
        x = self.menu_btn.winfo_rootx()
        y = self.menu_btn.winfo_rooty() + self.menu_btn.winfo_height()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _open_path(self, p):
        try:
            if p == LOG_DIR:
                os.makedirs(LOG_DIR, exist_ok=True)
            os.startfile(p)
        except OSError as ex:
            self.log(f"Could not open {p}: {ex}", "warn")

    def _open_versions(self):
        px = Scale.px
        win = tk.Toplevel(self)
        win.title("SDK versions & library")
        win.configure(bg=ui.BG)
        win.transient(self)
        w, h = px(600), px(600)
        win.geometry(f"{w}x{h}+{self.winfo_rootx() + px(90)}+{self.winfo_rooty() + px(70)}")
        tk.Frame(win, bg=ui.RED, height=px(3)).pack(fill="x")
        tk.Label(win, text="SDK VERSIONS & LIBRARY", font=font(11, True),
                 fg=ui.RED_BRIGHT, bg=ui.BG, anchor="w").pack(fill="x", padx=px(16),
                                                              pady=(px(12), px(2)))
        tk.Label(win, text="Every build Microsoft has published. The tool fetches "
                           "what a game needs automatically (about 5 MB each); "
                           "anything in your library works offline.",
                 font=font(8), fg=ui.TEXT_DIM, bg=ui.BG, justify="left", anchor="w",
                 wraplength=w - px(32)).pack(fill="x", padx=px(16))
        body = tk.Frame(win, bg=ui.BG)
        body.pack(fill="both", expand=True, padx=px(16), pady=px(8))
        lb = tk.Listbox(body, bg="#0A0005", fg=ui.TEXT, font=font(9),
                        selectbackground=ui.RED_DIM, selectforeground=ui.WHITE,
                        highlightbackground=ui.BORDER3, highlightthickness=px(1),
                        relief="flat", activestyle="none")
        lb.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(body, command=lb.yview, bg=ui.BG3, troughcolor=ui.BG)
        sb.pack(side="right", fill="y")
        lb.configure(yscrollcommand=sb.set)
        status = tk.Label(win, text="", font=font(8), fg=ui.TEXT_DIM, bg=ui.BG,
                          anchor="w")
        status.pack(fill="x", padx=px(16))
        rows = []

        def fill():
            if not win.winfo_exists():
                return
            lb.delete(0, "end")
            rows.clear()
            versions = self.store.versions()
            cached = dict(self.store.cached())
            names = sorted(set(versions) | set(cached), key=agility.semver_key,
                           reverse=True)
            st = agility.latest_of_channel(versions, "stable")
            pv = agility.latest_of_channel(versions, "preview")
            for v in names:
                tags = []
                if v == st:
                    tags.append("NEWEST STABLE")
                if v == pv:
                    tags.append("NEWEST PREVIEW")
                mark = "✓" if v in cached else " "
                arch = ",".join(cached.get(v, []))
                lb.insert("end", f" {mark} {v:<20} SDK {agility.line_of(v):<5} "
                                 f"{arch:<10} {'  '.join(tags)}")
                rows.append(v)
                if v in cached:
                    lb.itemconfig("end", foreground=ui.GREEN_GLOW)
                elif tags:
                    lb.itemconfig("end", foreground=ui.AMBER_GLOW)
            status.config(text=f"{len(versions)} published · {len(cached)} in "
                               f"library ({self.store.size() / 1e6:.0f} MB)")

        def picked():
            sel = lb.curselection()
            return rows[sel[0]] if sel and sel[0] < len(rows) else None

        def download():
            v = picked()
            if not v:
                return
            status.config(text=f"Downloading {v}…", fg=ui.AMBER)

            def work():
                try:
                    self.store.ensure(v, "x64")
                    msg, col = f"{v} is in your library", ui.GREEN
                except sdk_store.StoreError as ex:
                    msg, col = str(ex), ui.RED_GLOW
                self._ui(lambda: (fill(), status.config(text=msg, fg=col))
                         if win.winfo_exists() else None)
            threading.Thread(target=work, daemon=True).start()

        def remove():
            v = picked()
            if v and self.store.has(v) or (v and dict(self.store.cached()).get(v)):
                self.store.remove(v)
                fill()

        def import_folder():
            folder = filedialog.askdirectory(
                parent=win, title="Folder containing D3D12Core.dll")
            if not folder:
                return
            try:
                v, arch = self.store.import_folder(folder)
                fill()
                status.config(text=f"Imported {v} ({arch})", fg=ui.GREEN)
            except sdk_store.StoreError as ex:
                status.config(text=str(ex), fg=ui.RED_GLOW)

        def refresh():
            status.config(text="Refreshing…", fg=ui.AMBER)

            def work():
                self._refresh_feed()
                self._ui(lambda: fill() if win.winfo_exists() else None)
            threading.Thread(target=work, daemon=True).start()

        bar = tk.Frame(win, bg=ui.BG)
        bar.pack(fill="x", padx=px(16), pady=px(10))
        ui.button(bar, " DOWNLOAD ", download, "primary", 8).pack(side="left")
        ui.button(bar, " REMOVE ", remove, "ghost", 8).pack(side="left", padx=px(6))
        ui.button(bar, " IMPORT FROM FOLDER… ", import_folder, "ghost", 8).pack(side="left")
        ui.button(bar, " CLOSE ", win.destroy, "ghost", 8).pack(side="right")
        ui.button(bar, " ↻ ", refresh, "ghost", 8).pack(side="right", padx=px(6))
        ui.button(bar, " OPEN FOLDER ", lambda: self._open_path(self.store.root),
                  "ghost", 8).pack(side="right")
        win.bind("<Escape>", lambda e: win.destroy())
        fill()

    def _open_settings(self):
        px = Scale.px
        m = ui.Modal(self, "Settings", "amber", width=580)
        versions = self.store.versions()

        m.text("EXPERIMENTAL — FORCE NEWER SDK", ui.MAGENTA, 9, pady=2)
        m.text("Normally a game only receives newer builds of the SDK version it "
               "was built for — the only change Windows accepts as-is. Force mode "
               "goes further: it installs the version below and re-declares each "
               "unprotected game's executable to match. Protected and anti-cheat "
               "games are always skipped.", ui.TEXT_DIM, 8, pady=2)
        force = tk.BooleanVar(value=bool(self.settings["force_enabled"]))
        tk.Checkbutton(m.body, text="Enable force mode", variable=force,
                       font=font(9, True), bg=ui.BG, fg=ui.TEXT, selectcolor=ui.BG3,
                       activebackground=ui.BG, activeforeground=ui.MAGENTA,
                       anchor="w").pack(fill="x")
        cur = self.settings["force_target"]
        target = tk.StringVar(value=cur if cur in ("stable", "preview") else "pin")
        st = agility.latest_of_channel(versions, "stable")
        pv = agility.latest_of_channel(versions, "preview")
        for value, label in (("preview", f"Newest preview  ({pv or '?'})  — "
                                         f"Developer Mode is switched on for it"),
                             ("stable", f"Newest stable  ({st or '?'})"),
                             ("pin", "This exact version:")):
            tk.Radiobutton(m.body, text=label, variable=target, value=value,
                           font=font(8), bg=ui.BG, fg=ui.TEXT, selectcolor=ui.BG3,
                           activebackground=ui.BG, activeforeground=ui.MAGENTA,
                           anchor="w").pack(fill="x", padx=px(18))
        pin = tk.Entry(m.body, font=font(9), bg="#0A0005", fg=ui.TEXT, width=22,
                       insertbackground=ui.MAGENTA, relief="flat",
                       highlightbackground=ui.BORDER2, highlightthickness=px(1))
        pin.pack(anchor="w", padx=px(40), pady=(0, px(8)))
        if cur not in ("stable", "preview"):
            pin.insert(0, str(cur))

        # Height matters here: this dialog must fit a 700-unit-tall screen (the
        # Scale fit cap), so each section below is kept to as few rows as it
        # can be. Adding a row means taking one away somewhere.
        ui.hline(m.body).pack(fill="x", pady=px(6))
        m.text("DISPLAY", ui.AMBER, 9, pady=2)
        srow = tk.Frame(m.body, bg=ui.BG)
        srow.pack(fill="x", pady=(0, px(4)))
        tk.Label(srow, text="Scale factor", font=font(8), fg=ui.TEXT,
                 bg=ui.BG).pack(side="left")
        scale = tk.Entry(srow, font=font(9), bg="#0A0005", fg=ui.TEXT, width=8,
                         insertbackground=ui.AMBER, relief="flat",
                         highlightbackground=ui.BORDER2, highlightthickness=px(1))
        scale.pack(side="left", padx=px(8))
        tk.Label(srow, text=f"blank = follow Windows · now {Scale._factor:.2f}x · "
                            f"applies next start", font=font(8), fg=ui.TEXT_DIM,
                 bg=ui.BG).pack(side="left")
        if self.settings.get("scale"):
            scale.insert(0, str(self.settings["scale"]))

        ui.hline(m.body).pack(fill="x", pady=px(6))
        m.text("UPDATES TO THIS TOOL", ui.AMBER, 9, pady=2)
        upd = tk.BooleanVar(value=bool(self.settings.get("check_updates", True)))
        tk.Checkbutton(m.body, text="Look for a newer version at start-up "
                                    "(never installs by itself)",
                       variable=upd, font=font(9, True), bg=ui.BG, fg=ui.TEXT,
                       selectcolor=ui.BG3, activebackground=ui.BG,
                       activeforeground=ui.AMBER, anchor="w").pack(fill="x")

        ui.hline(m.body).pack(fill="x", pady=px(6))
        dmhead = tk.Frame(m.body, bg=ui.BG)
        dmhead.pack(fill="x", pady=px(2))
        tk.Label(dmhead, text="WINDOWS DEVELOPER MODE", font=font(9), fg=ui.AMBER,
                 bg=ui.BG, anchor="w").pack(side="left")
        dmbtn = ui.button(dmhead, "", None, "ghost", 8, pady=2)
        dmbtn.pack(side="right")
        dm = tk.Label(m.body, text="", font=font(8), fg=ui.TEXT_DIM, bg=ui.BG,
                      justify="left", anchor="w", wraplength=px(540))
        dm.pack(fill="x")

        def paint_dm():
            state = engine_mod.developer_mode_enabled()
            dm.config(text=(
                "Only preview SDK builds need it. It is currently "
                + ("ON." if state else "OFF." if state is False else "unreadable.")
                + (" Earlier versions of this tool switched it on automatically; "
                   "if you don't force preview builds you can turn it off."
                   if state else "")))
            dmbtn.config(text=" TURN OFF " if state else " TURN ON ",
                         command=lambda: toggle_dm(not state))

        def toggle_dm(on):
            if not engine_mod.set_developer_mode(on):
                dm.config(text="Windows refused — run this tool as administrator, "
                               "or use Settings ▸ System ▸ For developers.",
                          fg=ui.RED_GLOW)
                return
            self.log(f"Developer Mode turned {'on' if on else 'off'}", "warn")
            paint_dm()
        paint_dm()

        err = tk.Label(m.body, text="", font=font(8), fg=ui.RED_GLOW, bg=ui.BG,
                       anchor="w")
        err.pack(fill="x")

        def save():
            t = target.get()
            if t == "pin":
                t = pin.get().strip()
                if force.get() and t not in versions and not self.store.has(t):
                    err.config(text=f"'{t}' is not a published SDK version.")
                    return
            sc = scale.get().strip()
            if sc:
                try:
                    scv = float(sc)
                    if not 0.5 <= scv <= 4:
                        raise ValueError
                except ValueError:
                    err.config(text="Scale must be a number such as 1.5")
                    return
            else:
                scv = None
            self.settings["force_enabled"] = bool(force.get())
            self.settings["force_target"] = t or "preview"
            self.settings["scale"] = scv
            self.settings["check_updates"] = bool(upd.get())
            self.settings.save()
            m.finish(True)

        ui.button(m.bar, "  SAVE  ", save, "primary", 9).pack(side="right")
        ui.button(m.bar, "  CANCEL  ", lambda: m.finish(None), "ghost", 9).pack(
            side="right", padx=px(8))
        if m.run():
            self.log("Settings saved"
                     + (f" — FORCE MODE ON → {self._force_target()}"
                        if self.settings["force_enabled"] else ""), "warn"
                     if self.settings["force_enabled"] else "dim")
            self._replan()
            self._render()
            self._refresh_all()

    # ══════════════════════════════════════════════════════════════════════
    #  CLOSE
    # ══════════════════════════════════════════════════════════════════════
    def _on_close(self):
        if self.running:
            if not ui.confirm(self, "Still working",
                              "Changes are being applied. Each game is finished "
                              "or untouched — never half-done — but quitting now "
                              "stops before the rest are processed.",
                              ok="QUIT ANYWAY", cancel="KEEP WORKING", tone="red",
                              ok_kind="danger"):
                return
        self._save_state()
        self._alive = False
        self.destroy()

    def _save_state(self):
        try:
            self.settings["geometry"] = self.geometry()
            self.settings.save()
            self.meta.save()
            self.engine.manifest.save()
        except Exception:
            pass

    def destroy(self):
        self._alive = False
        try:
            super().destroy()
        except tk.TclError:
            pass


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
