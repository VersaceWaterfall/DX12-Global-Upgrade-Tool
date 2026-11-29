import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import threading
import os
import sys
import shutil
import time
import random
import tempfile
import zipfile
import json
import urllib.request
import urllib.error

# ─── DPI FIX ──────────────────────────────────────────────────────────────────
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

# ─── TARGETS ──────────────────────────────────────────────────────────────────
TARGET_FILES = ["D3D12Core.dll", "d3d12SDKLayers.dll"]
NUGET_VERSIONS_URL = "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/index.json"
NUGET_DOWNLOAD_URL = "https://www.nuget.org/api/v2/package/Microsoft.Direct3D.D3D12/{version}"

# ─── PALETTE ──────────────────────────────────────────────────────────────────
BG           = "#080608"
BG2          = "#0F0A0A"
BG3          = "#140C0C"
RED          = "#CC1111"
RED2         = "#991010"
RED_BRIGHT   = "#FF2222"
RED_DIM      = "#4A0A0A"
AMBER        = "#C8820A"
WHITE        = "#E8DDD0"
WHITE_DIM    = "#7A6E65"
WHITE_FAINT  = "#3A3330"
GREEN        = "#2ECC50"
BORDER2      = "#3D1515"

FONT_SMALL   = ("Courier New", 8)
FONT_LOG     = ("Courier New", 8)
FONT_BRAND   = ("Courier New", 9,  "bold")
FONT_CREDIT  = ("Courier New", 15, "bold")
FONT_LABEL   = ("Courier New", 10, "bold")


def get_resource_path(filename):
    """Get path to bundled resource (works for PyInstaller and dev)."""
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


class DX12Tool(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("DirectX 12 Global Upgrade Tool  //  VERSACE WATERFALL")
        self.geometry("860x750")
        self.minsize(860, 720)
        self.configure(bg=BG)
        self.resizable(True, True)

        # set window icon from bundled medusa.ico
        try:
            ico = get_resource_path("medusa.ico")
            if os.path.exists(ico):
                self.iconbitmap(default=ico)
        except Exception:
            pass

        # fix close button — prevent reopen bug
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.source_path    = tk.StringVar(value="")
        self.target_path    = tk.StringVar(value="")
        self.is_running     = False
        self.is_downloading = False
        self.total_found    = 0
        self.total_replaced = 0
        self._skipped       = 0
        self._progress      = 0.0
        self._sdk_version   = tk.StringVar(value="")
        self._static_chars  = list("!@#$%^&*<>?/\\|[]{}~`01")
        self._temp_sdk_dir  = None

        self._build_ui()
        self._animate_noise()
        self._animate_scan()
        # auto-check latest version on startup (no download, just show)
        threading.Thread(target=self._startup_version_check, daemon=True).start()

    # ──────────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        tk.Frame(self, bg=RED2, height=3).pack(fill="x")

        # ── HEADER ────────────────────────────────────────────────────────────
        header = tk.Frame(self, bg=BG2)
        header.pack(fill="x")

        self.noise_canvas = tk.Canvas(header, height=10, bg=BG2, highlightthickness=0)
        self.noise_canvas.pack(fill="x")

        tk.Label(header, text="V E R S A C E   W A T E R F A L L",
                 font=FONT_CREDIT, fg=RED, bg=BG2).pack(pady=2)
        tk.Label(header, text="p r e s e n t s",
                 font=("Courier New", 7, "italic"), fg=WHITE_DIM, bg=BG2).pack()
        tk.Frame(header, bg=RED2, height=1).pack(fill="x", pady=2)
        tk.Label(header,
                 text="D I R E C T X  12  G L O B A L  U P G R A D E  T O O L",
                 font=("Courier New", 15, "bold"), fg=WHITE, bg=BG2).pack(pady=2)
        tk.Label(header,
                 text="DIRECTX 12 AGILITY SDK  .  LATEST PREVIEW  .  GLOBAL DLL INJECTOR",
                 font=("Courier New", 7), fg=WHITE_DIM, bg=BG2).pack(pady=1)
        self.scan_canvas = tk.Canvas(header, height=6, bg=BG2, highlightthickness=0)
        self.scan_canvas.pack(fill="x", pady=1)

        tk.Frame(self, bg=RED, height=2).pack(fill="x")

        body = tk.Frame(self, bg=BG, padx=16, pady=3)
        body.pack(fill="both", expand=True)

        # ── STEP 01 ───────────────────────────────────────────────────────────
        self._section_label(body, "01", "SOURCE  —  latest Agility SDK")

        fetch_outer = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        fetch_outer.pack(fill="x", pady=2)

        # version row: label | green version | checked time | [↻ REFRESH]
        badge_row = tk.Frame(fetch_outer, bg=BG3)
        badge_row.pack(fill="x", padx=8, pady=4)

        tk.Label(badge_row, text="Latest Preview SDK:",
                 font=FONT_SMALL, fg=WHITE_DIM, bg=BG3).pack(side="left")

        self.version_label = tk.Label(badge_row,
                                       text="  [ checking... ]",
                                       font=("Courier New", 9, "bold"),
                                       fg=AMBER, bg=BG3)
        self.version_label.pack(side="left", padx=4)

        self.checked_label = tk.Label(badge_row, text="",
                                       font=("Courier New", 7),
                                       fg=WHITE_FAINT, bg=BG3)
        self.checked_label.pack(side="left", padx=4)

        self.refresh_btn = tk.Button(badge_row,
                                      text=" ↻ REFRESH ",
                                      font=("Courier New", 8, "bold"),
                                      bg=RED_DIM, fg=RED_BRIGHT,
                                      activebackground=RED_BRIGHT, activeforeground=BG,
                                      relief="flat", bd=0, padx=6, pady=2,
                                      cursor="hand2",
                                      command=self._manual_version_check,
                                      highlightbackground=RED2,
                                      highlightthickness=1)
        self.refresh_btn.pack(side="right", padx=4)
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.config(bg=RED2, fg=WHITE))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.config(bg=RED_DIM, fg=RED_BRIGHT))

        # FETCH button
        self.fetch_btn = tk.Button(fetch_outer,
                                    text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                                    font=("Courier New", 10, "bold"),
                                    bg="#1A0A00", fg=AMBER,
                                    activebackground=AMBER, activeforeground=BG,
                                    relief="flat", bd=0, pady=8,
                                    cursor="hand2",
                                    command=self._start_fetch)
        self.fetch_btn.pack(fill="x", padx=8, pady=2)
        self.fetch_btn.bind("<Enter>", lambda e: self.fetch_btn.config(bg=AMBER, fg=BG))
        self.fetch_btn.bind("<Leave>", lambda e: self.fetch_btn.config(bg="#1A0A00", fg=AMBER))

        self.dl_canvas = tk.Canvas(fetch_outer, height=12, bg=BG3, highlightthickness=0)
        self.dl_canvas.pack(fill="x", padx=8)
        self.dl_canvas.bind("<Configure>",
                             lambda e: self._draw_dl_bar(self._dl_progress if hasattr(self, "_dl_progress") else 0.0))

        self.fetch_status = tk.Label(fetch_outer,
                                      text="  -  click FETCH to download latest preview DLLs",
                                      font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.fetch_status.pack(fill="x", padx=8, pady=2)

        tk.Label(fetch_outer, text="— OR select folder manually —",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG3).pack(pady=1)

        r1 = tk.Frame(fetch_outer, bg=BG3)
        r1.pack(fill="x", padx=8, pady=2)
        self.src_entry = tk.Entry(r1, textvariable=self.source_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.src_entry.pack(side="left", fill="x", expand=True, ipady=3)
        self._btn(r1, " BROWSE ", self._browse_source, side="left", padx=5)
        self.src_status = tk.Label(fetch_outer, text="  -  awaiting source path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.src_status.pack(fill="x", padx=8, pady=2)

        # ── STEP 02 ───────────────────────────────────────────────────────────
        self._section_label(body, "02", "TARGET  —  drive or folder to scan")

        s2 = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        s2.pack(fill="x", pady=2)
        r2 = tk.Frame(s2, bg=BG3)
        r2.pack(fill="x", padx=8, pady=4)
        self.tgt_entry = tk.Entry(r2, textvariable=self.target_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.tgt_entry.pack(side="left", fill="x", expand=True, ipady=3)
        self._btn(r2, " BROWSE ", self._browse_target, side="left", padx=5)
        self.tgt_status = tk.Label(s2, text="  -  awaiting target path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.tgt_status.pack(fill="x", padx=8, pady=2)

        # ── EXECUTE BUTTON — always visible right here ────────────────────────
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=4)
        self.run_btn = tk.Button(body,
                                  text="  EXECUTE GLOBAL UPGRADE  ",
                                  font=("Courier New", 13, "bold"),
                                  bg="#0A2A0A", fg="#00FF66",
                                  activebackground="#00FF66", activeforeground="#000000",
                                  relief="flat", bd=0, pady=12,
                                  cursor="hand2",
                                  command=self._start_upgrade)
        self.run_btn.pack(fill="x")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg="#000000"))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=4)

        self._glow_alpha = 0.0
        self._glow_dir   = 1
        self._pulse_btn()

        # ── PROGRESS ──────────────────────────────────────────────────────────
        tk.Label(body, text="// OPERATION PROGRESS",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x")
        self.prog_canvas = tk.Canvas(body, height=18, bg=BG3,
                                      highlightbackground=BORDER2, highlightthickness=1)
        self.prog_canvas.pack(fill="x", pady=2)
        self.prog_canvas.bind("<Configure>", lambda e: self._draw_progress(self._progress))
        self.prog_label = tk.Label(body,
                                    text="STANDBY  -  fetch SDK, pick target, execute",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG, anchor="w")
        self.prog_label.pack(fill="x")

        stats = tk.Frame(body, bg=BG)
        stats.pack(fill="x", pady=3)
        self.stat_found    = self._stat_box(stats, "FOUND",    "0")
        self.stat_replaced = self._stat_box(stats, "REPLACED", "0")
        self.stat_skipped  = self._stat_box(stats, "SKIPPED",  "0")

        # ── LOG ───────────────────────────────────────────────────────────────
        tk.Label(body, text="// TRANSMISSION LOG",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x", pady=1)
        log_wrap = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(log_wrap, height=3, bg="#070404", fg=WHITE_DIM,
                                 font=FONT_LOG, relief="flat", insertbackground=RED,
                                 selectbackground=RED_DIM, wrap="word", bd=5)
        self.log_text.pack(side="left", fill="both", expand=True)
        vsb = tk.Scrollbar(log_wrap, command=self.log_text.yview,
                            bg=BG3, troughcolor=BG3, activebackground=RED2)
        vsb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=vsb.set)
        self.log_text.tag_config("header", foreground=RED_BRIGHT)
        self.log_text.tag_config("ok",     foreground=GREEN)
        self.log_text.tag_config("warn",   foreground=AMBER)
        self.log_text.tag_config("err",    foreground=RED_BRIGHT)
        self.log_text.tag_config("dim",    foreground=WHITE_FAINT)
        self.log_text.tag_config("accent", foreground=WHITE_DIM)
        self.log_text.tag_config("credit", foreground=RED)
        self.log_text.tag_config("amber",  foreground=AMBER)
        self._log_welcome()

        # ── FOOTER ────────────────────────────────────────────────────────────
        tk.Frame(self, bg=RED2, height=2).pack(fill="x", side="bottom")
        foot = tk.Frame(self, bg=BG2, pady=4)
        foot.pack(fill="x", side="bottom")
        tk.Label(foot, text="V E R S A C E   W A T E R F A L L",
                 font=("Courier New", 9, "bold"), fg=RED, bg=BG2).pack()
        tk.Label(foot,
                 text="DirectX 12 Agility SDK Global Upgrade Tool  .  Run as Administrator for best results",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG2).pack()

        self._dl_progress = 0.0


    # ──────────────────────────────────────────────────────────────────────────
    #  HELPERS
    # ──────────────────────────────────────────────────────────────────────────
    def _section_label(self, parent, num, desc):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=6)
        tk.Label(f, text=f" {num} ", font=("Courier New", 11, "bold"),
                 fg=WHITE, bg=RED2, padx=6).pack(side="left")
        tk.Label(f, text=f"  {desc}", font=FONT_LABEL, fg=WHITE_DIM, bg=BG).pack(side="left")

    def _btn(self, parent, text, cmd, side="left", padx=0):
        b = tk.Button(parent, text=text, font=FONT_BRAND,
                       bg=RED_DIM, fg=WHITE_DIM,
                       activebackground=RED, activeforeground=WHITE,
                       relief="flat", bd=0, padx=10, pady=5,
                       cursor="hand2", command=cmd,
                       highlightbackground=RED2, highlightthickness=1)
        b.pack(side=side, padx=padx)
        b.bind("<Enter>", lambda e: b.config(bg=RED2, fg=WHITE))
        b.bind("<Leave>", lambda e: b.config(bg=RED_DIM, fg=WHITE_DIM))
        return b

    def _stat_box(self, parent, label, value):
        f = tk.Frame(parent, bg=BG3, highlightbackground=BORDER2,
                      highlightthickness=1, padx=16, pady=8)
        f.pack(side="left", expand=True, fill="x", padx=3)
        tk.Label(f, text=f"// {label}", font=("Courier New", 7, "bold"),
                 fg=WHITE_FAINT, bg=BG3).pack()
        v = tk.Label(f, text=value, font=("Courier New", 18, "bold"), fg=RED, bg=BG3)
        v.pack()
        return v

    # ──────────────────────────────────────────────────────────────────────────
    #  ANIMATIONS
    # ──────────────────────────────────────────────────────────────────────────

    def _pulse_btn(self):
        """Animate execute button AND refresh button glow."""
        try:
            if self.is_running:
                self.after(80, self._pulse_btn)
                return
            self._glow_alpha += 0.05 * self._glow_dir
            if self._glow_alpha >= 1.0:
                self._glow_alpha = 1.0
                self._glow_dir = -1
            elif self._glow_alpha <= 0.0:
                self._glow_alpha = 0.0
                self._glow_dir = 1
            a = self._glow_alpha
            # green execute button pulse
            r = int(0x0A + a * (0x1A - 0x0A))
            g = int(0x2A + a * (0x5A - 0x2A))
            b = int(0x0A + a * (0x1A - 0x0A))
            self.run_btn.config(bg=f"#{r:02X}{g:02X}{b:02X}")
            # red refresh button pulse
            rr = int(0x4A + a * (0x99 - 0x4A))
            self.refresh_btn.config(bg=f"#{rr:02X}0A0A")
            self.after(40, self._pulse_btn)
        except Exception:
            pass

    def _draw_btn_glow(self, alpha):
        pass  # no longer used

    def _animate_noise(self):
        try:
            c = self.noise_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            for x in range(0, w, 7):
                if random.random() < 0.07:
                    ch = random.choice(self._static_chars)
                    intensity = random.random()
                    col = RED2 if intensity > 0.6 else (RED_DIM if intensity > 0.3 else WHITE_FAINT)
                    c.create_text(x, 10, text=ch, font=("Courier New", 6), fill=col)
                elif random.random() < 0.03:
                    c.create_rectangle(x, 0, x + 5, 20, fill=RED_DIM, outline="")
            self.after(130, self._animate_noise)
        except Exception:
            pass

    def _animate_scan(self):
        try:
            c = self.scan_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            t = time.time()
            for i in range(5):
                phase = (t * 45 + i * 28) % (w + 80) - 40
                alpha = 1.0 - abs(i - 2) / 3.5
                rv = int(0x55 + alpha * (0xBB - 0x55))
                col = f"#{rv:02X}0000"
                c.create_rectangle(phase, i, phase + 35, i + 2, fill=col, outline="")
            self.after(30, self._animate_scan)
        except Exception:
            pass

    def _draw_progress(self, fraction):
        self._progress = max(0.0, min(1.0, fraction))
        c = self.prog_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 24
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._progress > 0:
            fw = int(w * self._progress)
            c.create_rectangle(0, 0, fw, h, fill=RED_DIM, outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill=RED2, outline="")
            c.create_rectangle(fw - 3, 0, fw, h, fill=RED_BRIGHT, outline="")
        col = WHITE if self._progress > 0.1 else WHITE_FAINT
        c.create_text(w // 2, h // 2, text=f"{int(self._progress * 100)}%",
                       fill=col, font=FONT_SMALL, anchor="center")

    def _draw_dl_bar(self, fraction):
        self._dl_progress = max(0.0, min(1.0, fraction))
        c = self.dl_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 18
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._dl_progress > 0:
            fw = int(w * self._dl_progress)
            c.create_rectangle(0, 0, fw, h, fill="#1A0A00", outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill="#3A1800", outline="")
            c.create_rectangle(fw - 2, 0, fw, h, fill=AMBER, outline="")
        if self._dl_progress > 0:
            pct = int(self._dl_progress * 100)
            c.create_text(w // 2, h // 2, text=f"{pct}%",
                           fill=AMBER if self._dl_progress > 0.1 else WHITE_FAINT,
                           font=FONT_SMALL, anchor="center")

    # ──────────────────────────────────────────────────────────────────────────
    #  LOG
    # ──────────────────────────────────────────────────────────────────────────
    def _log_welcome(self):
        self._log("", "dim")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("  //  V E R S A C E   W A T E R F A L L                    //", "credit")
        self._log("  //  DirectX 12 Global Upgrade Tool  -  READY             //", "header")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("", "dim")
        self._log("  Targets : D3D12Core.dll  |  d3d12SDKLayers.dll", "accent")
        self._log("  Fetch latest SDK or select source manually.", "dim")
        self._log("", "dim")

    def _log(self, msg, tag="dim"):
        self.log_text.insert("end", msg + "\n", tag)
        self.log_text.see("end")

    def _log_ts(self, msg, tag="dim"):
        self._log(f"  [{time.strftime('%H:%M:%S')}]  {msg}", tag)

    # ──────────────────────────────────────────────────────────────────────────
    #  AUTO FETCH
    # ──────────────────────────────────────────────────────────────────────────
    def _startup_version_check(self):
        """On launch: silently query NuGet and show latest version. No download."""
        self._run_version_check()

    def _manual_version_check(self):
        """Triggered by the refresh button."""
        self.refresh_btn.config(text=" ↻ ... ", state="disabled")
        self.version_label.config(text="  [ checking... ]", fg=AMBER)
        self.checked_label.config(text="")
        threading.Thread(target=self._run_version_check, daemon=True).start()

    def _run_version_check(self):
        """Core version check logic — used by both startup and refresh."""
        try:
            self.after(0, lambda: self.version_label.config(
                text="  [ checking... ]", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode())
            previews = [v for v in data.get("versions", []) if "preview" in v.lower()]
            ts = time.strftime("%H:%M:%S")
            if previews:
                latest = previews[-1]
                self.after(0, lambda: self.version_label.config(
                    text=f"  [ {latest} ]", fg=GREEN))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
                self.after(0, lambda: self.fetch_status.config(
                    text=f"  +  latest preview: {latest}  —  click FETCH to download",
                    fg=WHITE_DIM))
                self._log_ts(f"NuGet check [{ts}]: latest preview = {latest}", "ok")
                self._log_ts("Click FETCH to download and use it.", "dim")
            else:
                self.after(0, lambda: self.version_label.config(
                    text="  [ none found ]", fg=AMBER))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
        except Exception as e:
            ts = time.strftime("%H:%M:%S")
            self.after(0, lambda: self.version_label.config(
                text="  [ offline? ]", fg=WHITE_FAINT))
            self.after(0, lambda: self.checked_label.config(
                text=f"failed {ts}", fg=RED_DIM))
            self.after(0, lambda: self.fetch_status.config(
                text="  !  could not reach NuGet — check connection", fg=AMBER))
        finally:
            self.after(0, lambda: self.refresh_btn.config(
                text=" ↻ REFRESH ", state="normal"))

    def _start_fetch(self):
        if self.is_downloading or self.is_running:
            return
        self.is_downloading = True
        self.fetch_btn.config(text="//  FETCHING...  //", bg="#2A1500", state="disabled")
        self.fetch_status.config(text="  ...  connecting to NuGet...", fg=AMBER)
        self._draw_dl_bar(0.0)
        self._log("", "dim")
        self._log_ts("AUTO-FETCH INITIATED", "amber")
        self._log_ts("Querying NuGet for latest Agility SDK preview...", "dim")
        threading.Thread(target=self._run_fetch, daemon=True).start()

    def _run_fetch(self):
        try:
            # ── 1. get version list ────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  fetching version list from NuGet...", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode())

            all_versions = data.get("versions", [])
            preview_versions = [v for v in all_versions if "preview" in v.lower()]

            if not preview_versions:
                raise RuntimeError("No preview versions found on NuGet.")

            latest = preview_versions[-1]
            self._log_ts(f"Latest preview: {latest}", "ok")
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

            # ── 2. download nupkg ─────────────────────────────────────────────
            dl_url = NUGET_DOWNLOAD_URL.format(version=latest)
            self._log_ts(f"Downloading: {dl_url}", "dim")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  ...  downloading {latest}...", fg=AMBER))

            tmp_dir = tempfile.mkdtemp(prefix="dx12_agility_")
            nupkg_path = os.path.join(tmp_dir, f"agility_{latest}.nupkg")

            # download with progress
            req2 = urllib.request.Request(dl_url,
                                           headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req2, timeout=60) as response:
                total_size = int(response.headers.get("Content-Length", 0))
                downloaded = 0
                chunk_size = 65536
                with open(nupkg_path, "wb") as f:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size > 0:
                            frac = downloaded / total_size
                            self.after(0, lambda p=frac: self._draw_dl_bar(p))
                            self.after(0, lambda d=downloaded, t=total_size: self.fetch_status.config(
                                text=f"  ...  downloading {d // 1024} KB / {t // 1024} KB",
                                fg=AMBER))

            self._draw_dl_bar(1.0)
            self._log_ts(f"Download complete: {os.path.getsize(nupkg_path) // 1024} KB", "ok")

            # ── 3. extract DLLs ───────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  extracting DLLs from package...", fg=AMBER))
            self._log_ts("Extracting DLLs from .nupkg...", "dim")

            extract_dir = os.path.join(tmp_dir, "extracted")
            os.makedirs(extract_dir, exist_ok=True)

            found_dlls = {}
            with zipfile.ZipFile(nupkg_path, "r") as zf:
                all_entries = zf.namelist()
                for target_dll in TARGET_FILES:
                    # search for the dll - prefer x64 path
                    candidates = [e for e in all_entries
                                  if e.lower().endswith(target_dll.lower())]
                    # prefer x64
                    x64_candidates = [e for e in candidates if "x64" in e.lower()]
                    chosen = x64_candidates[0] if x64_candidates else (candidates[0] if candidates else None)
                    if chosen:
                        dest_path = os.path.join(extract_dir, target_dll)
                        with zf.open(chosen) as src, open(dest_path, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        found_dlls[target_dll] = dest_path
                        self._log_ts(f"  Extracted: {target_dll}  <-  {chosen}", "ok")
                    else:
                        self._log_ts(f"  NOT FOUND: {target_dll}", "warn")

            if not found_dlls:
                raise RuntimeError("Could not find any target DLLs in the package.")

            # clean up old temp dir if any
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                try:
                    shutil.rmtree(self._temp_sdk_dir)
                except Exception:
                    pass
            self._temp_sdk_dir = tmp_dir

            # set source path
            self.after(0, lambda: self.source_path.set(extract_dir))
            self.after(0, lambda: self.src_status.config(
                text=f"  +  auto-set from NuGet: {extract_dir}", fg=GREEN))
            self.after(0, lambda: self.src_entry.config(fg=GREEN))

            dll_list = ", ".join(found_dlls.keys())
            self._log_ts(f"Source DLLs ready: {dll_list}", "ok")
            self._log_ts(f"SDK version: {latest}", "ok")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  +  SDK {latest} ready — {dll_list}", fg=GREEN))
            self.after(0, lambda: self.fetch_btn.config(
                text=f"//  SDK {latest}  -  READY  //", bg="#001A00"))
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

        except Exception as e:
            self._log_ts(f"FETCH FAILED: {e}", "err")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  !  fetch failed: {e}", fg=RED_BRIGHT))
            self.after(0, lambda: self.fetch_btn.config(
                text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                bg="#1A0A00", fg=AMBER, state="normal"))
            self.after(0, lambda: self._draw_dl_bar(0.0))
        finally:
            self.is_downloading = False
            self.after(0, lambda: self.fetch_btn.config(state="normal"))

    # ──────────────────────────────────────────────────────────────────────────
    #  MANUAL BROWSE
    # ──────────────────────────────────────────────────────────────────────────
    def _browse_source(self):
        p = filedialog.askdirectory(
            title="Select folder with updated D3D12Core.dll / d3d12SDKLayers.dll")
        if not p:
            return
        self.source_path.set(p)
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(p, f))]
        if found:
            self.src_status.config(text=f"  +  validated: {', '.join(found)}", fg=GREEN)
            self._log_ts(f"Source (manual): {p}", "ok")
        else:
            self.src_status.config(text="  !  WARNING - DLLs not found in this folder", fg=AMBER)
            self._log_ts(f"Source set - DLLs not detected: {p}", "warn")

    def _browse_target(self):
        p = filedialog.askdirectory(title="Select target drive or folder to scan")
        if not p:
            return
        self.target_path.set(p)
        self.tgt_status.config(text=f"  +  target locked: {p}", fg=GREEN)
        self._log_ts(f"Target: {p}", "ok")

    # ──────────────────────────────────────────────────────────────────────────
    #  UPGRADE ENGINE
    # ──────────────────────────────────────────────────────────────────────────
    def _start_upgrade(self):
        if self.is_running or self.is_downloading:
            return
        src = self.source_path.get().strip()
        tgt = self.target_path.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("Source Missing", "Please fetch or select a source folder (Step 01).")
            return
        if not tgt or not os.path.isdir(tgt):
            messagebox.showerror("Target Missing", "Please select a target folder (Step 02).")
            return
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(src, f))]
        if not found:
            if not messagebox.askyesno("DLLs Not Found",
                                        "Neither DLL found in source.\nContinue anyway?"):
                return
        ver = self.version_label.cget("text").strip()
        if not messagebox.askyesno("Confirm Global Upgrade",
                                    f"REPLACING all instances of:\n"
                                    f"  D3D12Core.dll\n  d3d12SDKLayers.dll\n\n"
                                    f"SDK: {ver}\nTarget: {tgt}\n\n"
                                    f"This cannot be undone.\nProceed?",
                                    icon="warning"):
            return
        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(text="  UPGRADING  -  DO NOT CLOSE  ",
                             bg="#001A00", fg="#004400", state="disabled")
        self._draw_progress(0.0)
        for w in (self.stat_found, self.stat_replaced, self.stat_skipped):
            w.config(text="0", fg=RED)
        self._log("", "dim")
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts("OPERATION INITIATED", "header")
        self._log_ts(f"SDK     : {ver}", "accent")
        self._log_ts(f"Source  : {src}", "accent")
        self._log_ts(f"Target  : {tgt}", "accent")
        self._log("", "dim")
        threading.Thread(target=self._run_upgrade, args=(src, tgt), daemon=True).start()

    def _run_upgrade(self, src, tgt):
        try:
            self._log_ts("PHASE 1 - scanning filesystem...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 1 / 2  -  scanning for target DLLs...", fg=WHITE_DIM))
            all_files = list(self._walk_files(tgt))
            matches = [(p, f) for p, f in all_files if f in TARGET_FILES]
            total = len(matches)
            self.total_found = total
            self.after(0, lambda: self.stat_found.config(text=str(total), fg=RED))
            self._log_ts(f"Scan complete - {total} DLL(s) found.", "ok")
            if total == 0:
                self._log_ts("Nothing to replace.", "warn")
                self._finish_upgrade(success=True, nothing=True)
                return
            self._log_ts("PHASE 2 - overwriting DLLs...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 2 / 2  -  replacing DLLs...", fg=WHITE_DIM))
            replaced = skipped = 0
            for i, (root, fname) in enumerate(matches):
                dest     = os.path.join(root, fname)
                src_file = os.path.join(src, fname)
                if not os.path.isfile(src_file):
                    self._log_ts(f"  SKIP  {dest}", "warn")
                    skipped += 1
                else:
                    try:
                        shutil.copy2(src_file, dest)
                        replaced += 1
                        self._log_ts(f"  DONE  {dest}", "ok")
                    except PermissionError:
                        self._log_ts(f"  DENY  {dest}", "err")
                        skipped += 1
                    except Exception as ex:
                        self._log_ts(f"  ERR   {dest} - {ex}", "err")
                        skipped += 1
                frac = (i + 1) / total
                self.after(0, lambda f=frac: self._draw_progress(f))
                self.after(0, lambda r=replaced: self.stat_replaced.config(text=str(r), fg=RED))
                self.after(0, lambda s=skipped: self.stat_skipped.config(
                    text=str(s), fg=AMBER if s else RED))
            self.total_replaced = replaced
            self._skipped = skipped
            self._finish_upgrade(success=True)
        except Exception as e:
            self._log_ts(f"CRITICAL FAILURE: {e}", "err")
            self._finish_upgrade(success=False)

    def _walk_files(self, root):
        for dirpath, dirnames, filenames in os.walk(root, topdown=True,
                                                     onerror=lambda e: None):
            dirnames[:] = [d for d in dirnames
                           if d not in {"$Recycle.Bin", "System Volume Information"}]
            for fn in filenames:
                yield (dirpath, fn)

    def _finish_upgrade(self, success=True, nothing=False):
        self.is_running = False
        self.after(0, self._on_finish, success, nothing)

    def _on_finish(self, success, nothing):
        self.run_btn.config(
            text="  EXECUTE GLOBAL UPGRADE  ",
            bg="#0A2A0A", fg="#00FF66", state="normal")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg=BG))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        if nothing:
            self._draw_progress(1.0)
            self.prog_label.config(text="Scan complete - no matching DLLs found.", fg=AMBER)
            self._log_ts("Nothing replaced.", "warn")
        elif success:
            self._draw_progress(1.0)
            self.prog_label.config(
                text=f"COMPLETE  -  {self.total_replaced} replaced  /  {self._skipped} skipped",
                fg=GREEN)
            self._log("", "dim")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            self._log_ts("UPGRADE COMPLETE", "header")
            self._log_ts(f"  Found    : {self.total_found}", "ok")
            self._log_ts(f"  Replaced : {self.total_replaced}", "ok")
            self._log_ts(f"  Skipped  : {self._skipped}", "warn" if self._skipped else "dim")
            self._log_ts("DirectX 12 Agility SDK globally upgraded.", "ok")
            self._log_ts("// VERSACE WATERFALL", "credit")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            messagebox.showinfo("Upgrade Complete",
                                 f"Global upgrade finished.\n\n"
                                 f"  Replaced : {self.total_replaced}\n"
                                 f"  Skipped  : {self._skipped}\n\n"
                                 f"DirectX 12 Agility SDK updated.\n\n// VERSACE WATERFALL")
        else:
            self._draw_progress(0.0)
            self.prog_label.config(text="OPERATION FAILED - see log", fg=RED_BRIGHT)

    def _on_close(self):
        """Handle window close — clean up and exit fully."""
        try:
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                shutil.rmtree(self._temp_sdk_dir)
        except Exception:
            pass
        self.destroy()
        import sys
        sys.exit(0)

    def destroy(self):
        # cleanup temp dir on exit
        if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
            try:
                shutil.rmtree(self._temp_sdk_dir)
            except Exception:
                pass
        super().destroy()


if __name__ == "__main__":
    app = DX12Tool()
    app.mainloop()    # ──────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        tk.Frame(self, bg=RED2, height=3).pack(fill="x")

        # ── HEADER ────────────────────────────────────────────────────────────
        header = tk.Frame(self, bg=BG2)
        header.pack(fill="x")

        self.noise_canvas = tk.Canvas(header, height=12, bg=BG2, highlightthickness=0)
        self.noise_canvas.pack(fill="x")

        tk.Label(header, text="V E R S A C E   W A T E R F A L L",
                 font=FONT_CREDIT, fg=RED, bg=BG2).pack(pady=2)
        tk.Label(header, text="p r e s e n t s",
                 font=("Courier New", 7, "italic"), fg=WHITE_DIM, bg=BG2).pack()
        tk.Frame(header, bg=RED2, height=1).pack(fill="x", pady=2)
        tk.Label(header,
                 text="D I R E C T X  12  G L O B A L  U P G R A D E  T O O L",
                 font=("Courier New", 15, "bold"), fg=WHITE, bg=BG2).pack(pady=2)
        tk.Label(header,
                 text="DIRECTX 12 AGILITY SDK  .  LATEST PREVIEW  .  GLOBAL DLL INJECTOR",
                 font=("Courier New", 7), fg=WHITE_DIM, bg=BG2).pack(pady=1)
        self.scan_canvas = tk.Canvas(header, height=7, bg=BG2, highlightthickness=0)
        self.scan_canvas.pack(fill="x", pady=1)

        tk.Frame(self, bg=RED, height=2).pack(fill="x")

        body = tk.Frame(self, bg=BG, padx=16, pady=4)
        body.pack(fill="both", expand=True)

        # ── STEP 01 ───────────────────────────────────────────────────────────
        self._section_label(body, "01", "SOURCE  —  get the latest Agility SDK")

        fetch_outer = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        fetch_outer.pack(fill="x", pady=2)

        # ── version row ───────────────────────────────────────────────────────
        badge_row = tk.Frame(fetch_outer, bg=BG3)
        badge_row.pack(fill="x", padx=8, pady=4)

        tk.Label(badge_row, text="Latest Preview:",
                 font=FONT_SMALL, fg=WHITE_DIM, bg=BG3).pack(side="left")

        self.version_label = tk.Label(badge_row,
                                       text="  [ checking... ]",
                                       font=("Courier New", 9, "bold"),
                                       fg=AMBER, bg=BG3)
        self.version_label.pack(side="left", padx=4)

        self.checked_label = tk.Label(badge_row, text="",
                                       font=("Courier New", 7),
                                       fg=WHITE_FAINT, bg=BG3)
        self.checked_label.pack(side="left", padx=4)

        # ── REFRESH button — red, glowing, right side ─────────────────────────
        self.refresh_btn = tk.Button(badge_row,
                                      text=" ↻  REFRESH ",
                                      font=("Courier New", 8, "bold"),
                                      bg=RED_DIM, fg=RED_BRIGHT,
                                      activebackground=RED_BRIGHT, activeforeground=BG,
                                      relief="flat", bd=0, padx=8, pady=3,
                                      cursor="hand2",
                                      command=self._manual_version_check,
                                      highlightbackground=RED2,
                                      highlightthickness=1)
        self.refresh_btn.pack(side="right", padx=4)
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.config(bg=RED2, fg=WHITE))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.config(bg=RED_DIM, fg=RED_BRIGHT))

        # FETCH button
        self.fetch_btn = tk.Button(fetch_outer,
                                    text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                                    font=("Courier New", 10, "bold"),
                                    bg="#1A0A00", fg=AMBER,
                                    activebackground=AMBER, activeforeground=BG,
                                    relief="flat", bd=0, pady=8,
                                    cursor="hand2",
                                    command=self._start_fetch)
        self.fetch_btn.pack(fill="x", padx=8, pady=2)
        self.fetch_btn.bind("<Enter>", lambda e: self.fetch_btn.config(bg=AMBER, fg=BG))
        self.fetch_btn.bind("<Leave>", lambda e: self.fetch_btn.config(bg="#1A0A00", fg=AMBER))

        # download bar
        self.dl_canvas = tk.Canvas(fetch_outer, height=12, bg=BG3, highlightthickness=0)
        self.dl_canvas.pack(fill="x", padx=8)
        self.dl_canvas.bind("<Configure>",
                             lambda e: self._draw_dl_bar(self._dl_progress if hasattr(self, "_dl_progress") else 0.0))

        self.fetch_status = tk.Label(fetch_outer,
                                      text="  -  click FETCH to download and extract latest preview DLLs",
                                      font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.fetch_status.pack(fill="x", padx=8, pady=2)

        # manual OR
        tk.Label(fetch_outer, text="— OR select folder manually —",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG3).pack(pady=1)

        r1 = tk.Frame(fetch_outer, bg=BG3)
        r1.pack(fill="x", padx=8, pady=3)
        self.src_entry = tk.Entry(r1, textvariable=self.source_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.src_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._btn(r1, " BROWSE ", self._browse_source, side="left", padx=5)
        self.src_status = tk.Label(fetch_outer, text="  -  awaiting source path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.src_status.pack(fill="x", padx=8, pady=2)

        # ── STEP 02 ───────────────────────────────────────────────────────────
        self._section_label(body, "02", "TARGET  —  drive or folder to scan")

        s2 = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        s2.pack(fill="x", pady=2)
        r2 = tk.Frame(s2, bg=BG3)
        r2.pack(fill="x", padx=8, pady=4)
        self.tgt_entry = tk.Entry(r2, textvariable=self.target_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.tgt_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._btn(r2, " BROWSE ", self._browse_target, side="left", padx=5)
        self.tgt_status = tk.Label(s2, text="  -  awaiting target path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.tgt_status.pack(fill="x", padx=8, pady=3)

        # ── EXECUTE BUTTON ────────────────────────────────────────────────────
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=4)

        self.run_btn = tk.Button(body,
                                  text="  EXECUTE GLOBAL UPGRADE  ",
                                  font=("Courier New", 14, "bold"),
                                  bg="#0A2A0A", fg="#00FF66",
                                  activebackground="#00FF66", activeforeground="#000000",
                                  relief="flat", bd=0, pady=13,
                                  cursor="hand2",
                                  command=self._start_upgrade)
        self.run_btn.pack(fill="x")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg="#000000"))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=4)

        self._glow_alpha = 0.0
        self._glow_dir   = 1
        self._pulse_btn()

        # ── PROGRESS ──────────────────────────────────────────────────────────
        tk.Label(body, text="// OPERATION PROGRESS",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x")
        self.prog_canvas = tk.Canvas(body, height=20, bg=BG3,
                                      highlightbackground=BORDER2, highlightthickness=1)
        self.prog_canvas.pack(fill="x", pady=2)
        self.prog_canvas.bind("<Configure>", lambda e: self._draw_progress(self._progress))
        self.prog_label = tk.Label(body,
                                    text="STANDBY  -  fetch SDK, pick target, execute",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG, anchor="w")
        self.prog_label.pack(fill="x")

        stats = tk.Frame(body, bg=BG)
        stats.pack(fill="x", pady=3)
        self.stat_found    = self._stat_box(stats, "FOUND",    "0")
        self.stat_replaced = self._stat_box(stats, "REPLACED", "0")
        self.stat_skipped  = self._stat_box(stats, "SKIPPED",  "0")

        # ── LOG ───────────────────────────────────────────────────────────────
        tk.Label(body, text="// TRANSMISSION LOG",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x", pady=1)
        log_wrap = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(log_wrap, height=4, bg="#070404", fg=WHITE_DIM,
                                 font=FONT_LOG, relief="flat", insertbackground=RED,
                                 selectbackground=RED_DIM, wrap="word", bd=6)
        self.log_text.pack(side="left", fill="both", expand=True)
        vsb = tk.Scrollbar(log_wrap, command=self.log_text.yview,
                            bg=BG3, troughcolor=BG3, activebackground=RED2)
        vsb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=vsb.set)
        self.log_text.tag_config("header", foreground=RED_BRIGHT)
        self.log_text.tag_config("ok",     foreground=GREEN)
        self.log_text.tag_config("warn",   foreground=AMBER)
        self.log_text.tag_config("err",    foreground=RED_BRIGHT)
        self.log_text.tag_config("dim",    foreground=WHITE_FAINT)
        self.log_text.tag_config("accent", foreground=WHITE_DIM)
        self.log_text.tag_config("credit", foreground=RED)
        self.log_text.tag_config("amber",  foreground=AMBER)
        self._log_welcome()

        # ── FOOTER ────────────────────────────────────────────────────────────
        tk.Frame(self, bg=RED2, height=2).pack(fill="x", side="bottom")
        foot = tk.Frame(self, bg=BG2, pady=4)
        foot.pack(fill="x", side="bottom")
        tk.Label(foot, text="V E R S A C E   W A T E R F A L L",
                 font=("Courier New", 9, "bold"), fg=RED, bg=BG2).pack()
        tk.Label(foot,
                 text="DirectX 12 Agility SDK Global Upgrade Tool  .  Run as Administrator for best results",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG2).pack()

        self._dl_progress = 0.0

    # ──────────────────────────────────────────────────────────────────────────
    #  HELPERS
    # ──────────────────────────────────────────────────────────────────────────
    def _section_label(self, parent, num, desc):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=6)
        tk.Label(f, text=f" {num} ", font=("Courier New", 11, "bold"),
                 fg=WHITE, bg=RED2, padx=6).pack(side="left")
        tk.Label(f, text=f"  {desc}", font=FONT_LABEL, fg=WHITE_DIM, bg=BG).pack(side="left")

    def _btn(self, parent, text, cmd, side="left", padx=0):
        b = tk.Button(parent, text=text, font=FONT_BRAND,
                       bg=RED_DIM, fg=WHITE_DIM,
                       activebackground=RED, activeforeground=WHITE,
                       relief="flat", bd=0, padx=10, pady=5,
                       cursor="hand2", command=cmd,
                       highlightbackground=RED2, highlightthickness=1)
        b.pack(side=side, padx=padx)
        b.bind("<Enter>", lambda e: b.config(bg=RED2, fg=WHITE))
        b.bind("<Leave>", lambda e: b.config(bg=RED_DIM, fg=WHITE_DIM))
        return b

    def _stat_box(self, parent, label, value):
        f = tk.Frame(parent, bg=BG3, highlightbackground=BORDER2,
                      highlightthickness=1, padx=16, pady=8)
        f.pack(side="left", expand=True, fill="x", padx=3)
        tk.Label(f, text=f"// {label}", font=("Courier New", 7, "bold"),
                 fg=WHITE_FAINT, bg=BG3).pack()
        v = tk.Label(f, text=value, font=("Courier New", 18, "bold"), fg=RED, bg=BG3)
        v.pack()
        return v

    # ──────────────────────────────────────────────────────────────────────────
    #  ANIMATIONS
    # ──────────────────────────────────────────────────────────────────────────

    def _pulse_btn(self):
        """Animate execute button AND refresh button glow."""
        try:
            if self.is_running:
                self.after(80, self._pulse_btn)
                return
            self._glow_alpha += 0.05 * self._glow_dir
            if self._glow_alpha >= 1.0:
                self._glow_alpha = 1.0
                self._glow_dir = -1
            elif self._glow_alpha <= 0.0:
                self._glow_alpha = 0.0
                self._glow_dir = 1
            a = self._glow_alpha
            # green execute button pulse
            r = int(0x0A + a * (0x1A - 0x0A))
            g = int(0x2A + a * (0x5A - 0x2A))
            b = int(0x0A + a * (0x1A - 0x0A))
            self.run_btn.config(bg=f"#{r:02X}{g:02X}{b:02X}")
            # red refresh button pulse
            rr = int(0x4A + a * (0x99 - 0x4A))
            self.refresh_btn.config(bg=f"#{rr:02X}0A0A")
            self.after(40, self._pulse_btn)
        except Exception:
            pass

    def _draw_btn_glow(self, alpha):
        pass  # no longer used

    def _animate_noise(self):
        try:
            c = self.noise_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            for x in range(0, w, 7):
                if random.random() < 0.07:
                    ch = random.choice(self._static_chars)
                    intensity = random.random()
                    col = RED2 if intensity > 0.6 else (RED_DIM if intensity > 0.3 else WHITE_FAINT)
                    c.create_text(x, 10, text=ch, font=("Courier New", 6), fill=col)
                elif random.random() < 0.03:
                    c.create_rectangle(x, 0, x + 5, 20, fill=RED_DIM, outline="")
            self.after(130, self._animate_noise)
        except Exception:
            pass

    def _animate_scan(self):
        try:
            c = self.scan_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            t = time.time()
            for i in range(5):
                phase = (t * 45 + i * 28) % (w + 80) - 40
                alpha = 1.0 - abs(i - 2) / 3.5
                rv = int(0x55 + alpha * (0xBB - 0x55))
                col = f"#{rv:02X}0000"
                c.create_rectangle(phase, i, phase + 35, i + 2, fill=col, outline="")
            self.after(30, self._animate_scan)
        except Exception:
            pass

    def _draw_progress(self, fraction):
        self._progress = max(0.0, min(1.0, fraction))
        c = self.prog_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 24
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._progress > 0:
            fw = int(w * self._progress)
            c.create_rectangle(0, 0, fw, h, fill=RED_DIM, outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill=RED2, outline="")
            c.create_rectangle(fw - 3, 0, fw, h, fill=RED_BRIGHT, outline="")
        col = WHITE if self._progress > 0.1 else WHITE_FAINT
        c.create_text(w // 2, h // 2, text=f"{int(self._progress * 100)}%",
                       fill=col, font=FONT_SMALL, anchor="center")

    def _draw_dl_bar(self, fraction):
        self._dl_progress = max(0.0, min(1.0, fraction))
        c = self.dl_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 18
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._dl_progress > 0:
            fw = int(w * self._dl_progress)
            c.create_rectangle(0, 0, fw, h, fill="#1A0A00", outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill="#3A1800", outline="")
            c.create_rectangle(fw - 2, 0, fw, h, fill=AMBER, outline="")
        if self._dl_progress > 0:
            pct = int(self._dl_progress * 100)
            c.create_text(w // 2, h // 2, text=f"{pct}%",
                           fill=AMBER if self._dl_progress > 0.1 else WHITE_FAINT,
                           font=FONT_SMALL, anchor="center")

    # ──────────────────────────────────────────────────────────────────────────
    #  LOG
    # ──────────────────────────────────────────────────────────────────────────
    def _log_welcome(self):
        self._log("", "dim")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("  //  V E R S A C E   W A T E R F A L L                    //", "credit")
        self._log("  //  DirectX 12 Global Upgrade Tool  -  READY             //", "header")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("", "dim")
        self._log("  Targets : D3D12Core.dll  |  d3d12SDKLayers.dll", "accent")
        self._log("  Fetch latest SDK or select source manually.", "dim")
        self._log("", "dim")

    def _log(self, msg, tag="dim"):
        self.log_text.insert("end", msg + "\n", tag)
        self.log_text.see("end")

    def _log_ts(self, msg, tag="dim"):
        self._log(f"  [{time.strftime('%H:%M:%S')}]  {msg}", tag)

    # ──────────────────────────────────────────────────────────────────────────
    #  AUTO FETCH
    # ──────────────────────────────────────────────────────────────────────────
    def _startup_version_check(self):
        """On launch: silently query NuGet and show latest version. No download."""
        self._run_version_check()

    def _manual_version_check(self):
        """Triggered by the refresh button."""
        self.refresh_btn.config(text=" ↻ ... ", state="disabled")
        self.version_label.config(text="  [ checking... ]", fg=AMBER)
        self.checked_label.config(text="")
        threading.Thread(target=self._run_version_check, daemon=True).start()

    def _run_version_check(self):
        """Core version check logic — used by both startup and refresh."""
        try:
            self.after(0, lambda: self.version_label.config(
                text="  [ checking... ]", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode())
            previews = [v for v in data.get("versions", []) if "preview" in v.lower()]
            ts = time.strftime("%H:%M:%S")
            if previews:
                latest = previews[-1]
                self.after(0, lambda: self.version_label.config(
                    text=f"  [ {latest} ]", fg=GREEN))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
                self.after(0, lambda: self.fetch_status.config(
                    text=f"  +  latest preview: {latest}  —  click FETCH to download",
                    fg=WHITE_DIM))
                self._log_ts(f"NuGet check [{ts}]: latest preview = {latest}", "ok")
                self._log_ts("Click FETCH to download and use it.", "dim")
            else:
                self.after(0, lambda: self.version_label.config(
                    text="  [ none found ]", fg=AMBER))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
        except Exception as e:
            ts = time.strftime("%H:%M:%S")
            self.after(0, lambda: self.version_label.config(
                text="  [ offline? ]", fg=WHITE_FAINT))
            self.after(0, lambda: self.checked_label.config(
                text=f"failed {ts}", fg=RED_DIM))
            self.after(0, lambda: self.fetch_status.config(
                text="  !  could not reach NuGet — check connection", fg=AMBER))
        finally:
            self.after(0, lambda: self.refresh_btn.config(
                text=" ↻ REFRESH ", state="normal"))

    def _start_fetch(self):
        if self.is_downloading or self.is_running:
            return
        self.is_downloading = True
        self.fetch_btn.config(text="//  FETCHING...  //", bg="#2A1500", state="disabled")
        self.fetch_status.config(text="  ...  connecting to NuGet...", fg=AMBER)
        self._draw_dl_bar(0.0)
        self._log("", "dim")
        self._log_ts("AUTO-FETCH INITIATED", "amber")
        self._log_ts("Querying NuGet for latest Agility SDK preview...", "dim")
        threading.Thread(target=self._run_fetch, daemon=True).start()

    def _run_fetch(self):
        try:
            # ── 1. get version list ────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  fetching version list from NuGet...", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode())

            all_versions = data.get("versions", [])
            preview_versions = [v for v in all_versions if "preview" in v.lower()]

            if not preview_versions:
                raise RuntimeError("No preview versions found on NuGet.")

            latest = preview_versions[-1]
            self._log_ts(f"Latest preview: {latest}", "ok")
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

            # ── 2. download nupkg ─────────────────────────────────────────────
            dl_url = NUGET_DOWNLOAD_URL.format(version=latest)
            self._log_ts(f"Downloading: {dl_url}", "dim")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  ...  downloading {latest}...", fg=AMBER))

            tmp_dir = tempfile.mkdtemp(prefix="dx12_agility_")
            nupkg_path = os.path.join(tmp_dir, f"agility_{latest}.nupkg")

            # download with progress
            req2 = urllib.request.Request(dl_url,
                                           headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req2, timeout=60) as response:
                total_size = int(response.headers.get("Content-Length", 0))
                downloaded = 0
                chunk_size = 65536
                with open(nupkg_path, "wb") as f:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size > 0:
                            frac = downloaded / total_size
                            self.after(0, lambda p=frac: self._draw_dl_bar(p))
                            self.after(0, lambda d=downloaded, t=total_size: self.fetch_status.config(
                                text=f"  ...  downloading {d // 1024} KB / {t // 1024} KB",
                                fg=AMBER))

            self._draw_dl_bar(1.0)
            self._log_ts(f"Download complete: {os.path.getsize(nupkg_path) // 1024} KB", "ok")

            # ── 3. extract DLLs ───────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  extracting DLLs from package...", fg=AMBER))
            self._log_ts("Extracting DLLs from .nupkg...", "dim")

            extract_dir = os.path.join(tmp_dir, "extracted")
            os.makedirs(extract_dir, exist_ok=True)

            found_dlls = {}
            with zipfile.ZipFile(nupkg_path, "r") as zf:
                all_entries = zf.namelist()
                for target_dll in TARGET_FILES:
                    # search for the dll - prefer x64 path
                    candidates = [e for e in all_entries
                                  if e.lower().endswith(target_dll.lower())]
                    # prefer x64
                    x64_candidates = [e for e in candidates if "x64" in e.lower()]
                    chosen = x64_candidates[0] if x64_candidates else (candidates[0] if candidates else None)
                    if chosen:
                        dest_path = os.path.join(extract_dir, target_dll)
                        with zf.open(chosen) as src, open(dest_path, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        found_dlls[target_dll] = dest_path
                        self._log_ts(f"  Extracted: {target_dll}  <-  {chosen}", "ok")
                    else:
                        self._log_ts(f"  NOT FOUND: {target_dll}", "warn")

            if not found_dlls:
                raise RuntimeError("Could not find any target DLLs in the package.")

            # clean up old temp dir if any
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                try:
                    shutil.rmtree(self._temp_sdk_dir)
                except Exception:
                    pass
            self._temp_sdk_dir = tmp_dir

            # set source path
            self.after(0, lambda: self.source_path.set(extract_dir))
            self.after(0, lambda: self.src_status.config(
                text=f"  +  auto-set from NuGet: {extract_dir}", fg=GREEN))
            self.after(0, lambda: self.src_entry.config(fg=GREEN))

            dll_list = ", ".join(found_dlls.keys())
            self._log_ts(f"Source DLLs ready: {dll_list}", "ok")
            self._log_ts(f"SDK version: {latest}", "ok")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  +  SDK {latest} ready — {dll_list}", fg=GREEN))
            self.after(0, lambda: self.fetch_btn.config(
                text=f"//  SDK {latest}  -  READY  //", bg="#001A00"))
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

        except Exception as e:
            self._log_ts(f"FETCH FAILED: {e}", "err")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  !  fetch failed: {e}", fg=RED_BRIGHT))
            self.after(0, lambda: self.fetch_btn.config(
                text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                bg="#1A0A00", fg=AMBER, state="normal"))
            self.after(0, lambda: self._draw_dl_bar(0.0))
        finally:
            self.is_downloading = False
            self.after(0, lambda: self.fetch_btn.config(state="normal"))

    # ──────────────────────────────────────────────────────────────────────────
    #  MANUAL BROWSE
    # ──────────────────────────────────────────────────────────────────────────
    def _browse_source(self):
        p = filedialog.askdirectory(
            title="Select folder with updated D3D12Core.dll / d3d12SDKLayers.dll")
        if not p:
            return
        self.source_path.set(p)
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(p, f))]
        if found:
            self.src_status.config(text=f"  +  validated: {', '.join(found)}", fg=GREEN)
            self._log_ts(f"Source (manual): {p}", "ok")
        else:
            self.src_status.config(text="  !  WARNING - DLLs not found in this folder", fg=AMBER)
            self._log_ts(f"Source set - DLLs not detected: {p}", "warn")

    def _browse_target(self):
        p = filedialog.askdirectory(title="Select target drive or folder to scan")
        if not p:
            return
        self.target_path.set(p)
        self.tgt_status.config(text=f"  +  target locked: {p}", fg=GREEN)
        self._log_ts(f"Target: {p}", "ok")

    # ──────────────────────────────────────────────────────────────────────────
    #  UPGRADE ENGINE
    # ──────────────────────────────────────────────────────────────────────────
    def _start_upgrade(self):
        if self.is_running or self.is_downloading:
            return
        src = self.source_path.get().strip()
        tgt = self.target_path.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("Source Missing", "Please fetch or select a source folder (Step 01).")
            return
        if not tgt or not os.path.isdir(tgt):
            messagebox.showerror("Target Missing", "Please select a target folder (Step 02).")
            return
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(src, f))]
        if not found:
            if not messagebox.askyesno("DLLs Not Found",
                                        "Neither DLL found in source.\nContinue anyway?"):
                return
        ver = self.version_label.cget("text").strip()
        if not messagebox.askyesno("Confirm Global Upgrade",
                                    f"REPLACING all instances of:\n"
                                    f"  D3D12Core.dll\n  d3d12SDKLayers.dll\n\n"
                                    f"SDK: {ver}\nTarget: {tgt}\n\n"
                                    f"This cannot be undone.\nProceed?",
                                    icon="warning"):
            return
        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(text="  UPGRADING  -  DO NOT CLOSE  ",
                             bg="#001A00", fg="#004400", state="disabled")
        self._draw_progress(0.0)
        for w in (self.stat_found, self.stat_replaced, self.stat_skipped):
            w.config(text="0", fg=RED)
        self._log("", "dim")
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts("OPERATION INITIATED", "header")
        self._log_ts(f"SDK     : {ver}", "accent")
        self._log_ts(f"Source  : {src}", "accent")
        self._log_ts(f"Target  : {tgt}", "accent")
        self._log("", "dim")
        threading.Thread(target=self._run_upgrade, args=(src, tgt), daemon=True).start()

    def _run_upgrade(self, src, tgt):
        try:
            self._log_ts("PHASE 1 - scanning filesystem...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 1 / 2  -  scanning for target DLLs...", fg=WHITE_DIM))
            all_files = list(self._walk_files(tgt))
            matches = [(p, f) for p, f in all_files if f in TARGET_FILES]
            total = len(matches)
            self.total_found = total
            self.after(0, lambda: self.stat_found.config(text=str(total), fg=RED))
            self._log_ts(f"Scan complete - {total} DLL(s) found.", "ok")
            if total == 0:
                self._log_ts("Nothing to replace.", "warn")
                self._finish_upgrade(success=True, nothing=True)
                return
            self._log_ts("PHASE 2 - overwriting DLLs...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 2 / 2  -  replacing DLLs...", fg=WHITE_DIM))
            replaced = skipped = 0
            for i, (root, fname) in enumerate(matches):
                dest     = os.path.join(root, fname)
                src_file = os.path.join(src, fname)
                if not os.path.isfile(src_file):
                    self._log_ts(f"  SKIP  {dest}", "warn")
                    skipped += 1
                else:
                    try:
                        shutil.copy2(src_file, dest)
                        replaced += 1
                        self._log_ts(f"  DONE  {dest}", "ok")
                    except PermissionError:
                        self._log_ts(f"  DENY  {dest}", "err")
                        skipped += 1
                    except Exception as ex:
                        self._log_ts(f"  ERR   {dest} - {ex}", "err")
                        skipped += 1
                frac = (i + 1) / total
                self.after(0, lambda f=frac: self._draw_progress(f))
                self.after(0, lambda r=replaced: self.stat_replaced.config(text=str(r), fg=RED))
                self.after(0, lambda s=skipped: self.stat_skipped.config(
                    text=str(s), fg=AMBER if s else RED))
            self.total_replaced = replaced
            self._skipped = skipped
            self._finish_upgrade(success=True)
        except Exception as e:
            self._log_ts(f"CRITICAL FAILURE: {e}", "err")
            self._finish_upgrade(success=False)

    def _walk_files(self, root):
        for dirpath, dirnames, filenames in os.walk(root, topdown=True,
                                                     onerror=lambda e: None):
            dirnames[:] = [d for d in dirnames
                           if d not in {"$Recycle.Bin", "System Volume Information"}]
            for fn in filenames:
                yield (dirpath, fn)

    def _finish_upgrade(self, success=True, nothing=False):
        self.is_running = False
        self.after(0, self._on_finish, success, nothing)

    def _on_finish(self, success, nothing):
        self.run_btn.config(
            text="  EXECUTE GLOBAL UPGRADE  ",
            bg="#0A2A0A", fg="#00FF66", state="normal")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg=BG))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        if nothing:
            self._draw_progress(1.0)
            self.prog_label.config(text="Scan complete - no matching DLLs found.", fg=AMBER)
            self._log_ts("Nothing replaced.", "warn")
        elif success:
            self._draw_progress(1.0)
            self.prog_label.config(
                text=f"COMPLETE  -  {self.total_replaced} replaced  /  {self._skipped} skipped",
                fg=GREEN)
            self._log("", "dim")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            self._log_ts("UPGRADE COMPLETE", "header")
            self._log_ts(f"  Found    : {self.total_found}", "ok")
            self._log_ts(f"  Replaced : {self.total_replaced}", "ok")
            self._log_ts(f"  Skipped  : {self._skipped}", "warn" if self._skipped else "dim")
            self._log_ts("DirectX 12 Agility SDK globally upgraded.", "ok")
            self._log_ts("// VERSACE WATERFALL", "credit")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            messagebox.showinfo("Upgrade Complete",
                                 f"Global upgrade finished.\n\n"
                                 f"  Replaced : {self.total_replaced}\n"
                                 f"  Skipped  : {self._skipped}\n\n"
                                 f"DirectX 12 Agility SDK updated.\n\n// VERSACE WATERFALL")
        else:
            self._draw_progress(0.0)
            self.prog_label.config(text="OPERATION FAILED - see log", fg=RED_BRIGHT)

    def _on_close(self):
        """Handle window close — clean up and exit fully."""
        try:
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                shutil.rmtree(self._temp_sdk_dir)
        except Exception:
            pass
        self.destroy()
        import sys
        sys.exit(0)

    def destroy(self):
        # cleanup temp dir on exit
        if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
            try:
                shutil.rmtree(self._temp_sdk_dir)
            except Exception:
                pass
        super().destroy()


if __name__ == "__main__":
    app = DX12Tool()
    app.mainloop()    # ──────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        tk.Frame(self, bg=RED2, height=3).pack(fill="x")

        # ── HEADER ────────────────────────────────────────────────────────────
        header = tk.Frame(self, bg=BG2)
        header.pack(fill="x")

        self.noise_canvas = tk.Canvas(header, height=14, bg=BG2, highlightthickness=0)
        self.noise_canvas.pack(fill="x")

        tk.Label(header, text="V E R S A C E   W A T E R F A L L",
                 font=FONT_CREDIT, fg=RED, bg=BG2).pack(pady=3)
        tk.Label(header, text="p r e s e n t s",
                 font=("Courier New", 7, "italic"), fg=WHITE_DIM, bg=BG2).pack()
        tk.Frame(header, bg=RED2, height=1).pack(fill="x", pady=3)
        tk.Label(header,
                 text="D I R E C T X  12  G L O B A L  U P G R A D E  T O O L",
                 font=("Courier New", 16, "bold"), fg=WHITE, bg=BG2).pack(pady=3)
        tk.Label(header,
                 text="DIRECTX 12 AGILITY SDK  .  LATEST PREVIEW EDITION  .  GLOBAL DLL INJECTOR",
                 font=("Courier New", 7), fg=WHITE_DIM, bg=BG2).pack(pady=1)
        self.scan_canvas = tk.Canvas(header, height=8, bg=BG2, highlightthickness=0)
        self.scan_canvas.pack(fill="x", pady=2)

        tk.Frame(self, bg=RED, height=2).pack(fill="x")

        body = tk.Frame(self, bg=BG, padx=18, pady=4)
        body.pack(fill="both", expand=True)

        # ── STEP 01 — SOURCE ──────────────────────────────────────────────────
        self._section_label(body, "01", "SOURCE  —  get the latest Agility SDK")

        fetch_outer = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        fetch_outer.pack(fill="x", pady=3)

        # version row: label + version badge + LAST CHECKED + REFRESH btn
        badge_row = tk.Frame(fetch_outer, bg=BG3)
        badge_row.pack(fill="x", padx=8, pady=4)

        tk.Label(badge_row, text="Latest Preview:",
                 font=FONT_SMALL, fg=WHITE_DIM, bg=BG3).pack(side="left")

        self.version_label = tk.Label(badge_row,
                                       text="  [ checking... ]",
                                       font=("Courier New", 9, "bold"),
                                       fg=AMBER, bg=BG3)
        self.version_label.pack(side="left", padx=4)

        self.checked_label = tk.Label(badge_row,
                                       text="",
                                       font=("Courier New", 7),
                                       fg=WHITE_FAINT, bg=BG3)
        self.checked_label.pack(side="left", padx=6)

        # refresh button — small, right-aligned
        self.refresh_btn = tk.Button(badge_row,
                                      text=" ↻ REFRESH ",
                                      font=("Courier New", 8, "bold"),
                                      bg=BG3, fg=WHITE_DIM,
                                      activebackground=WHITE_DIM, activeforeground=BG,
                                      relief="flat", bd=0, padx=6, pady=2,
                                      cursor="hand2",
                                      command=self._manual_version_check,
                                      highlightbackground=BORDER2, highlightthickness=1)
        self.refresh_btn.pack(side="right", padx=4)
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.config(bg=WHITE_DIM, fg=BG))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.config(bg=BG3, fg=WHITE_DIM))

        # FETCH button
        self.fetch_btn = tk.Button(fetch_outer,
                                    text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                                    font=("Courier New", 10, "bold"),
                                    bg="#1A0A00", fg=AMBER,
                                    activebackground=AMBER, activeforeground=BG,
                                    relief="flat", bd=0, pady=9,
                                    cursor="hand2",
                                    command=self._start_fetch)
        self.fetch_btn.pack(fill="x", padx=8, pady=3)
        self.fetch_btn.bind("<Enter>", lambda e: self.fetch_btn.config(bg=AMBER, fg=BG))
        self.fetch_btn.bind("<Leave>", lambda e: self.fetch_btn.config(bg="#1A0A00", fg=AMBER))

        # download bar
        self.dl_canvas = tk.Canvas(fetch_outer, height=14, bg=BG3, highlightthickness=0)
        self.dl_canvas.pack(fill="x", padx=8)
        self.dl_canvas.bind("<Configure>",
                             lambda e: self._draw_dl_bar(self._dl_progress if hasattr(self, "_dl_progress") else 0.0))

        self.fetch_status = tk.Label(fetch_outer,
                                      text="  -  click above to download and extract latest preview DLLs",
                                      font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.fetch_status.pack(fill="x", padx=8, pady=3)

        # OR manual
        tk.Label(fetch_outer, text="— OR select folder manually —",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG3).pack(pady=2)

        r1 = tk.Frame(fetch_outer, bg=BG3)
        r1.pack(fill="x", padx=8, pady=3)
        self.src_entry = tk.Entry(r1, textvariable=self.source_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.src_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._btn(r1, " BROWSE ", self._browse_source, side="left", padx=5)

        self.src_status = tk.Label(fetch_outer, text="  -  awaiting source path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.src_status.pack(fill="x", padx=8, pady=3)

        # ── STEP 02 — TARGET ──────────────────────────────────────────────────
        self._section_label(body, "02", "TARGET  —  drive or folder to scan")

        s2 = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        s2.pack(fill="x", pady=3)
        tk.Label(s2, text="  Drive or folder to recursively scan and overwrite:",
                 font=FONT_SMALL, fg=WHITE_DIM, bg=BG3, anchor="w").pack(fill="x", padx=8, pady=4)
        r2 = tk.Frame(s2, bg=BG3)
        r2.pack(fill="x", padx=8, pady=4)
        self.tgt_entry = tk.Entry(r2, textvariable=self.target_path,
                                   font=FONT_LOG, bg="#0C0606", fg=RED_BRIGHT,
                                   insertbackground=RED_BRIGHT, relief="flat",
                                   highlightbackground=RED_DIM, highlightthickness=1, bd=4)
        self.tgt_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._btn(r2, " BROWSE ", self._browse_target, side="left", padx=5)
        self.tgt_status = tk.Label(s2, text="  -  awaiting target path...",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG3, anchor="w")
        self.tgt_status.pack(fill="x", padx=8, pady=3)

        # ── EXECUTE BUTTON — always visible, right here ───────────────────────
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=5)

        self.run_btn = tk.Button(body,
                                  text="  EXECUTE GLOBAL UPGRADE  ",
                                  font=("Courier New", 14, "bold"),
                                  bg="#0A2A0A", fg="#00FF66",
                                  activebackground="#00FF66", activeforeground="#000000",
                                  relief="flat", bd=0, pady=14,
                                  cursor="hand2",
                                  command=self._start_upgrade)
        self.run_btn.pack(fill="x")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg="#000000"))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        tk.Frame(body, bg="#003300", height=2).pack(fill="x", pady=5)

        self._glow_alpha = 0.0
        self._glow_dir   = 1
        self._pulse_btn()

        # ── PROGRESS ──────────────────────────────────────────────────────────
        tk.Label(body, text="// OPERATION PROGRESS",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x")
        self.prog_canvas = tk.Canvas(body, height=20, bg=BG3,
                                      highlightbackground=BORDER2, highlightthickness=1)
        self.prog_canvas.pack(fill="x", pady=2)
        self.prog_canvas.bind("<Configure>", lambda e: self._draw_progress(self._progress))
        self.prog_label = tk.Label(body,
                                    text="STANDBY  -  fetch SDK, pick target, execute",
                                    font=FONT_SMALL, fg=WHITE_FAINT, bg=BG, anchor="w")
        self.prog_label.pack(fill="x")

        stats = tk.Frame(body, bg=BG)
        stats.pack(fill="x", pady=4)
        self.stat_found    = self._stat_box(stats, "FOUND",    "0")
        self.stat_replaced = self._stat_box(stats, "REPLACED", "0")
        self.stat_skipped  = self._stat_box(stats, "SKIPPED",  "0")

        # ── LOG ───────────────────────────────────────────────────────────────
        tk.Label(body, text="// TRANSMISSION LOG",
                 font=FONT_BRAND, fg=RED2, bg=BG, anchor="w").pack(fill="x", pady=2)
        log_wrap = tk.Frame(body, bg=BG3, highlightbackground=BORDER2, highlightthickness=1)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(log_wrap, height=4, bg="#070404", fg=WHITE_DIM,
                                 font=FONT_LOG, relief="flat", insertbackground=RED,
                                 selectbackground=RED_DIM, wrap="word", bd=6)
        self.log_text.pack(side="left", fill="both", expand=True)
        vsb = tk.Scrollbar(log_wrap, command=self.log_text.yview,
                            bg=BG3, troughcolor=BG3, activebackground=RED2)
        vsb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=vsb.set)
        self.log_text.tag_config("header", foreground=RED_BRIGHT)
        self.log_text.tag_config("ok",     foreground=GREEN)
        self.log_text.tag_config("warn",   foreground=AMBER)
        self.log_text.tag_config("err",    foreground=RED_BRIGHT)
        self.log_text.tag_config("dim",    foreground=WHITE_FAINT)
        self.log_text.tag_config("accent", foreground=WHITE_DIM)
        self.log_text.tag_config("credit", foreground=RED)
        self.log_text.tag_config("amber",  foreground=AMBER)
        self._log_welcome()

        # ── FOOTER ────────────────────────────────────────────────────────────
        tk.Frame(self, bg=RED2, height=2).pack(fill="x", side="bottom")
        foot = tk.Frame(self, bg=BG2, pady=5)
        foot.pack(fill="x", side="bottom")
        tk.Label(foot, text="V E R S A C E   W A T E R F A L L",
                 font=("Courier New", 9, "bold"), fg=RED, bg=BG2).pack()
        tk.Label(foot,
                 text="DirectX 12 Agility SDK Global Upgrade Tool  .  Run as Administrator for best results",
                 font=("Courier New", 7), fg=WHITE_FAINT, bg=BG2).pack()

        self._dl_progress = 0.0

    # ──────────────────────────────────────────────────────────────────────────
    #  HELPERS
    # ──────────────────────────────────────────────────────────────────────────
    def _section_label(self, parent, num, desc):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=6)
        tk.Label(f, text=f" {num} ", font=("Courier New", 11, "bold"),
                 fg=WHITE, bg=RED2, padx=6).pack(side="left")
        tk.Label(f, text=f"  {desc}", font=FONT_LABEL, fg=WHITE_DIM, bg=BG).pack(side="left")

    def _btn(self, parent, text, cmd, side="left", padx=0):
        b = tk.Button(parent, text=text, font=FONT_BRAND,
                       bg=RED_DIM, fg=WHITE_DIM,
                       activebackground=RED, activeforeground=WHITE,
                       relief="flat", bd=0, padx=10, pady=5,
                       cursor="hand2", command=cmd,
                       highlightbackground=RED2, highlightthickness=1)
        b.pack(side=side, padx=padx)
        b.bind("<Enter>", lambda e: b.config(bg=RED2, fg=WHITE))
        b.bind("<Leave>", lambda e: b.config(bg=RED_DIM, fg=WHITE_DIM))
        return b

    def _stat_box(self, parent, label, value):
        f = tk.Frame(parent, bg=BG3, highlightbackground=BORDER2,
                      highlightthickness=1, padx=16, pady=8)
        f.pack(side="left", expand=True, fill="x", padx=3)
        tk.Label(f, text=f"// {label}", font=("Courier New", 7, "bold"),
                 fg=WHITE_FAINT, bg=BG3).pack()
        v = tk.Label(f, text=value, font=("Courier New", 18, "bold"), fg=RED, bg=BG3)
        v.pack()
        return v

    # ──────────────────────────────────────────────────────────────────────────
    #  ANIMATIONS
    # ──────────────────────────────────────────────────────────────────────────

    def _pulse_btn(self):
        """Animate execute button AND refresh button glow."""
        try:
            if self.is_running:
                self.after(80, self._pulse_btn)
                return
            self._glow_alpha += 0.05 * self._glow_dir
            if self._glow_alpha >= 1.0:
                self._glow_alpha = 1.0
                self._glow_dir = -1
            elif self._glow_alpha <= 0.0:
                self._glow_alpha = 0.0
                self._glow_dir = 1
            a = self._glow_alpha
            # green execute button pulse
            r = int(0x0A + a * (0x1A - 0x0A))
            g = int(0x2A + a * (0x5A - 0x2A))
            b = int(0x0A + a * (0x1A - 0x0A))
            self.run_btn.config(bg=f"#{r:02X}{g:02X}{b:02X}")
            # red refresh button pulse
            rr = int(0x4A + a * (0x99 - 0x4A))
            self.refresh_btn.config(bg=f"#{rr:02X}0A0A")
            self.after(40, self._pulse_btn)
        except Exception:
            pass

    def _draw_btn_glow(self, alpha):
        pass  # no longer used

    def _animate_noise(self):
        try:
            c = self.noise_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            for x in range(0, w, 7):
                if random.random() < 0.07:
                    ch = random.choice(self._static_chars)
                    intensity = random.random()
                    col = RED2 if intensity > 0.6 else (RED_DIM if intensity > 0.3 else WHITE_FAINT)
                    c.create_text(x, 10, text=ch, font=("Courier New", 6), fill=col)
                elif random.random() < 0.03:
                    c.create_rectangle(x, 0, x + 5, 20, fill=RED_DIM, outline="")
            self.after(130, self._animate_noise)
        except Exception:
            pass

    def _animate_scan(self):
        try:
            c = self.scan_canvas
            c.delete("all")
            w = c.winfo_width() or 860
            t = time.time()
            for i in range(5):
                phase = (t * 45 + i * 28) % (w + 80) - 40
                alpha = 1.0 - abs(i - 2) / 3.5
                rv = int(0x55 + alpha * (0xBB - 0x55))
                col = f"#{rv:02X}0000"
                c.create_rectangle(phase, i, phase + 35, i + 2, fill=col, outline="")
            self.after(30, self._animate_scan)
        except Exception:
            pass

    def _draw_progress(self, fraction):
        self._progress = max(0.0, min(1.0, fraction))
        c = self.prog_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 24
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._progress > 0:
            fw = int(w * self._progress)
            c.create_rectangle(0, 0, fw, h, fill=RED_DIM, outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill=RED2, outline="")
            c.create_rectangle(fw - 3, 0, fw, h, fill=RED_BRIGHT, outline="")
        col = WHITE if self._progress > 0.1 else WHITE_FAINT
        c.create_text(w // 2, h // 2, text=f"{int(self._progress * 100)}%",
                       fill=col, font=FONT_SMALL, anchor="center")

    def _draw_dl_bar(self, fraction):
        self._dl_progress = max(0.0, min(1.0, fraction))
        c = self.dl_canvas
        c.delete("all")
        w = c.winfo_width() or 800
        h = 18
        c.create_rectangle(0, 0, w, h, fill=BG3, outline="")
        if self._dl_progress > 0:
            fw = int(w * self._dl_progress)
            c.create_rectangle(0, 0, fw, h, fill="#1A0A00", outline="")
            c.create_rectangle(0, 0, fw, h // 2, fill="#3A1800", outline="")
            c.create_rectangle(fw - 2, 0, fw, h, fill=AMBER, outline="")
        if self._dl_progress > 0:
            pct = int(self._dl_progress * 100)
            c.create_text(w // 2, h // 2, text=f"{pct}%",
                           fill=AMBER if self._dl_progress > 0.1 else WHITE_FAINT,
                           font=FONT_SMALL, anchor="center")

    # ──────────────────────────────────────────────────────────────────────────
    #  LOG
    # ──────────────────────────────────────────────────────────────────────────
    def _log_welcome(self):
        self._log("", "dim")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("  //  V E R S A C E   W A T E R F A L L                    //", "credit")
        self._log("  //  DirectX 12 Global Upgrade Tool  -  READY             //", "header")
        self._log("  ////////////////////////////////////////////////////////////", "dim")
        self._log("", "dim")
        self._log("  Targets : D3D12Core.dll  |  d3d12SDKLayers.dll", "accent")
        self._log("  Fetch latest SDK or select source manually.", "dim")
        self._log("", "dim")

    def _log(self, msg, tag="dim"):
        self.log_text.insert("end", msg + "\n", tag)
        self.log_text.see("end")

    def _log_ts(self, msg, tag="dim"):
        self._log(f"  [{time.strftime('%H:%M:%S')}]  {msg}", tag)

    # ──────────────────────────────────────────────────────────────────────────
    #  AUTO FETCH
    # ──────────────────────────────────────────────────────────────────────────
    def _startup_version_check(self):
        """On launch: silently query NuGet and show latest version. No download."""
        self._run_version_check()

    def _manual_version_check(self):
        """Triggered by the refresh button."""
        self.refresh_btn.config(text=" ↻ ... ", state="disabled")
        self.version_label.config(text="  [ checking... ]", fg=AMBER)
        self.checked_label.config(text="")
        threading.Thread(target=self._run_version_check, daemon=True).start()

    def _run_version_check(self):
        """Core version check logic — used by both startup and refresh."""
        try:
            self.after(0, lambda: self.version_label.config(
                text="  [ checking... ]", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode())
            previews = [v for v in data.get("versions", []) if "preview" in v.lower()]
            ts = time.strftime("%H:%M:%S")
            if previews:
                latest = previews[-1]
                self.after(0, lambda: self.version_label.config(
                    text=f"  [ {latest} ]", fg=GREEN))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
                self.after(0, lambda: self.fetch_status.config(
                    text=f"  +  latest preview: {latest}  —  click FETCH to download",
                    fg=WHITE_DIM))
                self._log_ts(f"NuGet check [{ts}]: latest preview = {latest}", "ok")
                self._log_ts("Click FETCH to download and use it.", "dim")
            else:
                self.after(0, lambda: self.version_label.config(
                    text="  [ none found ]", fg=AMBER))
                self.after(0, lambda: self.checked_label.config(
                    text=f"checked {ts}", fg=WHITE_FAINT))
        except Exception as e:
            ts = time.strftime("%H:%M:%S")
            self.after(0, lambda: self.version_label.config(
                text="  [ offline? ]", fg=WHITE_FAINT))
            self.after(0, lambda: self.checked_label.config(
                text=f"failed {ts}", fg=RED_DIM))
            self.after(0, lambda: self.fetch_status.config(
                text="  !  could not reach NuGet — check connection", fg=AMBER))
        finally:
            self.after(0, lambda: self.refresh_btn.config(
                text=" ↻ REFRESH ", state="normal"))

    def _start_fetch(self):
        if self.is_downloading or self.is_running:
            return
        self.is_downloading = True
        self.fetch_btn.config(text="//  FETCHING...  //", bg="#2A1500", state="disabled")
        self.fetch_status.config(text="  ...  connecting to NuGet...", fg=AMBER)
        self._draw_dl_bar(0.0)
        self._log("", "dim")
        self._log_ts("AUTO-FETCH INITIATED", "amber")
        self._log_ts("Querying NuGet for latest Agility SDK preview...", "dim")
        threading.Thread(target=self._run_fetch, daemon=True).start()

    def _run_fetch(self):
        try:
            # ── 1. get version list ────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  fetching version list from NuGet...", fg=AMBER))
            req = urllib.request.Request(NUGET_VERSIONS_URL,
                                          headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode())

            all_versions = data.get("versions", [])
            preview_versions = [v for v in all_versions if "preview" in v.lower()]

            if not preview_versions:
                raise RuntimeError("No preview versions found on NuGet.")

            latest = preview_versions[-1]
            self._log_ts(f"Latest preview: {latest}", "ok")
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

            # ── 2. download nupkg ─────────────────────────────────────────────
            dl_url = NUGET_DOWNLOAD_URL.format(version=latest)
            self._log_ts(f"Downloading: {dl_url}", "dim")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  ...  downloading {latest}...", fg=AMBER))

            tmp_dir = tempfile.mkdtemp(prefix="dx12_agility_")
            nupkg_path = os.path.join(tmp_dir, f"agility_{latest}.nupkg")

            # download with progress
            req2 = urllib.request.Request(dl_url,
                                           headers={"User-Agent": "DX12UpgradeTool/1.0"})
            with urllib.request.urlopen(req2, timeout=60) as response:
                total_size = int(response.headers.get("Content-Length", 0))
                downloaded = 0
                chunk_size = 65536
                with open(nupkg_path, "wb") as f:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size > 0:
                            frac = downloaded / total_size
                            self.after(0, lambda p=frac: self._draw_dl_bar(p))
                            self.after(0, lambda d=downloaded, t=total_size: self.fetch_status.config(
                                text=f"  ...  downloading {d // 1024} KB / {t // 1024} KB",
                                fg=AMBER))

            self._draw_dl_bar(1.0)
            self._log_ts(f"Download complete: {os.path.getsize(nupkg_path) // 1024} KB", "ok")

            # ── 3. extract DLLs ───────────────────────────────────────────────
            self.after(0, lambda: self.fetch_status.config(
                text="  ...  extracting DLLs from package...", fg=AMBER))
            self._log_ts("Extracting DLLs from .nupkg...", "dim")

            extract_dir = os.path.join(tmp_dir, "extracted")
            os.makedirs(extract_dir, exist_ok=True)

            found_dlls = {}
            with zipfile.ZipFile(nupkg_path, "r") as zf:
                all_entries = zf.namelist()
                for target_dll in TARGET_FILES:
                    # search for the dll - prefer x64 path
                    candidates = [e for e in all_entries
                                  if e.lower().endswith(target_dll.lower())]
                    # prefer x64
                    x64_candidates = [e for e in candidates if "x64" in e.lower()]
                    chosen = x64_candidates[0] if x64_candidates else (candidates[0] if candidates else None)
                    if chosen:
                        dest_path = os.path.join(extract_dir, target_dll)
                        with zf.open(chosen) as src, open(dest_path, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        found_dlls[target_dll] = dest_path
                        self._log_ts(f"  Extracted: {target_dll}  <-  {chosen}", "ok")
                    else:
                        self._log_ts(f"  NOT FOUND: {target_dll}", "warn")

            if not found_dlls:
                raise RuntimeError("Could not find any target DLLs in the package.")

            # clean up old temp dir if any
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                try:
                    shutil.rmtree(self._temp_sdk_dir)
                except Exception:
                    pass
            self._temp_sdk_dir = tmp_dir

            # set source path
            self.after(0, lambda: self.source_path.set(extract_dir))
            self.after(0, lambda: self.src_status.config(
                text=f"  +  auto-set from NuGet: {extract_dir}", fg=GREEN))
            self.after(0, lambda: self.src_entry.config(fg=GREEN))

            dll_list = ", ".join(found_dlls.keys())
            self._log_ts(f"Source DLLs ready: {dll_list}", "ok")
            self._log_ts(f"SDK version: {latest}", "ok")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  +  SDK {latest} ready — {dll_list}", fg=GREEN))
            self.after(0, lambda: self.fetch_btn.config(
                text=f"//  SDK {latest}  -  READY  //", bg="#001A00"))
            self.after(0, lambda: self.version_label.config(
                text=f"  [ {latest} ]", fg=GREEN))

        except Exception as e:
            self._log_ts(f"FETCH FAILED: {e}", "err")
            self.after(0, lambda: self.fetch_status.config(
                text=f"  !  fetch failed: {e}", fg=RED_BRIGHT))
            self.after(0, lambda: self.fetch_btn.config(
                text="//  FETCH LATEST PREVIEW SDK FROM NUGET  //",
                bg="#1A0A00", fg=AMBER, state="normal"))
            self.after(0, lambda: self._draw_dl_bar(0.0))
        finally:
            self.is_downloading = False
            self.after(0, lambda: self.fetch_btn.config(state="normal"))

    # ──────────────────────────────────────────────────────────────────────────
    #  MANUAL BROWSE
    # ──────────────────────────────────────────────────────────────────────────
    def _browse_source(self):
        p = filedialog.askdirectory(
            title="Select folder with updated D3D12Core.dll / d3d12SDKLayers.dll")
        if not p:
            return
        self.source_path.set(p)
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(p, f))]
        if found:
            self.src_status.config(text=f"  +  validated: {', '.join(found)}", fg=GREEN)
            self._log_ts(f"Source (manual): {p}", "ok")
        else:
            self.src_status.config(text="  !  WARNING - DLLs not found in this folder", fg=AMBER)
            self._log_ts(f"Source set - DLLs not detected: {p}", "warn")

    def _browse_target(self):
        p = filedialog.askdirectory(title="Select target drive or folder to scan")
        if not p:
            return
        self.target_path.set(p)
        self.tgt_status.config(text=f"  +  target locked: {p}", fg=GREEN)
        self._log_ts(f"Target: {p}", "ok")

    # ──────────────────────────────────────────────────────────────────────────
    #  UPGRADE ENGINE
    # ──────────────────────────────────────────────────────────────────────────
    def _start_upgrade(self):
        if self.is_running or self.is_downloading:
            return
        src = self.source_path.get().strip()
        tgt = self.target_path.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("Source Missing", "Please fetch or select a source folder (Step 01).")
            return
        if not tgt or not os.path.isdir(tgt):
            messagebox.showerror("Target Missing", "Please select a target folder (Step 02).")
            return
        found = [f for f in TARGET_FILES if os.path.isfile(os.path.join(src, f))]
        if not found:
            if not messagebox.askyesno("DLLs Not Found",
                                        "Neither DLL found in source.\nContinue anyway?"):
                return
        ver = self.version_label.cget("text").strip()
        if not messagebox.askyesno("Confirm Global Upgrade",
                                    f"REPLACING all instances of:\n"
                                    f"  D3D12Core.dll\n  d3d12SDKLayers.dll\n\n"
                                    f"SDK: {ver}\nTarget: {tgt}\n\n"
                                    f"This cannot be undone.\nProceed?",
                                    icon="warning"):
            return
        self.is_running = True
        self.total_found = self.total_replaced = self._skipped = 0
        self.run_btn.config(text="  UPGRADING  -  DO NOT CLOSE  ",
                             bg="#001A00", fg="#004400", state="disabled")
        self._draw_progress(0.0)
        for w in (self.stat_found, self.stat_replaced, self.stat_skipped):
            w.config(text="0", fg=RED)
        self._log("", "dim")
        self._log("  ─────────────────────────────────────────────────────", "dim")
        self._log_ts("OPERATION INITIATED", "header")
        self._log_ts(f"SDK     : {ver}", "accent")
        self._log_ts(f"Source  : {src}", "accent")
        self._log_ts(f"Target  : {tgt}", "accent")
        self._log("", "dim")
        threading.Thread(target=self._run_upgrade, args=(src, tgt), daemon=True).start()

    def _run_upgrade(self, src, tgt):
        try:
            self._log_ts("PHASE 1 - scanning filesystem...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 1 / 2  -  scanning for target DLLs...", fg=WHITE_DIM))
            all_files = list(self._walk_files(tgt))
            matches = [(p, f) for p, f in all_files if f in TARGET_FILES]
            total = len(matches)
            self.total_found = total
            self.after(0, lambda: self.stat_found.config(text=str(total), fg=RED))
            self._log_ts(f"Scan complete - {total} DLL(s) found.", "ok")
            if total == 0:
                self._log_ts("Nothing to replace.", "warn")
                self._finish_upgrade(success=True, nothing=True)
                return
            self._log_ts("PHASE 2 - overwriting DLLs...", "accent")
            self.after(0, lambda: self.prog_label.config(
                text="Phase 2 / 2  -  replacing DLLs...", fg=WHITE_DIM))
            replaced = skipped = 0
            for i, (root, fname) in enumerate(matches):
                dest     = os.path.join(root, fname)
                src_file = os.path.join(src, fname)
                if not os.path.isfile(src_file):
                    self._log_ts(f"  SKIP  {dest}", "warn")
                    skipped += 1
                else:
                    try:
                        shutil.copy2(src_file, dest)
                        replaced += 1
                        self._log_ts(f"  DONE  {dest}", "ok")
                    except PermissionError:
                        self._log_ts(f"  DENY  {dest}", "err")
                        skipped += 1
                    except Exception as ex:
                        self._log_ts(f"  ERR   {dest} - {ex}", "err")
                        skipped += 1
                frac = (i + 1) / total
                self.after(0, lambda f=frac: self._draw_progress(f))
                self.after(0, lambda r=replaced: self.stat_replaced.config(text=str(r), fg=RED))
                self.after(0, lambda s=skipped: self.stat_skipped.config(
                    text=str(s), fg=AMBER if s else RED))
            self.total_replaced = replaced
            self._skipped = skipped
            self._finish_upgrade(success=True)
        except Exception as e:
            self._log_ts(f"CRITICAL FAILURE: {e}", "err")
            self._finish_upgrade(success=False)

    def _walk_files(self, root):
        for dirpath, dirnames, filenames in os.walk(root, topdown=True,
                                                     onerror=lambda e: None):
            dirnames[:] = [d for d in dirnames
                           if d not in {"$Recycle.Bin", "System Volume Information"}]
            for fn in filenames:
                yield (dirpath, fn)

    def _finish_upgrade(self, success=True, nothing=False):
        self.is_running = False
        self.after(0, self._on_finish, success, nothing)

    def _on_finish(self, success, nothing):
        self.run_btn.config(
            text="  EXECUTE GLOBAL UPGRADE  ",
            bg="#0A2A0A", fg="#00FF66", state="normal")
        self.run_btn.bind("<Enter>", lambda e: self.run_btn.config(bg="#00FF66", fg=BG))
        self.run_btn.bind("<Leave>", lambda e: self.run_btn.config(bg="#0A2A0A", fg="#00FF66"))
        if nothing:
            self._draw_progress(1.0)
            self.prog_label.config(text="Scan complete - no matching DLLs found.", fg=AMBER)
            self._log_ts("Nothing replaced.", "warn")
        elif success:
            self._draw_progress(1.0)
            self.prog_label.config(
                text=f"COMPLETE  -  {self.total_replaced} replaced  /  {self._skipped} skipped",
                fg=GREEN)
            self._log("", "dim")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            self._log_ts("UPGRADE COMPLETE", "header")
            self._log_ts(f"  Found    : {self.total_found}", "ok")
            self._log_ts(f"  Replaced : {self.total_replaced}", "ok")
            self._log_ts(f"  Skipped  : {self._skipped}", "warn" if self._skipped else "dim")
            self._log_ts("DirectX 12 Agility SDK globally upgraded.", "ok")
            self._log_ts("// VERSACE WATERFALL", "credit")
            self._log("  ─────────────────────────────────────────────────────", "dim")
            messagebox.showinfo("Upgrade Complete",
                                 f"Global upgrade finished.\n\n"
                                 f"  Replaced : {self.total_replaced}\n"
                                 f"  Skipped  : {self._skipped}\n\n"
                                 f"DirectX 12 Agility SDK updated.\n\n// VERSACE WATERFALL")
        else:
            self._draw_progress(0.0)
            self.prog_label.config(text="OPERATION FAILED - see log", fg=RED_BRIGHT)

    def _on_close(self):
        """Handle window close — clean up and exit fully."""
        try:
            if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
                shutil.rmtree(self._temp_sdk_dir)
        except Exception:
            pass
        self.destroy()
        import sys
        sys.exit(0)

    def destroy(self):
        # cleanup temp dir on exit
        if self._temp_sdk_dir and os.path.isdir(self._temp_sdk_dir):
            try:
                shutil.rmtree(self._temp_sdk_dir)
            except Exception:
                pass
        super().destroy()


if __name__ == "__main__":
    app = DX12Tool()
    app.mainloop()
