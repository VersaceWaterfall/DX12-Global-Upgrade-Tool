"""
Regenerate the README screenshots from a staged DEMO library.

    python tools/demo_screenshots.py

The screenshots in docs/screenshots/ must never show a real person's game
library, so this script builds a fake one: inert stand-in installs (see
tests/pe_factory.py) named after well-known games, each staged in a different
state, with real cover art fetched by Steam app id. Nothing here reads the
machine's launchers, and settings / caches / logs all go to a temp folder.

The states shown are ILLUSTRATIVE. They say nothing about the real games.

Windows only; needs a display and a network connection (covers + SDK feed).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import traceback

os.environ["VW_SCALE"] = os.environ.get("VW_DEMO_SCALE", "1.0")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import sandbox                                   # noqa: E402
import cover_art                                 # noqa: E402
import engine as engine_mod                      # noqa: E402
import game_library as glib                      # noqa: E402
import pe_factory as pf                          # noqa: E402
import ui_kit as ui                              # noqa: E402
import dx12_upgrade_tool as T                    # noqa: E402

OUT = os.path.join(ROOT, "docs", "screenshots")
TMP = tempfile.mkdtemp(prefix="vw_demo_")
WINDOW = "1500x800+40+30"

# name, Steam app id, folder, requested SDK, bundled build, extras
DEMO = [
    ("Cyberpunk 2077",            1091500, "Cyberpunk 2077",        618, (721, 3), {}),
    ("Baldur's Gate 3",           1086940, "Baldurs Gate 3",        618, (618, 1), {}),
    ("Monster Hunter Wilds",      2246340, "MonsterHunterWilds",    620, (620, 1), {}),
    ("Starfield",                 1716740, "Starfield",             619, (619, 1), {}),
    ("Hogwarts Legacy",            990080, "Hogwarts Legacy",       611, (721, 3), {}),
    ("Path of Exile 2",           2694490, "Path of Exile 2",      None, (719, 1), {}),
    ("ELDEN RING",                1245620, "ELDEN RING",            618, (618, 1),
     {"anticheat": "EasyAntiCheat"}),
    ("Black Myth: Wukong",        2358720, "BlackMythWukong",       618, (618, 5), {}),
    ("S.T.A.L.K.E.R. 2: Heart of Chornobyl", 1643320, "STALKER 2",  619, (619, 6), {}),
    ("Forza Horizon 5",           1551360, "ForzaHorizon5",         616, (616, 1), {}),
    ("Red Dead Redemption 2",     1174180, "Red Dead Redemption 2", 611, (611, 2), {}),
    ("Palworld",                  1623730, "Palworld",             None, None, {}),
]


def neutral_library_root():
    """Somewhere whose path doesn't contain a user name — it is shown on screen."""
    for base in (r"C:\DemoLibrary", os.path.join(os.environ.get("PUBLIC", TMP),
                                                 "DemoLibrary")):
        try:
            if os.path.exists(base):
                continue
            os.makedirs(os.path.join(base, "steamapps", "common"))
            return base
        except OSError:
            continue
    base = os.path.join(TMP, "DemoLibrary")
    os.makedirs(os.path.join(base, "steamapps", "common"))
    return base


LIB = neutral_library_root()
games = []
for name, appid, folder, request, core, extra in DEMO:
    root = os.path.join(LIB, "steamapps", "common", folder)
    sandbox.stage_game(root, request=request, core=core)
    if extra.get("anticheat"):
        os.makedirs(os.path.join(root, extra["anticheat"]), exist_ok=True)
    games.append(glib.Game(name, root, "Steam", str(appid)))

# ── isolate from the real machine ───────────────────────────────────────────
T.LOG_DIR = os.path.join(TMP, "logs")
cover_art.COVER_DIR = os.path.join(TMP, "covers")
cover_art.META_PATH = os.path.join(TMP, "steam_meta.json")


class DemoSettings(T.Settings):
    def __init__(self):
        super().__init__(os.path.join(TMP, "settings.json"))
        self["kind"] = "all"

    def save(self):
        pass


T.Settings = DemoSettings
T.updater.check = lambda *a, **k: None        # no update marker in a screenshot
T.updater.cleanup = lambda *a, **k: False
glib.find_games = lambda on_progress=None: list(games)
engine_mod.running_images = lambda: (set(), set())
ui.confirm = lambda *a, **k: False            # a screenshot run changes nothing
ui.inform = lambda *a, **k: None

app = T.App()
app.geometry(WINDOW)
app.engine.manifest = engine_mod.Manifest(os.path.join(TMP, "manifest.json"))


def snap(name):
    app.update_idletasks()
    app.update()
    os.makedirs(OUT, exist_ok=True)
    out = os.path.join(OUT, name)
    ps = f'''
Add-Type -AssemblyName System.Drawing
$b = New-Object System.Drawing.Bitmap({app.winfo_width()}, {app.winfo_height()})
$g = [System.Drawing.Graphics]::FromImage($b)
$g.CopyFromScreen({app.winfo_rootx()}, {app.winfo_rooty()}, 0, 0, $b.Size)
$b.Save("{out.replace(chr(92), chr(92) * 2)}", [System.Drawing.Imaging.ImageFormat]::Png)
'''
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   capture_output=True, timeout=60)
    print(f"  {name}  {os.path.getsize(out) // 1024} KB" if os.path.exists(out)
          else f"  {name}  FAILED")


def by_name(n):
    return next(e for e in app.entries.values() if e.name == n)


def step1():
    app.lift()
    app.focus_force()
    app._focus(by_name("Cyberpunk 2077").key)
    app.after(700, lambda: (snap("hero.png"), step2()))


def step2():
    app._focus(None)
    app.after(600, lambda: (snap("overview.png"), step3()))


def step3():
    app._toggle_view()
    app._focus(by_name("Baldur's Gate 3").key)
    app.after(600, lambda: (snap("list.png"), app.after(200, app.destroy)))


def poll(n=0):
    try:
        if not app.scanning and app.entries:
            covers = sum(1 for e in app.entries.values() if e.cover_b64)
            dims = all(e.cover_dim_b64 for e in app.entries.values()
                       if e.ga.state == "nosdk" and e.cover_b64)
            if (covers == len(app.entries) and dims) or n > 600:
                print(f"covers {covers}/{len(app.entries)}")
                app.after(900, step1)
                return
        if n > 900:
            app.destroy()
            return
        app.after(100, lambda: poll(n + 1))
    except Exception:
        traceback.print_exc()
        app.destroy()


app.after(1200, lambda: poll(0))
app.after(240000, app.destroy)
try:
    app.mainloop()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
    if os.path.basename(LIB) == "DemoLibrary" and not LIB.startswith(TMP):
        shutil.rmtree(LIB, ignore_errors=True)
