import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import threading
import os
import sys
import shutil
import time
import random
import math
import tempfile
import zipfile
import json
import string
import hashlib
import urllib.request
import urllib.error

import game_library as glib
import cover_art

# ─── DPI FIX ──────────────────────────────────────────────────────────────────
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

# ─── CONSTANTS ────────────────────────────────────────────────────────────────
NUGET_VERSIONS_URL = "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/index.json"
NUGET_DOWNLOAD_URL = "https://www.nuget.org/api/v2/package/Microsoft.Direct3D.D3D12/{version}"
BACKUP_EXT = ".vw_backup"

# Tracks what this tool has written, so a lost backup can never be silently
# replaced by an already-upgraded DLL masquerading as the factory original.
MANIFEST_DIR = os.path.join(os.environ.get("LOCALAPPDATA",
                                           os.path.expanduser("~")),
                            "VersaceWaterfall")
MANIFEST_PATH = os.path.join(MANIFEST_DIR, "dx12_manifest.json")

# Persistent SDK library: every fetched version is kept, DLSS-Swapper style,
# so a version downloads once and is armable forever — including offline.
SDK_LIB_DIR = os.path.join(MANIFEST_DIR, "sdk")


def sdk_cache_dir(version):
    return os.path.join(SDK_LIB_DIR, version)


def sdk_cache_valid(version):
    """A cached SDK dir is usable when it holds the core runtime DLL."""
    d = sdk_cache_dir(version)
    try:
        return any(f.lower() == "d3d12core.dll" for f in os.listdir(d))
    except OSError:
        return False


def sdk_cached_versions():
    try:
        return sorted((v for v in os.listdir(SDK_LIB_DIR) if sdk_cache_valid(v)),
                      key=semver_key, reverse=True)
    except OSError:
        return []

MAX_LOG_LINES = 2000

# Canonical Agility SDK payload names. Scans fall back to these before any
# fetch, so SCAN GAME LIBRARY genuinely needs no SDK; the fetched set replaces
# them (and may contain more files, hence the auto re-scan after a fetch).
DEFAULT_SDK_FILES = ("D3D12Core.dll", "d3d12SDKLayers.dll")
DEFAULT_SDK_LOWER = frozenset(f.lower() for f in DEFAULT_SDK_FILES)

# Matched case-insensitively — see _run_scan.
SKIP_DIRS = frozenset({
    "$recycle.bin", "system volume information", "windows",
    "recovery", "perflogs", "node_modules", ".git", "__pycache__",
    "winsxs", "servicing", "microsoft.net", "users",
})

LIBRARY_MARKERS = {
    "steamapps":    2,
    "epic games":   1,
    "gog galaxy":   2,
    "ubisoft":      2,
    "ea games":     1,
    "origin games": 1,
    "riot games":   1,
    "battlenet":    1,
    "battle.net":   1,
}


# ═════════════════════════════════════════════════════════════════════════════
#  SCALING ENGINE
# ═════════════════════════════════════════════════════════════════════════════
class Scale:
    """One ruler for the whole app: the OS scale factor, applied to pixels.

    Fonts go through _font(), which emits NEGATIVE sizes — Tk reads those as
    pixels. Positive sizes are points, which Tk multiplies by the OS DPI on
    its own; combined with this class that double-scaled text on high-DPI
    machines (225%+ looked broken). Nothing in this app may use point fonts.

    VW_SCALE=1.5 (env var) overrides the detected factor — useful on TVs or
    DSR/DLDSR setups where the OS number doesn't match viewing distance.
    """
    _factor = 1.0
    _dpi    = 96

    @classmethod
    def init(cls, root):
        try:    cls._dpi = root.winfo_fpixels('1i')
        except tk.TclError: cls._dpi = 96
        factor = cls._dpi / 96.0
        override = os.environ.get("VW_SCALE", "").strip()
        if override:
            try:
                factor = float(override)
            except ValueError:
                pass
        # Fit cap: a factor the screen cannot hold just breaks the layout —
        # the design needs ~1100x1150 logical px for full chrome plus one row
        # of cards, so the factor may never exceed what fits. A 4K/DLDSR
        # desktop keeps its big factor; a 1080p panel gets capped instead of
        # cooked. Applies to VW_SCALE too: usability beats preference.
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            factor = min(factor, sh / 1100.0, sw / 1150.0)
        except tk.TclError:
            pass
        cls._factor = max(0.75, min(3.0, factor))

    @classmethod
    def px(cls, base_px):
        return max(1, int(round(base_px * cls._factor)))

    @classmethod
    def canvas_h(cls, base_h):
        return max(4, int(round(base_h * cls._factor)))


# ═════════════════════════════════════════════════════════════════════════════
#  PALETTE
# ═════════════════════════════════════════════════════════════════════════════
BG           = "#020104"
BG2          = "#06030A"
BG3          = "#0C0610"
BG4          = "#100A16"

RED          = "#EE0000"
RED2         = "#BB0000"
RED_BRIGHT   = "#FF2222"
RED_DIM      = "#3A0000"
RED_GLOW     = "#FF5555"
RED_HOT      = "#FF0033"
CRIMSON      = "#990011"
BLOOD        = "#770000"

AMBER        = "#FF9900"
AMBER_DIM    = "#7A4000"
AMBER_GLOW   = "#FFBB33"

WHITE        = "#FFFFFF"
WHITE_BRIGHT = "#F0E8FF"
WHITE_DIM    = "#706878"
WHITE_FAINT  = "#2A2030"

GREEN        = "#00FF44"
GREEN_DIM    = "#003A10"
GREEN_GLOW   = "#44FF88"

BORDER       = "#2A0A0A"
BORDER2      = "#550A0A"
BORDER3      = "#770000"
BORDER_GLOW  = "#AA0000"

BLUE         = "#0099FF"
BLUE2        = "#005599"
BLUE_DIM     = "#001833"
BLUE_BRIGHT  = "#44BBFF"
BLUE_GLOW    = "#0066CC"


def _font(size, bold=False, family="Courier New"):
    # Negative size = pixels (see Scale docstring). The 4/3 keeps the legacy
    # point numbers at every call site meaning the same visual size at 96 DPI.
    return (family, -max(8, Scale.px(round(size * 4 / 3))),
            "bold" if bold else "normal")

def get_resource_path(filename):
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


# ═════════════════════════════════════════════════════════════════════════════
#  VERSION HANDLING
# ═════════════════════════════════════════════════════════════════════════════
def semver_key(v):
    """Sort key for NuGet versions.

    SemVer puts a pre-release *below* its release (1.717.0-preview < 1.717.0),
    so plain string ordering would rank a stale preview above a newer stable.
    """
    core, _, pre = v.partition("-")
    nums = []
    for part in core.split("."):
        try:
            nums.append(int(part))
        except ValueError:
            nums.append(0)
    while len(nums) < 4:
        nums.append(0)
    return (tuple(nums[:4]), 0 if pre else 1, pre)


def pick_latest(versions, channel):
    """Newest version on a channel. channel is 'preview' or 'stable'."""
    if channel == "preview":
        pool = [v for v in versions if "preview" in v.lower()]
    else:
        pool = [v for v in versions if "preview" not in v.lower()]
    if not pool:
        return None
    return max(pool, key=semver_key)


def developer_mode_enabled():
    """Preview Agility SDKs refuse to load unless Windows Developer Mode is on.

    Returns True / False, or None when the state can't be read.
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
                0, winreg.KEY_READ) as k:
            v, _ = winreg.QueryValueEx(k, "AllowDevelopmentWithoutDevLicense")
            return bool(v)
    except FileNotFoundError:
        return False
    except OSError:
        return None


# ═════════════════════════════════════════════════════════════════════════════
#  INTEGRITY MANIFEST
# ═════════════════════════════════════════════════════════════════════════════
def sha1_of(path, chunk=1 << 20):
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


class Manifest:
    """Remembers the hash of every file this tool has installed.

    Without it the tool cannot tell a developer's original DLL from one of its
    own earlier upgrades. If a backup is ever deleted, the next run would copy
    the already-upgraded file into the backup slot and quietly destroy the only
    record of the original.
    """

    def __init__(self, path=MANIFEST_PATH):
        self.path = path
        self.entries = {}
        self.load()

    @staticmethod
    def _key(p):
        return os.path.normcase(os.path.abspath(p))

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.entries = data.get("entries", {}) or {}
        except (OSError, ValueError):
            self.entries = {}

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "entries": self.entries}, f, indent=1)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def is_tool_installed(self, dest_path, current_sha1):
        """True if `dest_path` currently holds a file this tool wrote."""
        e = self.entries.get(self._key(dest_path))
        return bool(e and current_sha1 and e.get("installed_sha1") == current_sha1)

    def record(self, dest_path, installed_sha1, sdk_version, orig_sha1=None):
        k = self._key(dest_path)
        e = self.entries.get(k, {})
        e["installed_sha1"] = installed_sha1
        e["sdk"] = sdk_version
        e["ts"] = int(time.time())
        if orig_sha1 and "orig_sha1" not in e:
            e["orig_sha1"] = orig_sha1
        self.entries[k] = e

    def forget(self, dest_path):
        self.entries.pop(self._key(dest_path), None)


# ═════════════════════════════════════════════════════════════════════════════
#  MAIN APPLICATION
# ═════════════════════════════════════════════════════════════════════════════
class DX12Tool(tk.Tk):
    def __init__(self):
        super().__init__()
        Scale.init(self)
        self.title("DirectX 12 Global Upgrade Tool  //  VERSACE WATERFALL")

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # never size or clamp beyond the actual screen, whatever the factor
        ww = min(sw - Scale.px(16), max(Scale.px(900), int(sw * 0.52)))
        wh = min(sh - Scale.px(16), int(sh * 0.92))
        self.geometry(f"{ww}x{wh}+{(sw-ww)//2}+{max(0,(sh-wh)//2-Scale.px(10))}")
        self.minsize(min(Scale.px(760), sw - 40), min(Scale.px(560), sh - 60))
        self.configure(bg=BG)
        self.resizable(True, True)

        try:
            ico = get_resource_path("medusa.ico")
            if os.path.exists(ico): self.iconbitmap(default=ico)
        except (tk.TclError, OSError): pass

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # ── state ──────────────────────────────────────────────────────────
        self.source_path    = tk.StringVar(value="")
        self.is_running     = False
        self.is_downloading = False
        self.is_scanning    = False
        self.total_found    = 0
        self.total_replaced = 0
        self._skipped       = 0
        self._progress      = 0.0
        self._temp_sdk_dir  = None
        self._restore_mode  = False
        self._dl_progress   = 0.0
        self._glow_alpha    = 0.0
        self._glow_dir      = 1
        self._particles     = []
        self._time_start    = time.time()

        # Dynamic SDK file list
        self._sdk_filenames = []
        self._sdk_filenames_lower = set()

        # Scan results
        self._app_targets = {}
        self._checklist_widgets = []

        # ── game library ───────────────────────────────────────────────────
        self._alive         = True
        self._channel       = "preview"     # "preview" | "stable"
        self._versions      = []
        self._latest        = None
        self._view_mode     = "grid"        # "grid" | "list"
        self._icons         = glib.IconExtractor()
        self._icon_images   = {}            # keep PhotoImage refs alive
        self._manifest      = Manifest()
        self._grid_cols     = 0
        self._log_lines     = 0

        # ── cover art / classification ─────────────────────────────────────
        self._meta          = cover_art.SteamMeta()
        self._cards         = {}            # key -> canvas item handles
        self._filter_mode   = "games"       # "games" | "software" | "all"
        self._search_var    = tk.StringVar(value="")
        self._scan_gen      = 0             # invalidates stale art pipelines
        self._last_scan_kind = None         # "library" | "deep" | None
        self._devmode_logged = False
        self._armed_version  = None
        self._rerender_job  = None
        self._card_w        = Scale.px(150)
        self._card_h        = Scale.px(225)

        self._build_ui()

        self._animate_bg_particles()
        self._animate_noise()
        self._animate_scan()
        self._animate_vignette()
        self._flicker_presents()
        self._animate_title()
        self._pulse_btn()
        self._pulse_cards()
        self._animate_corner_brackets()
        self._animate_border_pulse()

        threading.Thread(target=self._run_version_check, daemon=True).start()

    # ══════════════════════════════════════════════════════════════════════════
    #  UI
    # ══════════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        self._bg_canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        self._bg_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._init_particles(80)

        mf = tk.Frame(self, bg=BG)
        mf.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._main_frame = mf

        tk.Frame(mf, bg=CRIMSON, height=Scale.px(1)).pack(fill="x")
        tk.Frame(mf, bg=RED2,    height=Scale.px(2)).pack(fill="x")
        tk.Frame(mf, bg=RED,     height=Scale.px(3)).pack(fill="x")

        # ── HEADER ────────────────────────────────────────────────────────
        hdr = tk.Frame(mf, bg=BG2)
        hdr.pack(fill="x")
        self.noise_canvas = tk.Canvas(hdr, height=Scale.canvas_h(14), bg=BG2, highlightthickness=0)
        self.noise_canvas.pack(fill="x")

        cr = tk.Frame(hdr, bg=BG2)
        cr.pack(fill="x", padx=Scale.px(6))
        tk.Label(cr, text="◢◤  ·  ◆  ·  ◢◤", font=_font(7), fg=RED_DIM, bg=BG2).pack(side="left")
        self.corner_r_label = tk.Label(cr, text="◥◣  ·  ◆  ·  ◥◣", font=_font(7), fg=RED_DIM, bg=BG2)
        self.corner_r_label.pack(side="right")

        self.presents_label = tk.Label(hdr, text="V E R S A C E   W A T E R F A L L   P R E S E N T S",
                                        font=_font(11, bold=True), fg=RED2, bg=BG2)
        self.presents_label.pack(pady=Scale.px(2))

        sep = tk.Canvas(hdr, height=Scale.canvas_h(5), bg=BG2, highlightthickness=0)
        sep.pack(fill="x", padx=Scale.px(40), pady=Scale.px(2))
        sep.bind("<Configure>", lambda e: self._draw_diamond_sep(sep))

        # chromatic-aberration glitch title: three text layers on a canvas —
        # a cold blue ghost, a deep red ghost, and the live red on top
        self._title_text = "DX12   GLOBAL   UPGRADE   TOOL"
        self._title_center = (Scale.px(430), Scale.canvas_h(34) // 2)
        self._glitch_next = 0.0
        self._glitch_frames = 0
        self.title_canvas = tk.Canvas(hdr, height=Scale.canvas_h(34), bg=BG2,
                                      highlightthickness=0)
        self.title_canvas.pack(fill="x", pady=Scale.px(2))
        tf = _font(21, bold=True)
        self._title_items = (
            self.title_canvas.create_text(0, 0, text=self._title_text, font=tf,
                                          fill="#00293F", anchor="center"),
            self.title_canvas.create_text(0, 0, text=self._title_text, font=tf,
                                          fill="#4A0000", anchor="center"),
            self.title_canvas.create_text(0, 0, text=self._title_text, font=tf,
                                          fill=RED_BRIGHT, anchor="center"),
        )
        self.title_canvas.bind("<Configure>", lambda e: self._layout_title())
        tk.Label(hdr, text="◄  AGILITY SDK  ·  PREVIEW & STABLE CHANNELS  ·  ANY VERSION  ►",
                 font=_font(7, bold=True), fg=WHITE_DIM, bg=BG2).pack(pady=Scale.px(1))

        self.scan_canvas = tk.Canvas(hdr, height=Scale.canvas_h(8), bg=BG2, highlightthickness=0)
        self.scan_canvas.pack(fill="x", pady=Scale.px(2))

        self.vignette_top = tk.Canvas(mf, height=Scale.canvas_h(6), bg=BG, highlightthickness=0)
        self.vignette_top.pack(fill="x")
        tk.Frame(mf, bg=RED, height=Scale.px(2)).pack(fill="x")
        tk.Frame(mf, bg=RED_DIM, height=Scale.px(1)).pack(fill="x")

        # ── FOOTER (pack to bottom FIRST so scroll area fills middle) ─────
        tk.Frame(mf, bg=RED_DIM, height=Scale.px(1)).pack(fill="x", side="bottom")
        tk.Frame(mf, bg=RED, height=Scale.px(2)).pack(fill="x", side="bottom")
        self.footer_glow = tk.Canvas(mf, height=Scale.canvas_h(4), bg=BG2, highlightthickness=0)
        self.footer_glow.pack(fill="x", side="bottom")
        foot = tk.Frame(mf, bg=BG2, pady=Scale.px(5))
        foot.pack(fill="x", side="bottom")
        tk.Label(foot, text="◢  V E R S A C E   W A T E R F A L L  ◣",
                 font=_font(10, bold=True), fg=RED, bg=BG2).pack()
        tk.Label(foot, text="DIRECTX 12 AGILITY SDK GLOBAL UPGRADE TOOL  ·  v2.5  ·  AUTO-ELEVATED",
                 font=_font(7), fg=WHITE_FAINT, bg=BG2).pack()

        # ── FIXED-CHROME CONTENT ──────────────────────────────────────────
        # One scroll surface in the whole app: the game grid. Everything else
        # (header, source panel, execute button, progress, log) is fixed, so
        # the wheel always means the same thing. `top` is packed at the END of
        # _build_ui — pack order gives the bottom chrome its space first and
        # the grid flexes into whatever remains.
        top = tk.Frame(mf, bg=BG, padx=Scale.px(14), pady=Scale.px(4))

        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

        # ═══ STEP 01 — SOURCE ════════════════════════════════════════════
        self._section_label(top, "01", "SOURCE  —  latest Agility SDK")

        fo = tk.Frame(top, bg=BG3, highlightbackground=BORDER3, highlightthickness=Scale.px(1))
        fo.pack(fill="x", pady=Scale.px(2))
        tk.Frame(fo, bg=RED_DIM, height=Scale.px(1)).pack(fill="x")

        br = tk.Frame(fo, bg=BG3)
        br.pack(fill="x", padx=Scale.px(8), pady=Scale.px(5))
        self.ver_title_label = tk.Label(br, text="LATEST PREVIEW SDK",
            font=_font(7, bold=True), fg=WHITE_DIM, bg=BG3)
        self.ver_title_label.pack(side="left")
        self.version_label = tk.Label(br, text="  [ CHECKING... ]", font=_font(10, bold=True), fg=AMBER, bg=BG3)
        self.version_label.pack(side="left", padx=Scale.px(6))
        self.checked_label = tk.Label(br, text="", font=_font(7), fg=WHITE_FAINT, bg=BG3)
        self.checked_label.pack(side="left", padx=Scale.px(2))

        self.restore_toggle = tk.Button(br, text=" ⟲  RESTORE MODE: OFF ", font=_font(8, bold=True),
            bg=BG3, fg=WHITE_DIM, activebackground=BLUE, activeforeground=WHITE,
            relief="flat", bd=0, padx=Scale.px(8), pady=Scale.px(3), cursor="hand2",
            command=self._toggle_restore_mode, highlightbackground=BORDER2, highlightthickness=Scale.px(1))
        self.restore_toggle.pack(side="right", padx=Scale.px(3))

        self.channel_btn = tk.Button(br, text=" ⚡ CHANNEL: PREVIEW ", font=_font(8, bold=True),
            bg=AMBER_DIM, fg=AMBER_GLOW, activebackground=AMBER, activeforeground="#000000",
            relief="flat", bd=0, padx=Scale.px(8), pady=Scale.px(3), cursor="hand2",
            command=self._toggle_channel, highlightbackground=AMBER, highlightthickness=Scale.px(1))
        self.channel_btn.pack(side="right", padx=Scale.px(3))

        self.refresh_btn = tk.Button(br, text=" ↻  REFRESH ", font=_font(8, bold=True),
            bg=RED_DIM, fg=RED_GLOW, activebackground=RED, activeforeground=WHITE,
            relief="flat", bd=0, padx=Scale.px(8), pady=Scale.px(3), cursor="hand2",
            command=self._manual_version_check, highlightbackground=RED2, highlightthickness=Scale.px(1))
        self.refresh_btn.pack(side="right", padx=Scale.px(3))

        self.versions_btn = tk.Button(br, text=" ⌄ ALL VERSIONS ", font=_font(8, bold=True),
            bg=BG4, fg=WHITE_DIM, activebackground=RED_DIM, activeforeground=RED_GLOW,
            relief="flat", bd=0, padx=Scale.px(8), pady=Scale.px(3), cursor="hand2",
            command=self._open_version_picker, highlightbackground=BORDER2,
            highlightthickness=Scale.px(1))
        self.versions_btn.pack(side="right", padx=Scale.px(3))
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.config(bg=RED, fg=WHITE))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.config(bg=RED_DIM, fg=RED_GLOW))

        fbw = tk.Frame(fo, bg=BG3)
        fbw.pack(fill="x", padx=Scale.px(8), pady=Scale.px(3))
        self.fetch_border_canvas = tk.Canvas(fbw, height=Scale.canvas_h(48), bg=BG3, highlightthickness=0)
        self.fetch_border_canvas.pack(fill="x")
        self.fetch_btn = tk.Button(fbw, text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
            font=_font(11, bold=True), bg="#1C0A00", fg=AMBER, activebackground=AMBER,
            activeforeground="#000000", relief="flat", bd=0, pady=Scale.px(10),
            cursor="hand2", command=self._start_fetch)
        self.fetch_btn.place(relx=0.01, rely=0.1, relwidth=0.98, relheight=0.8)
        self.fetch_btn.bind("<Enter>", lambda e: self.fetch_btn.config(bg=AMBER, fg="#000000"))
        self.fetch_btn.bind("<Leave>", lambda e: self.fetch_btn.config(bg="#1C0A00", fg=AMBER))

        self.dl_canvas = tk.Canvas(fo, height=Scale.canvas_h(18), bg=BG3, highlightthickness=0)
        self.dl_canvas.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))
        self.dl_canvas.bind("<Configure>", lambda e: self._draw_dl_bar(self._dl_progress))

        self.fetch_status = tk.Label(fo, text="  ·  click FETCH to download all SDK files",
            font=_font(8), fg=WHITE_DIM, bg=BG3, anchor="w")
        self.fetch_status.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))


        div = tk.Frame(fo, bg=BG3)
        div.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))
        tk.Frame(div, bg=BORDER2, height=Scale.px(1)).pack(fill="x")
        tk.Label(div, text="— OR —", font=_font(7), fg=WHITE_FAINT, bg=BG3).pack()

        r1 = tk.Frame(fo, bg=BG3)
        r1.pack(fill="x", padx=Scale.px(8), pady=Scale.px(3))
        self.src_entry = tk.Entry(r1, textvariable=self.source_path, font=_font(9),
            bg="#0A0005", fg=RED_GLOW, insertbackground=RED_GLOW, relief="flat",
            highlightbackground=RED_DIM, highlightthickness=Scale.px(1), bd=Scale.px(5))
        self.src_entry.pack(side="left", fill="x", expand=True, ipady=Scale.px(4))
        self._btn(r1, " BROWSE ", self._browse_source, side="left", padx=Scale.px(5))
        self.src_status = tk.Label(fo, text="  ·  awaiting source path...",
            font=_font(8), fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.src_status.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))
        self.sdk_files_label = tk.Label(fo, text="", font=_font(7), fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.sdk_files_label.pack(fill="x", padx=Scale.px(8), pady=Scale.px(1))
        tk.Frame(fo, bg=RED_DIM, height=Scale.px(1)).pack(fill="x")

        # ═══ STEP 02 — TARGET (REDESIGNED) ═══════════════════════════════
        self._section_label(top, "02", "TARGET  —  games & applications")

        s2 = tk.Frame(top, bg=BG3, highlightbackground=BORDER3, highlightthickness=Scale.px(1))
        s2.pack(fill="both", expand=True, pady=Scale.px(2))
        tk.Frame(s2, bg=RED_DIM, height=Scale.px(1)).pack(fill="x")

        # Button row
        s2r = tk.Frame(s2, bg=BG3)
        s2r.pack(fill="x", padx=Scale.px(8), pady=Scale.px(5))

        self.library_btn = tk.Button(s2r, text="  ▦  SCAN GAME LIBRARY  ",
            font=_font(9, bold=True), bg="#001A0A", fg=GREEN,
            activebackground=GREEN, activeforeground="#000000",
            relief="flat", bd=0, padx=Scale.px(10), pady=Scale.px(6),
            cursor="hand2", command=self._scan_game_library,
            highlightbackground=GREEN_DIM, highlightthickness=Scale.px(1))
        self.library_btn.pack(side="left", padx=Scale.px(3))
        self.library_btn.bind("<Enter>", lambda e: self.library_btn.config(bg=GREEN, fg="#000000"))
        self.library_btn.bind("<Leave>", lambda e: self.library_btn.config(bg="#001A0A", fg=GREEN))

        self.auto_scan_btn = tk.Button(s2r, text="  ⟐  DEEP SCAN ALL DRIVES  ",
            font=_font(9, bold=True), bg="#1C0A00", fg=AMBER,
            activebackground=AMBER, activeforeground="#000000",
            relief="flat", bd=0, padx=Scale.px(10), pady=Scale.px(6),
            cursor="hand2", command=self._auto_scan_drives,
            highlightbackground=AMBER_DIM, highlightthickness=Scale.px(1))
        self.auto_scan_btn.pack(side="left", padx=Scale.px(3))
        self.auto_scan_btn.bind("<Enter>", lambda e: self.auto_scan_btn.config(bg=AMBER, fg="#000000"))
        self.auto_scan_btn.bind("<Leave>", lambda e: self.auto_scan_btn.config(bg="#1C0A00", fg=AMBER))

        self._btn(s2r, " BROWSE FOLDER ", self._browse_scan_folder, side="left", padx=Scale.px(5))

        self.view_btn = tk.Button(s2r, text=" ☰ LIST ", font=_font(8, bold=True),
            bg=BG4, fg=WHITE_DIM, activebackground=RED_DIM, activeforeground=RED_GLOW,
            relief="flat", bd=0, padx=Scale.px(8), pady=Scale.px(4), cursor="hand2",
            command=self._toggle_view, highlightbackground=BORDER2,
            highlightthickness=Scale.px(1))
        self.view_btn.pack(side="right", padx=Scale.px(3))

        self.scan_status = tk.Label(s2, text="  ·  SCAN GAME LIBRARY reads your launchers — no SDK needed",
            font=_font(8), fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.scan_status.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))

        # ── filter / search bar ───────────────────────────────────────────
        fb = tk.Frame(s2, bg=BG3)
        fb.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))

        tk.Label(fb, text="⌕", font=_font(10, bold=True), fg=RED_GLOW, bg=BG3
                 ).pack(side="left")
        self.search_entry = tk.Entry(fb, textvariable=self._search_var,
            font=_font(9), bg="#0A0005", fg=RED_GLOW, insertbackground=RED_GLOW,
            relief="flat", highlightbackground=RED_DIM,
            highlightthickness=Scale.px(1), bd=Scale.px(4), width=24)
        self.search_entry.pack(side="left", padx=Scale.px(4), ipady=Scale.px(2))
        self._search_var.trace_add("write", lambda *a: self._on_search_changed())

        self._filter_btns = {}
        for mode, label in (("games", "GAMES"), ("software", "SOFTWARE"),
                            ("all", "ALL")):
            b = tk.Button(fb, text=f" {label} ", font=_font(7, bold=True),
                bg=BG4, fg=WHITE_DIM, activebackground=RED_DIM,
                activeforeground=RED_GLOW, relief="flat", bd=0,
                padx=Scale.px(6), pady=Scale.px(2), cursor="hand2",
                command=lambda m=mode: self._set_filter(m),
                highlightbackground=BORDER2, highlightthickness=Scale.px(1))
            b.pack(side="left", padx=Scale.px(2))
            self._filter_btns[mode] = b
        self._paint_filter_btns()

        # Select/Deselect + count
        s2c = tk.Frame(s2, bg=BG3)
        s2c.pack(fill="x", padx=Scale.px(8), pady=Scale.px(2))

        self.select_all_btn = tk.Button(s2c, text=" ☑ Select All ", font=_font(7, bold=True),
            bg=BG4, fg=WHITE_DIM, activebackground=GREEN_DIM, activeforeground=GREEN,
            relief="flat", bd=0, padx=Scale.px(6), pady=Scale.px(2), cursor="hand2",
            command=self._select_all, highlightbackground=BORDER2, highlightthickness=Scale.px(1))
        self.select_all_btn.pack(side="left", padx=Scale.px(2))

        self.deselect_all_btn = tk.Button(s2c, text=" ☐ Deselect All ", font=_font(7, bold=True),
            bg=BG4, fg=WHITE_DIM, activebackground=RED_DIM, activeforeground=RED_GLOW,
            relief="flat", bd=0, padx=Scale.px(6), pady=Scale.px(2), cursor="hand2",
            command=self._deselect_all, highlightbackground=BORDER2, highlightthickness=Scale.px(1))
        self.deselect_all_btn.pack(side="left", padx=Scale.px(2))

        self.app_count_label = tk.Label(s2c, text="", font=_font(7, bold=True), fg=WHITE_FAINT, bg=BG3)
        self.app_count_label.pack(side="right", padx=Scale.px(4))

        # The one scrollable region — flexes into all remaining height
        clo = tk.Frame(s2, bg=BG3)
        clo.pack(fill="both", expand=True, padx=Scale.px(8), pady=Scale.px(3))

        self.checklist_canvas = tk.Canvas(clo, height=Scale.px(180),
            bg="#050003", highlightthickness=0, bd=0)
        self.checklist_canvas.pack(side="left", fill="both", expand=True)
        clsb = tk.Scrollbar(clo, orient="vertical", command=self.checklist_canvas.yview,
            bg=BG3, troughcolor=BG, activebackground=RED2, width=Scale.px(10))
        clsb.pack(side="right", fill="y")
        self.checklist_canvas.configure(yscrollcommand=clsb.set)

        self._checklist_frame = tk.Frame(self.checklist_canvas, bg="#050003")
        self._cl_win_id = self.checklist_canvas.create_window(0, 0, window=self._checklist_frame, anchor="nw")
        self._checklist_frame.bind("<Configure>",
            lambda e: self.checklist_canvas.configure(scrollregion=self.checklist_canvas.bbox("all")))
        self.checklist_canvas.bind("<Configure>", self._on_checklist_resize)

        self._checklist_empty = tk.Label(self._checklist_frame,
            text="\n     No scan results yet.\n     Click AUTO SCAN to find games & applications.\n",
            font=_font(8), fg=WHITE_FAINT, bg="#050003", anchor="w", justify="left")
        self._checklist_empty.pack(fill="x", padx=Scale.px(8))

        tk.Frame(s2, bg=RED_DIM, height=Scale.px(1)).pack(fill="x")

        # ═══ EXECUTE BUTTON (fixed chrome — always visible, never scrolls) ═══
        bw = tk.Frame(mf, bg=BG, pady=Scale.px(2))
        self._exec_frame = bw            # packed at the end of _build_ui
        self.chevron_top = tk.Canvas(bw, height=Scale.canvas_h(10), bg=BG, highlightthickness=0)
        self.chevron_top.pack(fill="x")
        self.chevron_top.bind("<Configure>", lambda e: self._draw_chevrons(self.chevron_top, "down"))

        self.exec_border_canvas = tk.Canvas(bw, height=Scale.canvas_h(56), bg=BG, highlightthickness=0)
        self.exec_border_canvas.pack(fill="x")
        self.run_btn = tk.Button(bw, text="  EXECUTE GLOBAL UPGRADE  ",
            font=_font(14, bold=True), bg="#001800", fg=GREEN,
            activebackground=GREEN, activeforeground="#000000",
            relief="flat", bd=0, pady=Scale.px(14), cursor="hand2", command=self._start_upgrade)
        self.run_btn.place(in_=self.exec_border_canvas, relx=0.005, rely=0.08, relwidth=0.99, relheight=0.84)
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg=GREEN, fg="#000000"))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#001800", fg=GREEN))

        self.chevron_bot = tk.Canvas(bw, height=Scale.canvas_h(10), bg=BG, highlightthickness=0)
        self.chevron_bot.pack(fill="x")
        self.chevron_bot.bind("<Configure>", lambda e: self._draw_chevrons(self.chevron_bot, "up"))

        # ═══ BOTTOM PANEL (fixed chrome) ═════════════════════════════════
        bot = tk.Frame(mf, bg=BG, padx=Scale.px(14), pady=Scale.px(2))
        bot.pack(fill="x", side="bottom")

        ph = tk.Frame(bot, bg=BG); ph.pack(fill="x")
        tk.Label(ph, text="// OPERATION PROGRESS", font=_font(9, bold=True), fg=RED2, bg=BG, anchor="w").pack(side="left")

        self.prog_canvas = tk.Canvas(bot, height=Scale.canvas_h(26), bg="#0A0005",
            highlightbackground=BORDER3, highlightthickness=Scale.px(1))
        self.prog_canvas.pack(fill="x", pady=Scale.px(2))
        self.prog_canvas.bind("<Configure>", lambda e: self._draw_progress(self._progress))

        self.prog_label = tk.Label(bot, text="STANDBY  ·  fetch SDK  ·  scan targets  ·  execute",
            font=_font(8), fg=WHITE_FAINT, bg=BG, anchor="w")
        self.prog_label.pack(fill="x")

        stats = tk.Frame(bot, bg=BG); stats.pack(fill="x", pady=Scale.px(4))
        stats.grid_columnconfigure((0,1,2), weight=1)
        self.stat_found    = self._stat_box(stats, "FILES FOUND",    "0", col=0)
        self.stat_replaced = self._stat_box(stats, "REPLACED",       "0", col=1)
        self.stat_skipped  = self._stat_box(stats, "SKIPPED / DENY", "0", col=2)

        lh = tk.Frame(bot, bg=BG); lh.pack(fill="x", pady=Scale.px(2))
        tk.Label(lh, text="// TRANSMISSION LOG", font=_font(9, bold=True), fg=RED2, bg=BG, anchor="w").pack(side="left")
        tk.Label(lh, text="·  scroll for history", font=_font(7), fg=WHITE_FAINT, bg=BG).pack(side="right")

        lw = tk.Frame(bot, bg=BG3, highlightbackground=BORDER3, highlightthickness=Scale.px(1))
        lw.pack(fill="x", pady=Scale.px(2))
        lw.grid_rowconfigure(0, weight=1); lw.grid_columnconfigure(0, weight=1)

        # The log yields space first: its height follows the design-space
        # budget (screen height in logical px), so the grid keeps real estate.
        ds_h = self.winfo_screenheight() / Scale._factor
        log_h = 9 if ds_h >= 1500 else (6 if ds_h >= 1250 else 4)
        self.log_text = tk.Text(lw, height=log_h, bg="#050003", fg="#886680", font=_font(9),
            relief="flat", insertbackground=RED, selectbackground=RED_DIM, wrap="word", bd=Scale.px(6))
        self.log_text.grid(row=0, column=0, sticky="nsew")
        lvsb = tk.Scrollbar(lw, command=self.log_text.yview, bg=BG3, troughcolor=BG, activebackground=RED2)
        lvsb.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=lvsb.set)

        for tag, fg, bold in [("header",RED_BRIGHT,True),("ok",GREEN,False),("warn",AMBER,False),
            ("err",RED_BRIGHT,True),("dim",WHITE_FAINT,False),("accent",WHITE_DIM,False),
            ("credit",RED,True),("amber",AMBER,False),("blue",BLUE_BRIGHT,False)]:
            self.log_text.tag_config(tag, foreground=fg, font=_font(9, bold=bold) if bold else None)
        self._log_welcome()

        # Pack order finalises the layout: bottom chrome claims its space
        # (later side="bottom" packs stack higher), then the content column
        # takes everything left — inside it, the grid is the flex region.
        bw.pack(fill="x", side="bottom", padx=Scale.px(14))
        top.pack(fill="both", expand=True)

    def _on_mousewheel(self, event):
        """Global wheel routing — the whole window scrolls the game grid.
        The transmission log is the one exception: Tk's Text class binding
        already scrolls it under the cursor, so it is skipped here."""
        w = event.widget
        if w is getattr(self, "log_text", None):
            return
        try:
            if w.winfo_toplevel() is not self:
                return                      # popups scroll themselves
        except (AttributeError, tk.TclError):
            return
        try:
            self.checklist_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except (tk.TclError, AttributeError):
            pass

    # ══════════════════════════════════════════════════════════════════════════
    #  HELPER WIDGETS
    # ══════════════════════════════════════════════════════════════════════════
    def _section_label(self, parent, num, desc):
        f = tk.Frame(parent, bg=BG); f.pack(fill="x", pady=Scale.px(4))
        tk.Label(f, text=f"  {num}  ", font=_font(11, bold=True), fg=WHITE, bg=RED, padx=Scale.px(2)).pack(side="left")
        tk.Label(f, text=f"  {desc}", font=_font(10, bold=True), fg=WHITE_BRIGHT, bg=BG).pack(side="left")
        lc = tk.Canvas(f, height=Scale.px(1), bg=BG, highlightthickness=0)
        lc.pack(side="right", fill="x", expand=True, padx=Scale.px(8))
        lc.bind("<Configure>", lambda e, c=lc: self._draw_dashed_line(c))

    def _draw_dashed_line(self, c):
        c.delete("all"); w = c.winfo_width(); x = 0
        while x < w:
            c.create_rectangle(x, 0, min(x+Scale.px(8), w), Scale.px(1), fill=RED_DIM, outline="")
            x += Scale.px(12)

    def _btn(self, parent, text, cmd, side="left", padx=0):
        b = tk.Button(parent, text=text, font=_font(9, bold=True), bg=RED_DIM, fg=RED_GLOW,
            activebackground=RED, activeforeground=WHITE, relief="flat", bd=0,
            padx=Scale.px(10), pady=Scale.px(5), cursor="hand2", command=cmd,
            highlightbackground=RED, highlightthickness=Scale.px(1))
        b.pack(side=side, padx=padx)
        b.bind("<Enter>", lambda e: b.config(bg=RED, fg=WHITE))
        b.bind("<Leave>", lambda e: b.config(bg=RED_DIM, fg=RED_GLOW))
        return b

    def _stat_box(self, parent, label, value, col=None):
        f = tk.Frame(parent, bg=BG3, highlightbackground=BORDER3, highlightthickness=Scale.px(1),
                      padx=Scale.px(12), pady=Scale.px(5))
        if col is not None: f.grid(row=0, column=col, sticky="ew", padx=Scale.px(3))
        else: f.pack(side="left", expand=True, fill="x", padx=Scale.px(3))
        tk.Frame(f, bg=RED_DIM, height=Scale.px(1)).pack(fill="x", pady=Scale.px(2))
        tk.Label(f, text=label, font=_font(7, bold=True), fg=WHITE_DIM, bg=BG3).pack()
        v = tk.Label(f, text=value, font=_font(20, bold=True), fg=RED_BRIGHT, bg=BG3)
        v.pack(); return v

    def _draw_diamond_sep(self, c):
        c.delete("all"); w, h, mid = c.winfo_width(), c.winfo_height(), c.winfo_width()//2
        s = Scale.px(3)
        c.create_polygon(mid, 0, mid+s, h//2, mid, h, mid-s, h//2, fill=RED_DIM, outline=RED2)
        c.create_line(mid-s-Scale.px(4), h//2, Scale.px(10), h//2, fill=RED_DIM, width=1)
        c.create_line(mid+s+Scale.px(4), h//2, w-Scale.px(10), h//2, fill=RED_DIM, width=1)
        for off in [Scale.px(30), Scale.px(60)]:
            for sgn in [-1, 1]:
                cx, ds = mid+sgn*off, Scale.px(2)
                c.create_polygon(cx, 0, cx+ds, h//2, cx, h, cx-ds, h//2, fill=BLOOD, outline="")

    def _draw_chevrons(self, c, d="down"):
        c.delete("all"); w, h, t = c.winfo_width(), c.winfo_height(), time.time()
        sp = Scale.px(30); cnt = max(1, w // sp)
        for i in range(cnt):
            x = (i+0.5)*sp; phase = (t*2+i*0.3) % (2*math.pi)
            gv = int(0x10 + ((math.sin(phase)+1)/2)*0x30)
            c.create_text(x, h//2, text="▼" if d=="down" else "▲", font=_font(6), fill=f"#00{gv:02X}00")

    # ══════════════════════════════════════════════════════════════════════════
    #  PARTICLES
    # ══════════════════════════════════════════════════════════════════════════
    def _loop(self, delay, fn):
        """Re-arm an animation frame, unless the window is going away."""
        if not self._alive:
            return
        try:
            self.after(delay, fn)
        except (tk.TclError, RuntimeError):
            pass

    def _init_particles(self, count):
        self._particles = [{'x': random.random(), 'y': random.random(),
            'vx': (random.random()-0.5)*0.002, 'vy': -random.random()*0.003-0.001,
            'size': random.uniform(1,3), 'brightness': random.random(),
            'phase': random.random()*math.pi*2} for _ in range(count)]

    def _animate_bg_particles(self):
        if not self._alive: return
        try:
            c = self._bg_canvas; c.delete("particles")
            w, h = c.winfo_width() or 860, c.winfo_height() or 700
            t = time.time() - self._time_start
            for p in self._particles:
                p['x'] += p['vx']; p['y'] += p['vy']
                b = p['brightness'] * ((math.sin(t*3+p['phase'])+1)/2)
                if p['y'] < -0.05: p['y'] = 1.05; p['x'] = random.random()
                if p['x'] < -0.05: p['x'] = 1.05
                if p['x'] > 1.05:  p['x'] = -0.05
                rv = int(b*180)
                if rv > 10:
                    sz = p['size']*Scale._factor; px, py = int(p['x']*w), int(p['y']*h)
                    c.create_oval(px-sz, py-sz, px+sz, py+sz,
                        fill=f"#{rv:02X}{int(b*20):02X}00", outline="", tags="particles")
            self._loop(50, self._animate_bg_particles)
        except tk.TclError: self._loop(200, self._animate_bg_particles)

    # ══════════════════════════════════════════════════════════════════════════
    #  ANIMATIONS
    # ══════════════════════════════════════════════════════════════════════════
    def _animate_border_pulse(self):
        if not self._alive: return
        try:
            c = self.exec_border_canvas; c.delete("all")
            w, h, t = c.winfo_width() or 400, c.winfo_height() or 50, time.time()
            c.create_rectangle(0, 0, w, h, fill=BLUE2 if self._restore_mode else "#002200", outline="")
            peri = 2*(w+h); pos = (t*120) % peri
            if pos < w: gx, gy = pos, 0
            elif pos < w+h: gx, gy = w, pos-w
            elif pos < 2*w+h: gx, gy = 2*w+h-pos, h
            else: gx, gy = 0, peri-pos
            for i in range(5):
                sp = Scale.px(10+i*8); al = 1.0-i/5
                gv = int(al*0x44) if not self._restore_mode else 0
                bv = int(al*0x44) if self._restore_mode else 0
                c.create_oval(gx-sp, gy-sp, gx+sp, gy+sp, fill="", outline=f"#00{gv:02X}{bv:02X}", width=1)
            self._loop(30, self._animate_border_pulse)
        except tk.TclError: self._loop(200, self._animate_border_pulse)

    def _animate_corner_brackets(self):
        if not self._alive: return
        try:
            s = ["◆","◇","◈","◊","●","○"][int(time.time()*2)%6]
            self.corner_r_label.config(text=f"◥◣  ·  {s}  ·  ◥◣")
            self._loop(500, self._animate_corner_brackets)
        except tk.TclError: self._loop(500, self._animate_corner_brackets)

    def _animate_vignette(self):
        if not self._alive: return
        try:
            for cv in [self.vignette_top, self.footer_glow]:
                cv.delete("all"); w, h = cv.winfo_width() or 860, cv.winfo_height() or 6
                pulse = (math.sin(time.time()*1.8)+1)/2
                for i in range(h):
                    al = (1.0-i/h)*(0.3+pulse*0.4)
                    cv.create_rectangle(0,i,w,i+1, fill=f"#{int(al*0xCC):02X}0000", outline="")
            self._loop(60, self._animate_vignette)
        except tk.TclError: self._loop(200, self._animate_vignette)

    def _pulse_btn(self):
        if not self._alive: return
        try:
            if self.is_running: self._loop(80, self._pulse_btn); return
            self._glow_alpha += 0.04*self._glow_dir
            if self._glow_alpha >= 1: self._glow_alpha, self._glow_dir = 1.0, -1
            elif self._glow_alpha <= 0: self._glow_alpha, self._glow_dir = 0.0, 1
            a = self._glow_alpha
            if not self._restore_mode:
                self.run_btn.config(bg=f"#00{int(0x18+a*0x2C):02X}00")
            self.refresh_btn.config(bg=f"#{int(0x3A+a*0x4E):02X}0000")
            if self._restore_mode:
                bb = int(0x22+a*0x55)
                self.restore_toggle.config(bg=f"#00{bb:02X}{min(255,int(bb*1.5)):02X}")
            self._loop(40, self._pulse_btn)
        except tk.TclError: self._loop(200, self._pulse_btn)

    def _flicker_presents(self):
        if not self._alive: return
        try:
            t = time.time(); phase = (t*3.7) % 1.0
            if   phase < 0.04: col = BG2
            elif phase < 0.06: col = RED_DIM
            elif phase < 0.08: col = RED
            elif phase < 0.85: col = f"#{int(0x55+((math.sin(t*2.1)+1)/2)*0x44):02X}0000"
            else: col = RED2
            self.presents_label.config(fg=col); self._loop(40, self._flicker_presents)
        except tk.TclError: self._loop(200, self._flicker_presents)

    def _layout_title(self):
        c = self.title_canvas
        w = c.winfo_width() or Scale.px(860)
        h = c.winfo_height() or Scale.canvas_h(34)
        self._title_center = (w // 2, h // 2)
        b, r2, m = self._title_items
        cx, cy = self._title_center
        c.coords(b, cx - Scale.px(2), cy)
        c.coords(r2, cx + Scale.px(2), cy + 1)
        c.coords(m, cx, cy)

    def _animate_title(self):
        """Pulse + occasional glitch burst: the ghost layers jump apart and a
        couple of characters corrupt for a few frames, then snap back."""
        if not self._alive: return
        try:
            t = time.time()
            c = self.title_canvas
            b, r2, m = self._title_items
            p = (math.sin(t*1.4)+1)/2
            c.itemconfig(m, fill=f"#{int(0xCC+p*0x33):02X}{int(p*0x11):02X}00")

            if t >= self._glitch_next:
                self._glitch_frames = random.randint(2, 4)
                self._glitch_next = t + random.uniform(2.5, 8.0)
            cx, cy = self._title_center
            if self._glitch_frames > 0:
                self._glitch_frames -= 1
                j = Scale.px(5)
                c.coords(b, cx - Scale.px(2) + random.randint(-j, j),
                         cy + random.randint(-2, 2))
                c.coords(r2, cx + Scale.px(2) + random.randint(-j, j),
                         cy + 1 + random.randint(-2, 2))
                txt = list(self._title_text)
                for _ in range(random.randint(1, 3)):
                    i = random.randrange(len(txt))
                    if txt[i] != " ":
                        txt[i] = random.choice("▓▒░╳#/\\")
                gl = "".join(txt)
                for it in (b, r2, m):
                    c.itemconfig(it, text=gl)
            else:
                c.coords(b, cx - Scale.px(2), cy)
                c.coords(r2, cx + Scale.px(2), cy + 1)
                for it in (b, r2, m):
                    c.itemconfig(it, text=self._title_text)
            self._loop(50, self._animate_title)
        except tk.TclError: self._loop(200, self._animate_title)

    def _pulse_cards(self):
        """Selected cards breathe: ring + corner brackets cycle brightness."""
        if not self._alive: return
        try:
            if self._view_mode == "grid" and self._cards and not self.is_running:
                p = (math.sin(time.time()*2.6)+1)/2
                if self._restore_mode:
                    col = f"#{int(0x11+p*0x22):02X}{int(0x77+p*0x44):02X}FF"
                else:
                    col = f"#00{int(0x88+p*0x77):02X}{int(0x22+p*0x22):02X}"
                for ar, hnd in list(self._cards.items()):
                    info = self._app_targets.get(ar)
                    if not info or not info["files"] or not info["var"].get():
                        continue
                    cv = hnd["cv"]
                    if not cv.winfo_exists():
                        continue
                    cv.itemconfig(hnd["ring"], outline=col)
                    for br in hnd["brackets"]:
                        cv.itemconfig(br, fill=col)
            self._loop(90, self._pulse_cards)
        except tk.TclError: self._loop(300, self._pulse_cards)

    def _animate_noise(self):
        if not self._alive: return
        try:
            c = self.noise_canvas; c.delete("all")
            w, h, t = c.winfo_width() or 860, c.winfo_height() or 14, time.time()
            hx = "0123456789ABCDEF"; step = Scale.px(9)
            for x in range(0, w, step):
                phase = (x/w + t*0.3) % 1.0
                if phase < 0.15:
                    i = 1.0 - abs(phase-0.075)/0.075
                    c.create_text(x, h//2, text=random.choice(hx), font=_font(6, bold=True),
                        fill=f"#{int(0xCC*i):02X}{int(0x11*i):02X}00", anchor="center")
                elif random.random() < 0.15:
                    c.create_text(x, h//2, text=random.choice(hx), font=_font(6),
                        fill=random.choice(["#440000","#330000","#550000","#1A0000"]), anchor="center")
            self._loop(70, self._animate_noise)
        except tk.TclError: self._loop(200, self._animate_noise)

    def _animate_scan(self):
        if not self._alive: return
        try:
            c = self.scan_canvas; c.delete("all")
            w, h, t = c.winfo_width() or 860, c.winfo_height() or 8, time.time()
            bw = Scale.px(28)
            for i in range(8):
                p = (t*65+i*Scale.px(18)) % (w+Scale.px(60)) - Scale.px(30)
                a = max(0, 1.0-i/8)
                c.create_rectangle(p, 0, p+bw, h, fill=f"#{int(a*0xEE):02X}{int(a*0x11):02X}00", outline="")
            bw2 = Scale.px(16)
            for i in range(5):
                p2 = (w-(t*25+i*Scale.px(30)) % (w+Scale.px(60))) - Scale.px(30)
                a2 = max(0, 1.0-i/5)*0.5
                c.create_rectangle(p2, Scale.px(2), p2+bw2, h-Scale.px(2), fill=f"#{int(a2*0x99):02X}0000", outline="")
            self._loop(22, self._animate_scan)
        except tk.TclError: self._loop(200, self._animate_scan)

    # ══════════════════════════════════════════════════════════════════════════
    #  PROGRESS BARS
    # ══════════════════════════════════════════════════════════════════════════
    def _draw_progress(self, frac):
        self._progress = max(0.0, min(1.0, frac))
        c = self.prog_canvas; c.delete("all")
        w, h = c.winfo_width() or 830, c.winfo_height() or 26
        c.create_rectangle(0, 0, w, h, fill="#050003", outline="")
        if self._progress > 0:
            sw, sg = Scale.px(14), Scale.px(3); ts = max(1, w//(sw+sg))
            fl = int(self._progress*ts); t = time.time()
            hi, md, lo = (BLUE_BRIGHT,BLUE,BLUE2) if self._restore_mode else (RED_BRIGHT,RED,RED_DIM)
            for i in range(ts):
                x = i*(sw+sg)
                if i < fl:
                    d = fl-i
                    if d <= 2: col = hi
                    elif d <= 5: col = md
                    else:
                        sh = (math.sin(t*4+i*0.5)+1)/2*0.3
                        col = (f"#00{int(0x33+sh*0x22):02X}{min(255,int((0x33+sh*0x22)*1.2)):02X}"
                               if self._restore_mode else f"#{int(0x3A+sh*0x22):02X}0000")
                    c.create_rectangle(x, Scale.px(2), x+sw, h-Scale.px(2), fill=col, outline="")
                else:
                    c.create_rectangle(x, Scale.px(4), x+sw, h-Scale.px(4), fill="#1A0005", outline="")
        pct = int(self._progress*100)
        c.create_text(w//2, h//2, text=f"{pct}%",
            fill=WHITE if self._progress > 0.05 else WHITE_FAINT, font=_font(8, bold=True), anchor="center")

    def _draw_dl_bar(self, frac):
        self._dl_progress = max(0.0, min(1.0, frac))
        c = self.dl_canvas; c.delete("all")
        w, h = c.winfo_width() or 830, c.winfo_height() or 18
        c.create_rectangle(0, 0, w, h, fill="#080400", outline="")
        if self._dl_progress > 0:
            sw, sg = Scale.px(12), Scale.px(3); ts = max(1, w//(sw+sg))
            fl = int(self._dl_progress*ts)
            for i in range(ts):
                x = i*(sw+sg)
                if i < fl:
                    c.create_rectangle(x, Scale.px(2), x+sw, h-Scale.px(2),
                        fill=AMBER if (fl-i) <= 3 else AMBER_DIM, outline="")
                else:
                    c.create_rectangle(x, Scale.px(4), x+sw, h-Scale.px(4), fill="#120800", outline="")
        if self._dl_progress > 0:
            c.create_text(w//2, h//2, text=f"{int(self._dl_progress*100)}%",
                fill=AMBER if self._dl_progress > 0.1 else WHITE_FAINT, font=_font(7, bold=True), anchor="center")

    # ══════════════════════════════════════════════════════════════════════════
    #  LOG
    # ══════════════════════════════════════════════════════════════════════════
    def _log_welcome(self):
        self._log("", "dim")
        self._log("  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓", "dim")
        self._log("  ▓▓                                                      ▓▓", "dim")
        self._log("  ▓▓   V E R S A C E   W A T E R F A L L                 ▓▓", "credit")
        self._log("  ▓▓   DirectX 12 Global Upgrade Tool  v2.5  ·  READY    ▓▓", "header")
        self._log("  ▓▓                                                      ▓▓", "dim")
        self._log("  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓", "dim")
        self._log("", "dim")
        self._log("  TARGETS    ·  ALL SDK files (dynamic after fetch)", "accent")
        self._log("  BACKUP     ·  .vw_backup", "accent")
        self._log("  SCALING    ·  {:.0f} DPI ({:.1f}x)".format(Scale._dpi, Scale._factor), "accent")
        self._log("", "dim")
        self._log("  ·  FETCH latest SDK from NuGet", "dim")
        self._log("  ·  SCAN GAME LIBRARY reads Steam / Epic / GOG / Xbox / etc", "dim")
        self._log("  ·  DEEP SCAN walks every drive instead (slower)", "dim")
        self._log("  ·  SELECT targets, then EXECUTE", "dim")
        self._log("  ·  RESTORE MODE to roll back", "dim")
        self._log("", "dim")

    def _ui(self, fn):
        """Run `fn` on the Tk thread. Safe to call after the window is gone."""
        if not self._alive:
            return
        try:
            self.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def _log(self, msg, tag="dim"):
        if not self._alive:
            return
        try:
            self.log_text.insert("end", msg + "\n", tag)
            self._log_lines += 1
            # A full-drive upgrade emits a few lines per file; without trimming
            # the Text widget grows without bound.
            if self._log_lines > MAX_LOG_LINES:
                drop = self._log_lines - MAX_LOG_LINES + 200
                self.log_text.delete("1.0", f"{drop + 1}.0")
                self._log_lines -= drop
            self.log_text.see("end")
        except tk.TclError:
            pass

    def _log_ts(self, msg, tag="dim"):
        self._log(f"  [{time.strftime('%H:%M:%S')}]  {msg}", tag)

    # ══════════════════════════════════════════════════════════════════════════
    #  VERSION CHECK
    # ══════════════════════════════════════════════════════════════════════════
    def _manual_version_check(self):
        self.refresh_btn.config(text=" ↻ ... ", state="disabled")
        self.version_label.config(text="  [ CHECKING... ]", fg=AMBER)
        threading.Thread(target=self._run_version_check, daemon=True).start()

    def _fetch_version_list(self, timeout=10):
        req = urllib.request.Request(NUGET_VERSIONS_URL,
                                     headers={"User-Agent": "DX12UpgradeTool/2.5"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        return data.get("versions", []) or []

    def _run_version_check(self):
        try:
            self._ui(lambda: self.version_label.config(text="  [ CHECKING... ]", fg=AMBER))
            self._versions = self._fetch_version_list(10)
            ts = time.strftime("%H:%M:%S")
            latest = pick_latest(self._versions, self._channel)
            self._latest = latest
            if latest:
                other = pick_latest(self._versions,
                                    "stable" if self._channel == "preview" else "preview")
                self._ui(lambda: self.version_label.config(text=f"  [ {latest} ]", fg=GREEN))
                self._ui(lambda: self.checked_label.config(text=f"checked {ts}", fg=WHITE_FAINT))
                self._ui(lambda: self.fetch_status.config(
                    text=f"  ·  latest {self._channel}: {latest}  —  click FETCH to download",
                    fg=WHITE_DIM))
                self._log_ts(f"NuGet [{ts}]: latest {self._channel} = {latest}", "ok")
                if other:
                    self._log_ts(f"  (other channel latest = {other})", "dim")
                self._ui(self._ensure_developer_mode)
                if not self._sdk_filenames and sdk_cache_valid(latest):
                    # downloaded in an earlier run — arm it, zero network
                    self._ui(lambda v=latest: self._arm_sdk(v))
            else:
                self._ui(lambda: self.version_label.config(text="  [ NONE FOUND ]", fg=AMBER))
        except Exception as e:
            self._ui(lambda: self.version_label.config(text="  [ OFFLINE? ]", fg=WHITE_FAINT))
            self._ui(lambda: self.fetch_status.config(
                text="  !  could not reach NuGet", fg=AMBER))
            self._log_ts(f"Version check failed: {e}", "warn")
        finally:
            self._ui(lambda: self.refresh_btn.config(text=" ↻  REFRESH ", state="normal"))

    def _ensure_developer_mode(self):
        """Preview Agility SDKs only load when Windows Developer Mode is on —
        that check happens inside the game's process at launch, so the tool
        being elevated doesn't lift it by itself. Instead of nagging, the tool
        (which requests admin via its UAC manifest) flips the switch silently
        whenever the preview channel is armed, and notes it in the log. The
        stable channel never needs it. No banners, no buttons."""
        if sys.platform != "win32" or self._channel != "preview":
            return
        if developer_mode_enabled() is not False:
            return
        try:
            import winreg
            key = winreg.CreateKeyEx(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
                0, winreg.KEY_SET_VALUE)
            with key:
                winreg.SetValueEx(key, "AllowDevelopmentWithoutDevLicense",
                                  0, winreg.REG_DWORD, 1)
        except PermissionError:
            if not self._devmode_logged:
                self._devmode_logged = True
                self._log_ts("Not elevated — couldn't enable Developer Mode. "
                             "Preview SDKs won't load until it's on "
                             "(Settings > System > For developers), or use "
                             "CHANNEL: STABLE", "warn")
            return
        except OSError as e:
            self._log_ts(f"Developer Mode enable failed: {e}", "err")
            return
        if developer_mode_enabled() and not self._devmode_logged:
            self._devmode_logged = True
            self._log_ts("Developer Mode auto-enabled — Microsoft requires it "
                         "for preview SDKs", "ok")

    def _toggle_channel(self):
        if self.is_downloading or self.is_running:
            return
        self._channel = "stable" if self._channel == "preview" else "preview"
        if self._channel == "preview":
            self.channel_btn.config(text=" ⚡ CHANNEL: PREVIEW ", bg=AMBER_DIM,
                                    fg=AMBER_GLOW, highlightbackground=AMBER)
        else:
            self.channel_btn.config(text=" ✓ CHANNEL: STABLE ", bg=GREEN_DIM,
                                    fg=GREEN_GLOW, highlightbackground=GREEN)
        self._log_ts(f"Channel switched to {self._channel.upper()}", "amber")
        self.ver_title_label.config(text=f"LATEST {self._channel.upper()} SDK")
        if self.fetch_btn.cget("text").startswith("//  FETCH"):
            self.fetch_btn.config(text=self._fetch_idle_text())
        if self._versions:
            latest = pick_latest(self._versions, self._channel)
            self._latest = latest
            self.version_label.config(text=f"  [ {latest or 'NONE'} ]",
                                      fg=GREEN if latest else AMBER)
            self.fetch_status.config(
                text=f"  ·  latest {self._channel}: {latest}  —  click FETCH to download",
                fg=WHITE_DIM)
            self._ensure_developer_mode()
        else:
            self._manual_version_check()

    # ══════════════════════════════════════════════════════════════════════════
    #  AUTO FETCH — extract ALL SDK files
    # ══════════════════════════════════════════════════════════════════════════
    def _start_fetch(self, version=None):
        if self.is_downloading or self.is_running: return
        self.is_downloading = True
        self.fetch_btn.config(text="//  FETCHING...  //", bg="#2A1500", state="disabled")
        self.fetch_status.config(text="  ...  checking SDK library...", fg=AMBER)
        self._draw_dl_bar(0.0)
        threading.Thread(target=self._run_fetch, args=(version,), daemon=True).start()

    def _run_fetch(self, want=None):
        """Ensure `want` (or the channel latest) is in the persistent SDK
        library, then arm it. Cached versions arm instantly and offline —
        the download happens once per version, ever."""
        try:
            if want is None:
                self._versions = self._versions or self._fetch_version_list(15)
                want = pick_latest(self._versions, self._channel)
                if not want:
                    raise RuntimeError(f"No {self._channel} versions found.")
                self._latest = want

            if sdk_cache_valid(want):
                self._log_ts(f"SDK {want} armed from library — no download needed", "ok")
                self._ui(lambda v=want: self._arm_sdk(v))
                return

            dl_url = NUGET_DOWNLOAD_URL.format(version=want)
            self._log_ts(f"Downloading SDK {want} ...", "amber")
            self.after(0, lambda: self.fetch_status.config(text=f"  ...  downloading {want}...", fg=AMBER))

            tmp = tempfile.mkdtemp(prefix="dx12_agility_")
            pkg = os.path.join(tmp, f"agility_{want}.nupkg")
            req2 = urllib.request.Request(dl_url, headers={"User-Agent": "DX12UpgradeTool/2.5"})
            with urllib.request.urlopen(req2, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length", 0))
                dl = 0
                with open(pkg, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk: break
                        f.write(chunk); dl += len(chunk)
                        if total > 0:
                            frac = dl/total
                            self.after(0, lambda p=frac: self._draw_dl_bar(p))
                            self.after(0, lambda d=dl, t=total: self.fetch_status.config(
                                text=f"  ...  {d//1024} KB / {t//1024} KB", fg=AMBER))

            self._draw_dl_bar(1.0)
            self._log_ts(f"Download complete: {os.path.getsize(pkg)//1024} KB", "ok")
            self.after(0, lambda: self.fetch_status.config(text="  ...  extracting ALL SDK files...", fg=AMBER))
            latest = want

            # extract into a .part dir, promote atomically on success
            final = sdk_cache_dir(latest)
            ext = final + ".part"
            shutil.rmtree(ext, ignore_errors=True)
            os.makedirs(ext, exist_ok=True)
            found = {}

            # Exact SDK path inside the NuGet package
            SDK_PKG_PATH = "build/native/bin/x64"

            with zipfile.ZipFile(pkg, "r") as zf:
                entries = zf.namelist()
                # Only extract from build/native/bin/x64/
                target_files = [e for e in entries
                                if e.replace("\\", "/").startswith(SDK_PKG_PATH)
                                and not e.endswith("/")]

                if not target_files:
                    # Fallback: try case-insensitive match
                    target_files = [e for e in entries
                                    if SDK_PKG_PATH.lower() in e.replace("\\", "/").lower()
                                    and not e.endswith("/")]

                self._log_ts(f"Package has {len(entries)} entries, "
                             f"{len(target_files)} in {SDK_PKG_PATH}/", "dim")

                seen_lower = set()
                for entry in target_files:
                    bn = os.path.basename(entry)
                    if not bn or bn.lower() in seen_lower: continue
                    seen_lower.add(bn.lower())
                    dest = os.path.join(ext, bn)
                    with zf.open(entry) as s, open(dest, "wb") as d:
                        shutil.copyfileobj(s, d)
                    found[bn] = dest
                    self._log_ts(f"  Extracted: {bn}  <-  {entry}", "ok")

            if not found: raise RuntimeError("No SDK files found in package.")

            shutil.rmtree(final, ignore_errors=True)
            os.replace(ext, final)
            shutil.rmtree(tmp, ignore_errors=True)
            self._log_ts(f"SDK {latest} stored in library "
                         f"({len(found)} files) — kept for future runs", "ok")
            self._ui(lambda v=latest: self._arm_sdk(v))

        except Exception as e:
            self._log_ts(f"FETCH FAILED: {e}", "err")
            self.after(0, lambda: self.fetch_status.config(text=f"  !  {e}", fg=RED_BRIGHT))
            self.after(0, lambda: self.fetch_btn.config(
                text=self._fetch_idle_text(), bg="#1C0A00", fg=AMBER, state="normal"))
            self.after(0, lambda: self._draw_dl_bar(0.0))
        finally:
            self.is_downloading = False
            self.after(0, lambda: self.fetch_btn.config(state="normal"))

    # ══════════════════════════════════════════════════════════════════════════
    #  VERSION PICKER  (the whole NuGet history, DLSS-Swapper style)
    # ══════════════════════════════════════════════════════════════════════════
    def _open_version_picker(self):
        if self.is_downloading or self.is_running:
            return
        win = tk.Toplevel(self)
        win.title("AGILITY SDK VERSIONS  //  VERSACE WATERFALL")
        win.configure(bg=BG)
        win.transient(self)
        w, h = Scale.px(520), Scale.px(560)
        win.geometry(f"{w}x{h}+{self.winfo_rootx() + Scale.px(120)}"
                     f"+{self.winfo_rooty() + Scale.px(120)}")
        tk.Frame(win, bg=RED, height=Scale.px(2)).pack(fill="x")
        tk.Label(win, text="SELECT A VERSION TO ARM",
                 font=_font(10, bold=True), fg=RED_BRIGHT, bg=BG).pack(pady=Scale.px(6))
        tk.Label(win, text="✓ = already in your library (arms instantly, offline)",
                 font=_font(7), fg=WHITE_DIM, bg=BG).pack()

        body = tk.Frame(win, bg=BG)
        body.pack(fill="both", expand=True, padx=Scale.px(10), pady=Scale.px(6))
        lb = tk.Listbox(body, bg="#0A0005", fg=WHITE_BRIGHT, font=_font(9),
                        selectbackground=RED_DIM, selectforeground=WHITE,
                        highlightbackground=BORDER3, highlightthickness=Scale.px(1),
                        relief="flat", activestyle="none")
        lb.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(body, command=lb.yview, bg=BG3, troughcolor=BG,
                          activebackground=RED2)
        sb.pack(side="right", fill="y")
        lb.configure(yscrollcommand=sb.set)

        status = tk.Label(win, text="  loading version index...",
                          font=_font(8), fg=AMBER, bg=BG, anchor="w")
        status.pack(fill="x", padx=Scale.px(10))

        rows = []          # display order -> version string

        def fill(versions):
            if not win.winfo_exists():
                return
            lb.delete(0, "end")
            rows.clear()
            cached = set(sdk_cached_versions())
            lp = pick_latest(versions, "preview")
            ls = pick_latest(versions, "stable")
            for v in sorted(versions, key=semver_key, reverse=True):
                tags = []
                if v == lp: tags.append("LATEST PREVIEW")
                if v == ls: tags.append("LATEST STABLE")
                mark = "✓ " if v in cached else "  "
                pad = " " * max(1, 24 - len(v))
                lb.insert("end", f" {mark}{v}{pad}{'  ·  '.join(tags)}")
                rows.append(v)
                if v in cached:
                    lb.itemconfig("end", foreground=GREEN_GLOW)
                elif tags:
                    lb.itemconfig("end", foreground=AMBER_GLOW)
            status.config(text=f"  {len(versions)} versions  ·  "
                               f"{len(cached)} in library  ·  double-click to arm",
                          fg=WHITE_DIM)

        def load():
            try:
                versions = self._versions or self._fetch_version_list(12)
                self._versions = versions
                self._ui(lambda: fill(versions))
            except Exception:
                cached = sdk_cached_versions()
                if cached:
                    self._ui(lambda: fill(cached))
                    self._ui(lambda: status.config(
                        text="  offline — showing library only", fg=AMBER))
                else:
                    self._ui(lambda: status.config(
                        text="  !  could not reach NuGet and library is empty",
                        fg=RED_BRIGHT))
        threading.Thread(target=load, daemon=True).start()

        def arm(_e=None):
            sel = lb.curselection()
            if not sel or sel[0] >= len(rows):
                return
            version = rows[sel[0]]
            win.destroy()
            self._log_ts(f"Version picked: {version}", "amber")
            self._start_fetch(version)
        lb.bind("<Double-Button-1>", arm)
        win.bind("<Escape>", lambda e: win.destroy())

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=Scale.px(10), pady=Scale.px(8))
        self._btn(bar, "  ARM SELECTED  ", arm, side="right")

    def _fetch_idle_text(self):
        return f"//  FETCH LATEST {self._channel.upper()} SDK FROM NUGET  //"

    def _arm_sdk(self, version):
        """Point the engine at a library-cached SDK version. UI thread only."""
        d = sdk_cache_dir(version)
        try:
            files = sorted(os.listdir(d))
        except OSError as e:
            self._log_ts(f"ARM FAILED: {e}", "err")
            return
        self._sdk_filenames = files
        self._sdk_filenames_lower = {f.lower() for f in files}
        self._armed_version = version
        self.source_path.set(d)
        self.src_entry.config(fg=GREEN)
        self.src_status.config(text=f"  +  armed from library: {d}", fg=GREEN)
        self.sdk_files_label.config(text=f"  SDK files: {', '.join(files)}", fg=WHITE_DIM)
        self.version_label.config(text=f"  [ {version} ]", fg=GREEN)
        self.fetch_status.config(
            text=f"  +  SDK {version} armed — {len(files)} files", fg=GREEN)
        self.fetch_btn.config(
            text=f"//  SDK {version}  ·  {len(files)} FILES  ·  ARMED  //",
            bg="#001A00", fg=GREEN)
        self._draw_dl_bar(1.0)
        # An armed set can contain files the default scan didn't know about —
        # refresh targets rather than wiping the user's grid.
        self._rescan_after_fetch()

    # ══════════════════════════════════════════════════════════════════════════
    #  BROWSE SOURCE
    # ══════════════════════════════════════════════════════════════════════════
    def _browse_source(self):
        p = filedialog.askdirectory(title="Select folder containing SDK files")
        if not p: return
        self.source_path.set(p)
        files = [f for f in os.listdir(p)
                 if os.path.isfile(os.path.join(p, f)) and f.lower().endswith((".dll", ".exe", ".pdb"))]
        if files:
            self._sdk_filenames = files
            self._sdk_filenames_lower = {f.lower() for f in files}
            self.src_status.config(text=f"  +  {len(files)} files found", fg=GREEN)
            self.sdk_files_label.config(text=f"  SDK files: {', '.join(files)}", fg=WHITE_DIM)
            self._log_ts(f"Source (manual): {p} — {len(files)} files", "ok")
            self._clear_checklist()
        else:
            self.src_status.config(text="  !  no DLL/EXE/PDB files found", fg=AMBER)

    # ══════════════════════════════════════════════════════════════════════════
    #  DRIVE DETECTION & APP ROOT
    # ══════════════════════════════════════════════════════════════════════════
    @staticmethod
    def _get_all_drives():
        if sys.platform == "win32":
            return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        return ["/"]

    @staticmethod
    def _detect_app_root(filepath):
        parts = os.path.normpath(filepath).split(os.sep)
        for i, part in enumerate(parts):
            lo = part.lower()
            # steamapps/common/<Game> — the "common" check matters, otherwise
            # steamapps/downloading/... resolves to a bogus root.
            if (lo == "steamapps" and i + 2 < len(parts)
                    and parts[i+1].lower() == "common"):
                return os.sep.join(parts[:i+3])
            if lo in LIBRARY_MARKERS:
                ri = i + LIBRARY_MARKERS[lo] + 1
                if ri <= len(parts): return os.sep.join(parts[:ri])
            if lo in ("program files", "program files (x86)") and i+1 < len(parts):
                return os.sep.join(parts[:i+2])
        if len(parts) >= 4: return os.sep.join(parts[:3])
        return os.path.dirname(filepath)

    # ══════════════════════════════════════════════════════════════════════════
    #  AUTO SCAN
    # ══════════════════════════════════════════════════════════════════════════
    def _auto_scan_drives(self):
        if self.is_scanning or self.is_running: return
        if not self._restore_mode and not self._sdk_filenames:
            self._log_ts("Deep scan without a fetched SDK — using the default "
                         "Agility file set", "dim")
        drives = self._get_all_drives()
        self._log_ts(f"AUTO SCAN — drives: {', '.join(drives)}", "amber")
        self._start_scan(drives)

    def _browse_scan_folder(self):
        if self.is_scanning or self.is_running: return
        title = "Select folder to scan for backups" if self._restore_mode else "Select folder to scan for games"
        p = filedialog.askdirectory(title=title)
        if not p: return
        self._log_ts(f"FOLDER SCAN — {p}", "amber")
        self._start_scan([p])

    def _start_scan(self, roots):
        self.is_scanning = True
        self._last_scan_kind = "deep"
        self._clear_checklist()
        self.auto_scan_btn.config(text="  ⟐  SCANNING...  ", state="disabled")
        self.scan_status.config(text="  ...  scanning...", fg=AMBER)
        threading.Thread(target=self._run_scan, args=(roots,), daemon=True).start()

    def _run_scan(self, roots):
        try:
            spinner = ["⠋","⠙","⠹","⠸","⠼","⠴","⠦","⠧","⠇","⠏"]
            si, sc = [0], [0]
            app_map = {}
            is_rest = self._restore_mode
            sdk_low = self._sdk_filenames_lower or DEFAULT_SDK_LOWER

            for root_dir in roots:
                self._log_ts(f"Scanning: {root_dir}", "dim")
                for dp, dn, fn in os.walk(root_dir, topdown=True, onerror=lambda e: None):
                    dn[:] = [d for d in dn if d.lower() not in SKIP_DIRS]

                    sc[0] += 1; si[0] = (si[0]+1) % len(spinner)
                    if sc[0] % 50 == 0:
                        sp, short, cnt = spinner[si[0]], dp[-60:] if len(dp) > 60 else dp, len(app_map)
                        self.after(0, lambda d=short, s=sc[0], p=sp, c=cnt:
                            self.scan_status.config(text=f"  {p}  {s} folders  ·  {c} apps  ·  {d}", fg=AMBER))
                    for f in fn:
                        hit = False
                        if is_rest:
                            if f.endswith(BACKUP_EXT): hit = True
                        else:
                            if f.lower() in sdk_low: hit = True
                        if hit:
                            fp = os.path.join(dp, f)
                            ar = self._detect_app_root(fp)
                            if ar not in app_map:
                                an = os.path.basename(ar)
                                if not an or an.endswith((":\\", ":")): an = ar
                                app_map[ar] = {"name": an, "root": ar,
                                               "files": [], "game": None}
                            app_map[ar]["files"].append((dp, f))

            for info in app_map.values():
                info["sdk_ver"] = None if is_rest \
                                  else self._probe_sdk_ver(info["files"])
            ta, tf = len(app_map), sum(len(v["files"]) for v in app_map.values())
            mw = "backup" if is_rest else "SDK"
            self._log_ts(f"Scan done — {sc[0]} folders, {ta} apps, {tf} {mw} files", "ok")
            self.after(0, lambda: self._populate_checklist(app_map))
        except Exception as e:
            self._log_ts(f"SCAN ERROR: {e}", "err")
            self.after(0, lambda: self.scan_status.config(text=f"  !  scan failed: {e}", fg=RED_BRIGHT))
        finally:
            self.is_scanning = False
            if self._restore_mode:
                self.after(0, lambda: self.auto_scan_btn.config(
                    text="  ⟐  SCAN ALL DRIVES FOR BACKUPS  ", state="normal"))
            else:
                self.after(0, lambda: self.auto_scan_btn.config(
                    text="  ⟐  AUTO SCAN ALL DRIVES  ", state="normal"))

    def _clear_checklist(self):
        self._scan_gen += 1                  # invalidate in-flight art pipelines
        for w in self._checklist_frame.winfo_children(): w.destroy()
        self._app_targets.clear(); self._checklist_widgets.clear()
        self._icon_images.clear(); self._cards.clear()
        self.app_count_label.config(text="")
        self._paint_filter_btns()
        tk.Label(self._checklist_frame,
            text="\n     No scan results yet.\n"
                 "     SCAN GAME LIBRARY reads Steam / Epic / GOG / Xbox and friends.\n"
                 "     DEEP SCAN walks every drive instead (slower, catches everything).\n",
            font=_font(8), fg=WHITE_FAINT, bg="#050003", anchor="w", justify="left").pack(fill="x", padx=Scale.px(8))

    # ══════════════════════════════════════════════════════════════════════════
    #  GAME LIBRARY SCAN
    # ══════════════════════════════════════════════════════════════════════════
    def _scan_game_library(self):
        """Ask each launcher what it has installed, then look for SDK files
        inside only those folders. Far faster and far more accurate than
        walking every drive."""
        if self.is_scanning or self.is_running: return
        self.is_scanning = True
        self._last_scan_kind = "library"
        self._clear_checklist()
        self.library_btn.config(text="  ▦  READING LAUNCHERS...  ", state="disabled")
        self.scan_status.config(text="  ...  reading launcher manifests...", fg=AMBER)
        self._log_ts("GAME LIBRARY SCAN", "amber")
        threading.Thread(target=self._run_library_scan, daemon=True).start()

    def _run_library_scan(self):
        try:
            def prog(label, n):
                self._ui(lambda l=label, c=n: self.scan_status.config(
                    text=f"  ⟐  {l}...  {c} found", fg=AMBER))

            games = glib.find_games(on_progress=prog)
            self._log_ts(f"Launchers reported {len(games)} game(s)", "ok")

            sdk_low = self._sdk_filenames_lower or DEFAULT_SDK_LOWER
            if not self._sdk_filenames_lower and not self._restore_mode:
                self._log_ts("No SDK fetched yet — scanning for the default "
                             f"Agility set: {', '.join(DEFAULT_SDK_FILES)}", "dim")
            app_map = {}
            for idx, g in enumerate(games):
                self._ui(lambda n=g.name, i=idx, t=len(games):
                         self.scan_status.config(
                             text=f"  ⟐  inspecting {i+1}/{t}  ·  {n[:40]}", fg=AMBER))

                if self._restore_mode:
                    files = glib.find_backup_files(g.install_dir, BACKUP_EXT)
                else:
                    files = glib.find_sdk_files(g.install_dir, sdk_low)

                if not g.exe:
                    g.exe = glib.pick_launch_exe(g.install_dir, g.name)
                g.icon_b64 = self._icons.get(g.exe, Scale.px(44)) if g.exe else None
                g.sdk_files = files

                app_map[g.install_dir] = {
                    "name": g.name, "root": g.install_dir,
                    "files": files, "game": g,
                    "sdk_ver": None if self._restore_mode
                               else self._probe_sdk_ver(files),
                }

            hits = sum(1 for v in app_map.values() if v["files"])
            self._log_ts(f"Library scan done — {len(app_map)} games, "
                         f"{hits} with {'backups' if self._restore_mode else 'SDK files'}",
                         "ok")
            self._ui(lambda: self._populate_checklist(app_map))
            # covers + game/software classification arrive progressively
            threading.Thread(target=self._run_art_pipeline,
                             args=(app_map, self._scan_gen), daemon=True).start()
        except Exception as e:
            self._log_ts(f"LIBRARY SCAN ERROR: {e}", "err")
            self._ui(lambda: self.scan_status.config(text=f"  !  {e}", fg=RED_BRIGHT))
        finally:
            self.is_scanning = False
            self._ui(lambda: self.library_btn.config(
                text="  ▦  SCAN GAME LIBRARY  ", state="normal"))

    @staticmethod
    def _probe_sdk_ver(files):
        """Win32 file version of the game's D3D12Core.dll, as major.minor.patch.
        This is the number shown on the card — the whole sales pitch of the
        tool is the gap between it and the latest."""
        pick = None
        for dp, f in files:
            if f.lower() == "d3d12core.dll":
                pick = (dp, f)
                break
        if not pick and files:
            pick = files[0]
        if not pick:
            return None
        v = glib.file_version(os.path.join(*pick))
        if not v:
            return None
        parts = v.split(".")
        return ".".join(parts[:3]) if len(parts) >= 3 else v

    # ══════════════════════════════════════════════════════════════════════════
    #  ART PIPELINE  (covers + classification, progressive)
    # ══════════════════════════════════════════════════════════════════════════
    def _run_art_pipeline(self, app_map, gen):
        """Worker: resolve Steam appids, classify game vs software, then fetch
        and process cover art. Pushes results onto cards as they land. Bails
        out the moment a newer scan invalidates `gen`."""
        try:
            meta = self._meta
            steam_root = glib._steam_root()
            items = [(k, v) for k, v in app_map.items() if v.get("game")]
            if not items:
                return

            def live():
                return self._alive and self._scan_gen == gen

            # ── appids ────────────────────────────────────────────────────
            aids = {}
            for k, v in items:
                if not live(): return
                g = v["game"]
                aid = (g.app_id if g.launcher == "Steam" and g.app_id
                       else meta.resolve_appid(g.name))
                if aid:
                    aids[k] = str(aid)
                    v["appid"] = str(aid)

            # ── classification ────────────────────────────────────────────
            n_new = n_sw = 0
            for k, v in items:
                if not live(): return
                aid = aids.get(k)
                if not aid:
                    continue
                cached = meta.known_cls(aid)
                v["cls"] = cached if cached else meta.classify(aid)
                if v["cls"] == "software":
                    n_sw += 1
                if not cached:
                    n_new += 1
                    time.sleep(0.12)          # be polite to the store API
            self._log_ts(f"Classified {len(aids)} title(s) — "
                         f"{n_sw} software, {n_new} newly fetched", "ok")
            self._ui(self._classified_refresh)

            # ── covers ────────────────────────────────────────────────────
            need_assets = [aid for k, aid in aids.items()
                           if not meta.cover_cached(aid, steam_root)
                           and not meta.cover_known_missing(aid)]
            assets = meta.prefetch_assets(need_assets) if need_assets else {}

            done = 0
            for k, v in items:
                if not live(): return
                aid = aids.get(k)
                if not aid:
                    continue
                if (meta.cover_known_missing(aid)
                        and not meta.cover_cached(aid, steam_root)):
                    continue
                path, src = meta.cover_jpeg_path(aid, steam_root,
                                                 assets.get(aid))
                if not path:
                    continue
                b64 = cover_art.card_from_file(path, self._card_w,
                                               self._card_h, dim=False)
                if not b64:
                    continue
                v["cover_b64"] = b64
                if not v["files"]:
                    v["cover_dim_b64"] = cover_art.card_from_file(
                        path, self._card_w, self._card_h, dim=True)
                done += 1
                if not live(): return
                self._ui(lambda key=k: self._update_card(key))
            meta.save()
            self._log_ts(f"Cover art ready — {done}/{len(items)} covers", "ok")
            self._ui(self._update_counts)
        except Exception as e:
            self._log_ts(f"ART PIPELINE: {e}", "warn")

    def _rescan_after_fetch(self):
        """After a successful fetch, refresh targets with the full fetched file
        set. Library scans re-run automatically (cheap); a deep scan is too
        expensive to repeat unasked, so it just gets cleared with a hint."""
        if self._last_scan_kind == "library" and not self.is_scanning:
            self._log_ts("Re-scanning library with the fetched SDK file set", "dim")
            self._scan_game_library()
        elif self._app_targets:
            self._clear_checklist()
            self.scan_status.config(
                text="  ·  SDK updated — run your scan again to refresh targets",
                fg=AMBER)

    def _refresh_sdk_versions(self):
        """Re-read each target's D3D12Core.dll version after an upgrade so the
        cards flip from amber (behind) to green (current) — the visible payoff."""
        gen = self._scan_gen
        def work():
            for k, info in list(self._app_targets.items()):
                if self._scan_gen != gen or not self._alive:
                    return
                if info["files"]:
                    info["sdk_ver"] = self._probe_sdk_ver(info["files"])
            self._ui(self._versions_repaint)
        threading.Thread(target=work, daemon=True).start()

    def _versions_repaint(self):
        if not self._app_targets:
            return
        if self._view_mode == "grid":
            for ar in list(self._cards):
                info = self._app_targets.get(ar)
                if info is not None:
                    self._paint_card(ar, info)
        else:
            self._render_targets()
        self._update_counts()

    def _classified_refresh(self):
        """One re-render once classification lands — under the GAMES filter this
        is the moment OBS / Wallpaper Engine / 3DMark drop out of the grid."""
        if self._app_targets:
            self._render_targets()
            self._update_counts()

    def _update_card(self, key):
        info = self._app_targets.get(key)
        if info is not None and key in self._cards:
            self._paint_card(key, info)

    # ══════════════════════════════════════════════════════════════════════════
    #  TARGET RENDERING  (grid of icons  /  compact list)
    # ══════════════════════════════════════════════════════════════════════════
    def _populate_checklist(self, app_map):
        self._app_targets.clear()
        self._checklist_widgets.clear()

        if not app_map:
            for w in self._checklist_frame.winfo_children(): w.destroy()
            mw = "backup" if self._restore_mode else "SDK"
            tk.Label(self._checklist_frame, text=f"\n     No {mw} files found.\n",
                font=_font(8), fg=AMBER, bg="#050003", anchor="w", justify="left").pack(fill="x", padx=Scale.px(8))
            self.scan_status.config(text="  ·  scan complete — nothing found", fg=AMBER)
            self.app_count_label.config(text="0 applications"); return

        for ar, info in sorted(app_map.items(), key=lambda x: x[1]["name"].lower()):
            # Only pre-select entries that actually have something to do.
            info.setdefault("game", None)
            info["var"] = tk.BooleanVar(value=bool(info["files"]))
            self._app_targets[ar] = info

        self._render_targets()
        self._update_counts()
        self.checklist_canvas.yview_moveto(0.0)

    def _render_targets(self):
        for w in self._checklist_frame.winfo_children(): w.destroy()
        self._checklist_widgets.clear()
        self._cards.clear()
        if self._view_mode == "grid":
            self._render_grid()
        else:
            self._render_list()

    def _tile_colors(self, info):
        """Border / accent colour for one target."""
        if not info["files"]:
            return BORDER, WHITE_FAINT
        if info["var"].get():
            return (BLUE_BRIGHT, BLUE_BRIGHT) if self._restore_mode else (GREEN, GREEN)
        return BORDER2, WHITE_DIM

    # ── visibility (filter + search) ────────────────────────────────────────
    def _visible_targets(self):
        """Targets that pass the filter chips and the search box, sorted
        upgradable-first then by name. Unknown classification counts as game —
        hiding a real game on a network hiccup is worse than showing OBS."""
        q = self._search_var.get().strip().lower()
        out = []
        for ar, info in self._app_targets.items():
            cls = info.get("cls") or "game"
            if self._filter_mode == "games" and cls != "game":
                continue
            if self._filter_mode == "software" and cls != "software":
                continue
            if q and q not in info["name"].lower():
                continue
            out.append((ar, info))
        out.sort(key=lambda kv: (0 if kv[1]["files"] else 1,
                                 kv[1]["name"].lower()))
        return out

    def _set_filter(self, mode):
        if mode == self._filter_mode:
            return
        self._filter_mode = mode
        self._paint_filter_btns()
        if self._app_targets:
            self._render_targets()
            self._update_counts()

    def _paint_filter_btns(self):
        counts = {"games": 0, "software": 0, "all": len(self._app_targets)}
        for info in self._app_targets.values():
            cls = info.get("cls") or "game"
            counts["games" if cls == "game" else "software"] += 1
        for mode, b in self._filter_btns.items():
            n = counts[mode]
            label = {"games": "GAMES", "software": "SOFTWARE", "all": "ALL"}[mode]
            txt = f" {label} {n} " if self._app_targets else f" {label} "
            if mode == self._filter_mode:
                b.config(text=txt, bg=RED_DIM, fg=RED_GLOW,
                         highlightbackground=RED2)
            else:
                b.config(text=txt, bg=BG4, fg=WHITE_DIM,
                         highlightbackground=BORDER2)

    def _on_search_changed(self):
        # debounce keystrokes — re-rendering the grid per key is wasteful
        if self._rerender_job:
            try: self.after_cancel(self._rerender_job)
            except (tk.TclError, ValueError): pass
        self._rerender_job = self.after(200, self._search_rerender)

    def _search_rerender(self):
        self._rerender_job = None
        if self._app_targets:
            self._render_targets()
            self._update_counts()

    # ── cover-card grid ─────────────────────────────────────────────────────
    def _render_grid(self):
        cw, chh = self._card_w, self._card_h
        pad = Scale.px(5)
        card_w = cw + pad * 2
        card_h = chh + pad * 2
        cols = max(1, self._grid_cols or 4)

        for i, (ar, info) in enumerate(self._visible_targets()):
            cv = tk.Canvas(self._checklist_frame, width=card_w, height=card_h,
                           bg="#050003", highlightthickness=0, bd=0,
                           cursor="hand2" if info["files"] else "arrow")
            cv.grid(row=i // cols, column=i % cols,
                    padx=Scale.px(4), pady=Scale.px(4))

            ring = cv.create_rectangle(pad - 2, pad - 2, pad + cw + 1, pad + chh + 1,
                                       outline=BORDER, width=Scale.px(2))
            img_item = cv.create_image(pad, pad, anchor="nw")
            fallback = []          # canvas items shown only when no cover art

            handles = {"cv": cv, "ring": ring, "img": img_item,
                       "fallback": fallback, "brackets": [], "pad": pad}
            self._cards[ar] = handles
            self._paint_card(ar, info)

            def click(_e=None, key=ar):
                inf = self._app_targets.get(key)
                if not inf or not inf["files"]:
                    return
                inf["var"].set(not inf["var"].get())
                self._on_toggle()
            cv.bind("<Button-1>", click)
            cv.bind("<Button-3>", lambda e, key=ar: self._card_menu(e, key))
            cv.bind("<Enter>", lambda e, key=ar: self._card_hover(key, True))
            cv.bind("<Leave>", lambda e, key=ar: self._card_hover(key, False))
            self._checklist_widgets.append((cv, ar))

        for c in range(cols):
            self._checklist_frame.grid_columnconfigure(c, weight=0)

    def _paint_card(self, ar, info):
        """Draw / refresh every layer of one card. Idempotent — deletes its own
        decoration tags first, so cover arrival and re-selection both reuse it."""
        h = self._cards.get(ar)
        if not h:
            return
        cv, pad = h["cv"], h["pad"]
        cw, chh = self._card_w, self._card_h
        if not cv.winfo_exists():
            return
        cv.delete("deco")
        for item in h["fallback"]:
            cv.delete(item)
        h["fallback"] = []

        g = info.get("game")
        border, accent = self._tile_colors(info)

        # cover image (already carries scrim/scanlines/rounded corners), else
        # a drawn fallback card with the exe icon
        b64 = info.get("cover_dim_b64") if (not info["files"] and
                                            info.get("cover_dim_b64")) \
              else info.get("cover_b64")
        if b64:
            try:
                img = tk.PhotoImage(data=b64)
                self._icon_images[ar] = img
                cv.itemconfig(h["img"], image=img)
            except tk.TclError:
                b64 = None
        if not b64:
            h["fallback"].append(cv.create_rectangle(
                pad, pad, pad + cw, pad + chh, fill=BG4, outline=BORDER))
            h["fallback"].append(cv.create_rectangle(
                pad, pad + chh - Scale.px(64), pad + cw, pad + chh,
                fill="#08040A", outline=""))
            if g is not None and g.icon_b64:
                try:
                    ic = tk.PhotoImage(data=g.icon_b64)
                    self._icon_images[ar + "|icon"] = ic
                    h["fallback"].append(cv.create_image(
                        pad + cw // 2, pad + int(chh * 0.40), image=ic))
                except tk.TclError:
                    pass
            else:
                h["fallback"].append(cv.create_text(
                    pad + cw // 2, pad + int(chh * 0.40), text="▦",
                    font=_font(22, bold=True), fill=accent))

        # name + status over the baked-in scrim
        name = info["name"]
        if len(name) > 44:
            name = name[:42] + "…"
        cv.create_text(pad + Scale.px(6), pad + chh - Scale.px(20),
                       text=name, anchor="sw", width=cw - Scale.px(12),
                       font=_font(7, bold=True), fill=WHITE_BRIGHT, tags="deco")

        if info["files"]:
            n = len(info["files"])
            status = f"{n} FILE{'S' if n != 1 else ''}"
            ver = info.get("sdk_ver")
            if ver and not self._restore_mode:
                status += f"  ·  SDK {ver}"
            scol = self._ver_chip_color(info)
        else:
            status = "BACKUPS: NONE" if self._restore_mode else "NO DX12 SDK"
            scol = WHITE_FAINT
        cv.create_text(pad + Scale.px(6), pad + chh - Scale.px(7),
                       text=status, anchor="sw",
                       font=_font(6, bold=True), fill=scol, tags="deco")

        # launcher chip (top-left) + software tag (top-right)
        chip = self._launcher_chip(info)
        if chip:
            cv.create_rectangle(pad + Scale.px(4), pad + Scale.px(4),
                                pad + Scale.px(4) + Scale.px(9) * len(chip) + Scale.px(6),
                                pad + Scale.px(17), fill="#050003", outline=BORDER2,
                                tags="deco")
            cv.create_text(pad + Scale.px(7), pad + Scale.px(10), text=chip,
                           anchor="w", font=_font(6, bold=True), fill=WHITE_DIM,
                           tags="deco")
        if (info.get("cls") or "game") == "software":
            cv.create_text(pad + cw - Scale.px(6), pad + Scale.px(10),
                           text="SOFTWARE", anchor="e",
                           font=_font(6, bold=True), fill=AMBER_DIM, tags="deco")

        self._paint_card_state(ar, info)

    def _paint_card_state(self, ar, info):
        """Selection ring + corner brackets only — cheap enough to run on every
        toggle and every pulse frame."""
        h = self._cards.get(ar)
        if not h or not h["cv"].winfo_exists():
            return
        cv, pad = h["cv"], h["pad"]
        cw, chh = self._card_w, self._card_h
        border, _ = self._tile_colors(info)
        cv.itemconfig(h["ring"], outline=border)
        for b in h["brackets"]:
            cv.delete(b)
        h["brackets"] = []
        if info["files"] and info["var"].get():
            L = Scale.px(14)
            x0, y0 = pad - 2, pad - 2
            x1, y1 = pad + cw + 1, pad + chh + 1
            w = Scale.px(3)
            for pts in ((x0, y0 + L, x0, y0, x0 + L, y0),
                        (x1 - L, y0, x1, y0, x1, y0 + L),
                        (x1, y1 - L, x1, y1, x1 - L, y1),
                        (x0 + L, y1, x0, y1, x0, y1 - L)):
                h["brackets"].append(cv.create_line(*pts, fill=border, width=w))

    def _card_hover(self, ar, entering):
        info = self._app_targets.get(ar)
        h = self._cards.get(ar)
        if not info or not h or not h["cv"].winfo_exists():
            return
        if entering and info["files"]:
            h["cv"].itemconfig(h["ring"], outline=WHITE_DIM)
        else:
            border, _ = self._tile_colors(info)
            h["cv"].itemconfig(h["ring"], outline=border)

    # ── per-game actions (right-click a card or list row) ───────────────────
    def _card_menu(self, event, key):
        info = self._app_targets.get(key)
        if info is None or self.is_running or self.is_scanning:
            return
        m = tk.Menu(self, tearoff=0, bg=BG3, fg=WHITE_BRIGHT, font=_font(8),
                    activebackground=RED_DIM, activeforeground=WHITE,
                    bd=0, relief="flat")
        name = info["name"][:34]
        if info["files"] and not self._restore_mode and self._sdk_filenames:
            m.add_command(label=f"⟢  UPGRADE ONLY:  {name}",
                          command=lambda: self._single_upgrade(key))
        m.add_command(label=f"⟲  RESTORE ONLY:  {name}",
                      command=lambda: self._single_restore(key))
        m.add_separator()
        m.add_command(label="⌗  OPEN INSTALL FOLDER",
                      command=lambda: self._open_game_folder(key))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _open_game_folder(self, key):
        info = self._app_targets.get(key)
        if info:
            try:
                os.startfile(info["root"])
            except OSError as e:
                self._log_ts(f"Could not open folder: {e}", "warn")

    def _single_upgrade(self, key):
        info = self._app_targets.get(key)
        if info is None or not info["files"] or self.is_running:
            return
        src = self.source_path.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("No SDK Armed", "Fetch or pick an SDK version first.")
            return
        ver = self._armed_version or "?"
        if not messagebox.askyesno("Upgrade One Game",
                f"{info['name']}\n\nReplace {len(info['files'])} file(s) with "
                f"SDK {ver}?\nOriginals are backed up first.", icon="question"):
            return
        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(state="disabled")
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts(f"SINGLE UPGRADE — {info['name']}", "header")
        threading.Thread(target=self._run_upgrade,
                         args=(src, {key: info}), daemon=True).start()

    def _single_restore(self, key):
        info = self._app_targets.get(key)
        if info is None or self.is_running:
            return
        baks = glib.find_backup_files(info["root"], BACKUP_EXT)
        if not baks:
            messagebox.showinfo("No Backups",
                f"{info['name']}\n\nNo .vw_backup files here — nothing to restore.")
            return
        if not messagebox.askyesno("Restore One Game",
                f"{info['name']}\n\nPut back {len(baks)} original file(s)?",
                icon="question"):
            return
        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(state="disabled")
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts(f"SINGLE RESTORE — {info['name']}", "blue")
        sel = {key: {"name": info["name"], "root": info["root"], "files": baks}}
        threading.Thread(target=self._run_restore, args=(sel,), daemon=True).start()

    def _launcher_chip(self, info):
        g = info.get("game")
        if g is None:
            return "SCAN"
        return {"Steam": "STEAM", "Epic": "EPIC", "GOG": "GOG",
                "Ubisoft": "UBI", "EA": "EA", "Battle.net": "BNET",
                "Riot": "RIOT", "Xbox": "XBOX", "Installed": "PC",
                "Folder": "DIR"}.get(g.launcher, g.launcher.upper()[:5])

    def _ver_chip_color(self, info):
        """Colour the game's current SDK version against the channel latest."""
        ver, latest = info.get("sdk_ver"), self._latest
        if not ver:
            return WHITE_DIM
        if not latest:
            return AMBER
        try:
            cur = tuple(int(x) for x in ver.split(".")[:2])
            new = tuple(int(x) for x in latest.split("-")[0].split(".")[:2])
        except ValueError:
            return WHITE_DIM
        if cur >= new:
            return GREEN_GLOW
        return AMBER

    def _render_list(self):
        for ar, info in self._visible_targets():
            border, accent = self._tile_colors(info)
            row = tk.Frame(self._checklist_frame, bg="#050003")
            row.pack(fill="x", padx=Scale.px(4), pady=Scale.px(1))

            cb = tk.Checkbutton(row, variable=info["var"], bg="#050003", fg=accent,
                selectcolor="#0A0005", activebackground="#050003",
                activeforeground=accent, highlightthickness=0, bd=0,
                font=_font(9, bold=True), text=f"  {info['name']}", anchor="w",
                command=self._on_toggle)
            cb.pack(side="left", padx=Scale.px(4))
            for w in (row, cb):
                w.bind("<Button-3>", lambda e, key=ar: self._card_menu(e, key))
            if (info.get("cls") or "game") == "software":
                tk.Label(row, text="SOFTWARE", font=_font(6, bold=True),
                    fg=AMBER_DIM, bg="#050003").pack(side="left", padx=Scale.px(4))

            fc = len(info["files"])
            txt = (f"{fc} file{'s' if fc != 1 else ''}") if fc else "no dx12 sdk"
            tk.Label(row, text=txt, font=_font(7, bold=True),
                fg=accent if fc else WHITE_FAINT, bg="#050003").pack(side="right", padx=Scale.px(6))
            if fc and info.get("sdk_ver"):
                tk.Label(row, text=f"SDK {info['sdk_ver']}", font=_font(7, bold=True),
                    fg=self._ver_chip_color(info), bg="#050003").pack(side="right", padx=Scale.px(6))

            dp = ar if len(ar) <= 50 else "..." + ar[-47:]
            tk.Label(row, text=dp, font=_font(7), fg=WHITE_FAINT, bg="#050003").pack(side="right", padx=Scale.px(4))

            tk.Frame(self._checklist_frame, bg=BORDER, height=1).pack(fill="x")
            self._checklist_widgets.append((row, ar))

    def _on_toggle(self):
        """Repaint selection state without rebuilding the whole view."""
        if self._view_mode == "grid":
            for _cv, ar in self._checklist_widgets:
                info = self._app_targets.get(ar)
                if info is not None:
                    self._paint_card_state(ar, info)
        self._update_counts()

    def _update_counts(self):
        visible = self._visible_targets()
        total = len(visible)
        hidden = len(self._app_targets) - total
        sel = [v for _k, v in visible if v["var"].get()]
        tf = sum(len(v["files"]) for v in sel)
        upgradable = sum(1 for _k, v in visible if v["files"])
        mw = "restore" if self._restore_mode else "upgrade"
        hid = f"  ·  {hidden} hidden" if hidden else ""
        self.app_count_label.config(
            text=f"{len(sel)}/{total} selected  ·  {tf} files to {mw}{hid}")
        col = BLUE_BRIGHT if self._restore_mode else GREEN
        self.scan_status.config(
            text=f"  +  {total} shown  ·  "
                 f"{upgradable} with {'backups' if self._restore_mode else 'a DX12 Agility SDK'}{hid}",
            fg=col)
        self._paint_filter_btns()

    def _on_checklist_resize(self, event):
        self.checklist_canvas.itemconfig(self._cl_win_id, width=event.width)
        if self._view_mode != "grid":
            return
        tile_w = self._card_w + Scale.px(18)
        cols = max(1, event.width // tile_w)
        if cols != self._grid_cols:
            self._grid_cols = cols
            if self._app_targets:
                self._render_targets()

    def _toggle_view(self):
        self._view_mode = "list" if self._view_mode == "grid" else "grid"
        self.view_btn.config(text=" ▦ GRID " if self._view_mode == "list" else " ☰ LIST ")
        if self._app_targets:
            self._render_targets()

    def _select_all(self):
        for _k, i in self._visible_targets():
            if i["files"]: i["var"].set(True)
        self._on_toggle()

    def _deselect_all(self):
        for _k, i in self._visible_targets():
            i["var"].set(False)
        self._on_toggle()

    # ══════════════════════════════════════════════════════════════════════════
    #  RESTORE TOGGLE
    # ══════════════════════════════════════════════════════════════════════════
    def _toggle_restore_mode(self):
        self._restore_mode = not self._restore_mode
        self._clear_checklist()
        if self._restore_mode:
            self.restore_toggle.config(text=" ⟲  RESTORE MODE: ON ", bg=BLUE2, fg=WHITE,
                highlightbackground=BLUE_BRIGHT)
            self.run_btn.config(bg=BLUE2, fg=WHITE, text="  EXECUTE GLOBAL RESTORE  ")
            self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg=BLUE_BRIGHT, fg="#000000"))
            self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg=BLUE2, fg=WHITE))
            # Update auto scan button for restore mode
            self.auto_scan_btn.config(text="  ⟐  SCAN ALL DRIVES FOR BACKUPS  ",
                bg=BLUE_DIM, fg=BLUE_BRIGHT,
                activebackground=BLUE_BRIGHT, activeforeground="#000000",
                highlightbackground=BLUE2)
            self.auto_scan_btn.bind("<Enter>",
                lambda e: self.auto_scan_btn.config(bg=BLUE_BRIGHT, fg="#000000"))
            self.auto_scan_btn.bind("<Leave>",
                lambda e: self.auto_scan_btn.config(bg=BLUE_DIM, fg=BLUE_BRIGHT))
            self.library_btn.config(text="  ▦  SCAN LIBRARY FOR BACKUPS  ",
                bg=BLUE_DIM, fg=BLUE_BRIGHT, activebackground=BLUE_BRIGHT,
                activeforeground="#000000", highlightbackground=BLUE2)
            self.library_btn.bind("<Enter>",
                lambda e: self.library_btn.config(bg=BLUE_BRIGHT, fg="#000000"))
            self.library_btn.bind("<Leave>",
                lambda e: self.library_btn.config(bg=BLUE_DIM, fg=BLUE_BRIGHT))
            self.scan_status.config(
                text="  ·  RESTORE MODE — scan to find .vw_backup files",
                fg=BLUE)
            self._log_ts("RESTORE MODE ENABLED — scan drives to find backups", "blue")
        else:
            self.restore_toggle.config(text=" ⟲  RESTORE MODE: OFF ", bg=BG3, fg=WHITE_DIM,
                highlightbackground=BORDER2)
            self.run_btn.config(bg="#001800", fg=GREEN, text="  EXECUTE GLOBAL UPGRADE  ")
            self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg=GREEN, fg="#000000"))
            self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#001800", fg=GREEN))
            # Reset auto scan button to upgrade mode
            self.auto_scan_btn.config(text="  ⟐  AUTO SCAN ALL DRIVES  ",
                bg="#1C0A00", fg=AMBER,
                activebackground=AMBER, activeforeground="#000000",
                highlightbackground=AMBER_DIM)
            self.auto_scan_btn.bind("<Enter>",
                lambda e: self.auto_scan_btn.config(bg=AMBER, fg="#000000"))
            self.auto_scan_btn.bind("<Leave>",
                lambda e: self.auto_scan_btn.config(bg="#1C0A00", fg=AMBER))
            self.library_btn.config(text="  ▦  SCAN GAME LIBRARY  ",
                bg="#001A0A", fg=GREEN, activebackground=GREEN,
                activeforeground="#000000", highlightbackground=GREEN_DIM)
            self.library_btn.bind("<Enter>",
                lambda e: self.library_btn.config(bg=GREEN, fg="#000000"))
            self.library_btn.bind("<Leave>",
                lambda e: self.library_btn.config(bg="#001A0A", fg=GREEN))
            msg = (f"  ·  {len(self._sdk_filenames)} SDK files loaded — scan for targets"
                   if self._sdk_filenames else
                   "  ·  SCAN GAME LIBRARY reads your launchers — no SDK needed")
            self.scan_status.config(text=msg, fg=WHITE_FAINT)
            self._log_ts("RESTORE MODE DISABLED", "dim")

    # ══════════════════════════════════════════════════════════════════════════
    #  UPGRADE / RESTORE ENGINE
    # ══════════════════════════════════════════════════════════════════════════
    def _start_upgrade(self):
        if self.is_running or self.is_downloading or self.is_scanning: return

        # WYSIWYG: only entries that are visible under the current filter and
        # search can execute. A hidden-but-still-checked card (e.g. 3DMark after
        # the GAMES filter kicks in) must never be silently included.
        selected = {r: i for r, i in self._visible_targets() if i["var"].get()}
        if not selected:
            messagebox.showerror("No Targets", "No applications selected.\n"
                "Use AUTO SCAN, then check targets.")
            return

        tf = sum(len(i["files"]) for i in selected.values())
        names = ", ".join(i["name"] for i in list(selected.values())[:5])
        if len(selected) > 5: names += f" ... +{len(selected)-5} more"

        if self._restore_mode:
            if not messagebox.askyesno("Confirm Restore",
                    f"RESTORE {tf} backup(s) across {len(selected)} app(s):\n\n{names}\n\nProceed?",
                    icon="warning"): return
            self.is_running = True
            self.total_found = self.total_replaced = self._skipped = 0
            self.run_btn.config(text="  ⠿  RESTORING  ·  DO NOT CLOSE  ⠿  ", bg=BLUE_DIM, fg=BLUE2, state="disabled")
            self._draw_progress(0.0)
            for w in (self.stat_found, self.stat_replaced, self.stat_skipped): w.config(text="0", fg=BLUE)
            self._log("  ─────────────────────────────────────────────────────", "dim")
            self._log_ts("RESTORE INITIATED", "blue")
            self._log_ts(f"Apps: {len(selected)}  ·  Files: {tf}", "accent")
            threading.Thread(target=self._run_restore, args=(selected,), daemon=True).start()
            return

        src = self.source_path.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("Source Missing", "Fetch or select source (Step 01).")
            return
        ver = self.version_label.cget("text").strip()
        if not messagebox.askyesno("Confirm Upgrade",
                f"REPLACE {tf} file(s) across {len(selected)} app(s):\n\n{names}\n\n"
                f"SDK: {ver}\nOriginals backed up as {BACKUP_EXT}\n\nProceed?",
                icon="warning"): return

        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(text="  ⠿  UPGRADING  ·  DO NOT CLOSE  ⠿  ", bg="#001200", fg="#003300", state="disabled")
        self._draw_progress(0.0)
        for w in (self.stat_found, self.stat_replaced, self.stat_skipped): w.config(text="0", fg=RED)
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts("UPGRADE INITIATED", "header")
        self._log_ts(f"SDK: {ver}  ·  Apps: {len(selected)}  ·  Files: {tf}", "accent")
        threading.Thread(target=self._run_upgrade, args=(src, selected), daemon=True).start()

    def _run_upgrade(self, src, sel):
        try:
            flat = [(ar, info["name"], dp, fn) for ar, info in sel.items() for dp, fn in info["files"]]
            total = len(flat)
            self.total_found = total
            self.after(0, lambda: self.stat_found.config(text=str(total), fg=RED_BRIGHT))
            self._log_ts(f"Processing {total} files across {len(sel)} apps...", "header")

            sdk_ver = self._armed_version or self._latest or "unknown"
            src_sha = {}          # source path -> sha1, computed once
            replaced = skipped = backed_up = arch_skips = orphaned = 0
            cur_app = ""
            for i, (ar, an, dp, fn) in enumerate(flat):
                if an != cur_app:
                    cur_app = an; self._log_ts(f"  APP   {an}", "accent")
                    self._ui(lambda n=an: self.prog_label.config(text=f"Upgrading: {n}", fg=WHITE_DIM))

                dest = os.path.join(dp, fn)
                sf = os.path.join(src, fn)
                bak = dest + BACKUP_EXT

                if not os.path.isfile(sf):
                    # case-insensitive fallback
                    sf = None
                    for sdk_f in self._sdk_filenames:
                        if sdk_f.lower() == fn.lower():
                            c = os.path.join(src, sdk_f)
                            if os.path.isfile(c): sf = c; break
                    if not sf:
                        self._log_ts(f"  SKIP  {dest}", "warn"); skipped += 1; continue

                # ── architecture guard ─────────────────────────────────────
                # Titles like 3DMark ship an ARM64 copy of D3D12Core.dll beside
                # the x64 one. Matching on filename alone would drop an x64 DLL
                # onto the ARM64 path and corrupt it.
                dest_mach = glib.pe_machine(dest)
                src_mach = glib.pe_machine(sf)
                if dest_mach and src_mach and dest_mach != src_mach:
                    self._log_ts(
                        f"  ARCH  {dest} — target is "
                        f"{glib.MACHINE_NAMES.get(dest_mach, hex(dest_mach))}, "
                        f"SDK is {glib.MACHINE_NAMES.get(src_mach, hex(src_mach))}",
                        "warn")
                    arch_skips += 1; skipped += 1
                    self._ui(lambda f=(i+1)/total: self._draw_progress(f))
                    continue

                try:
                    if not os.path.isfile(bak):
                        cur_sha = sha1_of(dest)
                        if self._manifest.is_tool_installed(dest, cur_sha):
                            # This file is one of ours from an earlier run and
                            # its backup is gone. Backing it up now would record
                            # an upgraded DLL as the "original" forever.
                            self._log_ts(
                                f"  KEEP  {dest} — already upgraded, backup missing; "
                                f"not overwriting backup", "warn")
                            orphaned += 1
                        else:
                            shutil.copy2(dest, bak); backed_up += 1
                            self._log_ts(f"  BAK   {bak}", "accent")

                    if sf not in src_sha:
                        src_sha[sf] = sha1_of(sf)
                    shutil.copy2(sf, dest); replaced += 1
                    self._manifest.record(dest, src_sha[sf], sdk_ver)
                    self._log_ts(f"  DONE  {dest}", "ok")
                except PermissionError:
                    self._log_ts(f"  DENY  {dest}", "err"); skipped += 1
                except Exception as ex:
                    self._log_ts(f"  ERR   {dest} — {ex}", "err"); skipped += 1

                frac = (i+1)/total
                self._ui(lambda f=frac: self._draw_progress(f))
                self._ui(lambda r=replaced: self.stat_replaced.config(text=str(r), fg=RED_BRIGHT))
                self._ui(lambda s=skipped: self.stat_skipped.config(text=str(s), fg=AMBER if s else RED_BRIGHT))

            self._manifest.save()
            if arch_skips:
                self._log_ts(f"  {arch_skips} file(s) skipped on architecture mismatch", "warn")
            if orphaned:
                self._log_ts(f"  {orphaned} file(s) have no surviving original backup", "warn")
            self.total_replaced, self._skipped, self._backed_up = replaced, skipped, backed_up
            self._finish(True)
        except Exception as e:
            self._log_ts(f"CRITICAL: {e}", "err"); self._finish(False)

    def _run_restore(self, sel):
        try:
            flat = [(ar, info["name"], dp, fn) for ar, info in sel.items() for dp, fn in info["files"]]
            total = len(flat)
            self.total_found = total
            self.after(0, lambda: self.stat_found.config(text=str(total), fg=BLUE_BRIGHT))
            self._log_ts(f"Restoring {total} files across {len(sel)} apps...", "blue")

            replaced = skipped = 0
            cur_app = ""
            for i, (ar, an, dp, fn) in enumerate(flat):
                if an != cur_app:
                    cur_app = an; self._log_ts(f"  APP   {an}", "accent")
                    self.after(0, lambda n=an: self.prog_label.config(text=f"Restoring: {n}", fg=BLUE))

                bp = os.path.join(dp, fn)
                orig = fn[:-len(BACKUP_EXT)] if fn.endswith(BACKUP_EXT) else fn
                dest = os.path.join(dp, orig)

                try:
                    shutil.copy2(bp, dest)
                except PermissionError:
                    self._log_ts(f"  DENY  {dest}", "err"); skipped += 1
                except Exception as ex:
                    self._log_ts(f"  ERR   {dest} — {ex}", "err"); skipped += 1
                else:
                    # The copy is what matters. Removing the backup is cleanup:
                    # if it fails, the restore still succeeded, and the stale
                    # backup must not be mistaken for a factory original later.
                    replaced += 1
                    self._manifest.forget(dest)
                    self._log_ts(f"  REST  {dest}", "ok")
                    try:
                        os.remove(bp)
                    except OSError as ex:
                        self._log_ts(f"  WARN  restored, but backup remains: {bp} ({ex})",
                                     "warn")

                frac = (i+1)/total
                self._ui(lambda f=frac: self._draw_progress(f))
                self._ui(lambda r=replaced: self.stat_replaced.config(text=str(r), fg=BLUE_BRIGHT))
                self._ui(lambda s=skipped: self.stat_skipped.config(text=str(s), fg=AMBER if s else BLUE_BRIGHT))

            self._manifest.save()
            self.total_replaced, self._skipped, self._backed_up = replaced, skipped, 0
            self._finish(True, restore=True)
        except Exception as e:
            self._log_ts(f"CRITICAL: {e}", "err"); self._finish(False)

    def _finish(self, success, restore=False):
        self.is_running = False
        self.after(0, self._on_finish, success, restore)

    def _on_finish(self, success, restore=False):
        if self._restore_mode:
            self.run_btn.config(text="  EXECUTE GLOBAL RESTORE  ", bg=BLUE2, fg=WHITE, state="normal")
            self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg=BLUE_BRIGHT, fg="#000000"))
            self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg=BLUE2, fg=WHITE))
        else:
            self.run_btn.config(text="  EXECUTE GLOBAL UPGRADE  ", bg="#001800", fg=GREEN, state="normal")
            self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg=GREEN, fg="#000000"))
            self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#001800", fg=GREEN))

        bak = getattr(self, "_backed_up", 0)
        if success:
            self._draw_progress(1.0)
            if restore:
                self.prog_label.config(
                    text=f"RESTORE COMPLETE  ·  {self.total_replaced} restored  /  {self._skipped} skipped",
                    fg=BLUE_BRIGHT)
                self._log("  ─────────────────────────────────────────────────────", "dim")
                self._log_ts("RESTORE COMPLETE", "blue")
                self._log_ts(f"  Restored : {self.total_replaced}", "ok")
                self._log_ts(f"  Skipped  : {self._skipped}", "warn" if self._skipped else "dim")
                self._log_ts("// VERSACE WATERFALL", "credit")
                self._log("  ─────────────────────────────────────────────────────", "dim")
                messagebox.showinfo("Restore Complete",
                    f"Restored: {self.total_replaced}\nSkipped: {self._skipped}\n\n// VERSACE WATERFALL")
                self._log_ts("Backups consumed — scan again to refresh the list", "dim")
                if not self._restore_mode:
                    # single-game restore from the normal view: re-probe so the
                    # card's version chip reflects the factory original again
                    self._refresh_sdk_versions()
            else:
                self.prog_label.config(
                    text=f"COMPLETE  ·  {self.total_replaced} replaced  ·  {bak} backed up  ·  {self._skipped} skipped",
                    fg=GREEN_GLOW)
                self._log("  ─────────────────────────────────────────────────────", "dim")
                self._log_ts("UPGRADE COMPLETE", "header")
                self._log_ts(f"  Replaced : {self.total_replaced}", "ok")
                self._log_ts(f"  Backed up: {bak}", "accent")
                self._log_ts(f"  Skipped  : {self._skipped}", "warn" if self._skipped else "dim")
                self._log_ts("// VERSACE WATERFALL", "credit")
                self._log("  ─────────────────────────────────────────────────────", "dim")
                messagebox.showinfo("Upgrade Complete",
                    f"Replaced: {self.total_replaced}\nBacked up: {bak}\nSkipped: {self._skipped}\n\n// VERSACE WATERFALL")
                self._refresh_sdk_versions()
        else:
            self._draw_progress(0.0)
            self.prog_label.config(text="OPERATION FAILED — see log", fg=RED_BRIGHT)

    # ══════════════════════════════════════════════════════════════════════════
    #  CLEANUP
    # ══════════════════════════════════════════════════════════════════════════
    def _on_close(self):
        if self.is_running:
            if not messagebox.askyesno(
                    "Operation In Progress",
                    "An upgrade or restore is still running.\n\n"
                    "Quitting now leaves it partially applied — re-running "
                    "finishes the job safely.\n\nQuit anyway?", icon="warning"):
                return
        # Stop the animation loops before the widgets go away, otherwise each
        # one re-arms itself against a destroyed window.
        self._alive = False
        try:
            self._manifest.save()
        except Exception:
            pass
        self.destroy()

    def destroy(self):
        self._alive = False
        if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
            try: shutil.rmtree(self._temp_sdk_dir)
            except OSError: pass
        try:
            super().destroy()
        except tk.TclError:
            pass


if __name__ == "__main__":
    app = DX12Tool()
    app.mainloop()
