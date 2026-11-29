"""
game_library.py  —  Windows installed-game discovery + native icon extraction.

Pure standard library. No third-party dependencies, so the PyInstaller
--onefile build stays self-contained.

Two things live here:

  1. DISCOVERY  — ask every game launcher on the machine what it has installed,
                  rather than guessing from folder names. Each launcher keeps an
                  authoritative manifest (Steam .acf, Epic .item, registry keys),
                  so this is fast and accurate where the old drive-walk was slow
                  and heuristic.

  2. ICONS      — pull the real icon out of a game's .exe via Win32 and hand back
                  a base64 PNG that tkinter's PhotoImage can load directly.
                  Tk only base64-decodes GIF/PNG for -data, which is why we
                  encode PNG (with alpha) rather than the simpler PPM.

Public API:
    find_games(on_progress=None) -> list[Game]
    IconExtractor.get(exe_path, size) -> base64 PNG str | None
    find_sdk_files(root, names_lower, limit) -> list[tuple[dir, filename]]
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import struct
import sys
import zlib

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import winreg


# ═════════════════════════════════════════════════════════════════════════════
#  GAME RECORD
# ═════════════════════════════════════════════════════════════════════════════
class Game:
    """One installed game. `sdk_files` is filled in later by the SDK scan."""

    __slots__ = ("name", "install_dir", "launcher", "app_id", "exe",
                 "icon_b64", "sdk_files", "size_hint")

    def __init__(self, name, install_dir, launcher, app_id=None, exe=None):
        self.name = name
        self.install_dir = install_dir
        self.launcher = launcher
        self.app_id = app_id
        self.exe = exe
        self.icon_b64 = None
        self.sdk_files = []          # list[(dirpath, filename)]
        self.size_hint = 0

    @property
    def key(self):
        return os.path.normcase(os.path.normpath(self.install_dir))

    def __repr__(self):
        return f"<Game {self.name!r} [{self.launcher}] {self.install_dir}>"


# ═════════════════════════════════════════════════════════════════════════════
#  REGISTRY HELPERS
# ═════════════════════════════════════════════════════════════════════════════
def _reg_open(hive, path, wow64=None):
    """Open a key in a specific registry view. Returns None instead of raising."""
    access = winreg.KEY_READ
    if wow64 == 32:
        access |= winreg.KEY_WOW64_32KEY
    elif wow64 == 64:
        access |= winreg.KEY_WOW64_64KEY
    try:
        return winreg.OpenKey(hive, path, 0, access)
    except OSError:
        return None


def _reg_val(key, name):
    try:
        v, _ = winreg.QueryValueEx(key, name)
        return v
    except OSError:
        return None


def _reg_subkeys(key):
    out = []
    try:
        i = 0
        while True:
            out.append(winreg.EnumKey(key, i))
            i += 1
    except OSError:
        pass
    return out


# ═════════════════════════════════════════════════════════════════════════════
#  STEAM
# ═════════════════════════════════════════════════════════════════════════════
_VDF_PAIR = re.compile(r'"([^"]+)"\s+"([^"]*)"')

# Runtimes / redistributables that live in steamapps but are not games.
_STEAM_SKIP_IDS = {
    "228980",    # Steamworks Common Redistributables
    "1070560", "1391110", "1628350",   # Steam Linux Runtimes
    "1493710", "2180100", "858280",    # Proton Experimental / Hotfix / etc
    "2230260", "1826330", "1887720",   # Proton builds
}
_STEAM_SKIP_NAME = re.compile(
    r"^(proton|steam linux runtime|steamworks|steamvr\b|"
    r"soundtrack\b|.*\bdedicated server\b)", re.I)


def _parse_vdf_flat(text):
    """Pull every "key" "value" pair out of a VDF file, ignoring nesting.

    Good enough for appmanifest files, where the keys we want (appid, name,
    installdir) are unique at the top level.
    """
    out = {}
    for k, v in _VDF_PAIR.findall(text):
        out.setdefault(k.lower(), v)
    return out


def _steam_root():
    for hive, path, wow in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", None),
                            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", 32),
                            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", 64)):
        k = _reg_open(hive, path, wow)
        if not k:
            continue
        with k:
            p = _reg_val(k, "SteamPath") or _reg_val(k, "InstallPath")
        if p and os.path.isdir(p):
            return os.path.normpath(p)
    return None


def _steam_libraries(steam_root):
    """Every Steam library folder, including ones on other drives."""
    libs = [steam_root]
    vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    try:
        with open(vdf, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return libs
    # "path" entries are the library roots; other keys are sizes/ids we ignore.
    for k, v in _VDF_PAIR.findall(text):
        if k.lower() == "path":
            p = os.path.normpath(v.replace("\\\\", "\\"))
            if os.path.isdir(p):
                libs.append(p)
    # normcase dedupe, preserving order
    seen, out = set(), []
    for p in libs:
        n = os.path.normcase(p)
        if n not in seen:
            seen.add(n)
            out.append(p)
    return out


def detect_steam():
    root = _steam_root()
    if not root:
        return []
    games = []
    for lib in _steam_libraries(root):
        apps = os.path.join(lib, "steamapps")
        try:
            entries = os.listdir(apps)
        except OSError:
            continue
        for fn in entries:
            if not (fn.startswith("appmanifest_") and fn.endswith(".acf")):
                continue
            try:
                with open(os.path.join(apps, fn), "r",
                          encoding="utf-8", errors="replace") as f:
                    m = _parse_vdf_flat(f.read())
            except OSError:
                continue
            appid = m.get("appid", "")
            name = (m.get("name") or "").strip()
            installdir = m.get("installdir") or ""
            if not name or not installdir:
                continue
            if appid in _STEAM_SKIP_IDS or _STEAM_SKIP_NAME.match(name):
                continue
            path = os.path.join(apps, "common", installdir)
            if not os.path.isdir(path):
                continue
            g = Game(name, path, "Steam", appid)
            try:
                g.size_hint = int(m.get("sizeondisk") or 0)
            except ValueError:
                pass
            games.append(g)
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  EPIC GAMES
# ═════════════════════════════════════════════════════════════════════════════
def detect_epic():
    base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                        "Epic", "EpicGamesLauncher", "Data", "Manifests")
    if not os.path.isdir(base):
        return []
    games = []
    for fn in os.listdir(base):
        if not fn.lower().endswith(".item"):
            continue
        try:
            with open(os.path.join(base, fn), "r", encoding="utf-8",
                      errors="replace") as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        loc = m.get("InstallLocation")
        name = m.get("DisplayName") or m.get("AppName")
        if not loc or not name or not os.path.isdir(loc):
            continue
        exe = m.get("LaunchExecutable")
        full_exe = os.path.join(loc, exe) if exe else None
        if full_exe and not os.path.isfile(full_exe):
            full_exe = None
        games.append(Game(name, os.path.normpath(loc), "Epic",
                          m.get("AppName"), full_exe))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  GOG GALAXY
# ═════════════════════════════════════════════════════════════════════════════
def detect_gog():
    games = []
    for wow in (32, 64):
        k = _reg_open(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GOG.com\Games", wow)
        if not k:
            continue
        with k:
            for sub in _reg_subkeys(k):
                sk = _reg_open(winreg.HKEY_LOCAL_MACHINE,
                               rf"SOFTWARE\GOG.com\Games\{sub}", wow)
                if not sk:
                    continue
                with sk:
                    name = _reg_val(sk, "gameName")
                    path = _reg_val(sk, "path")
                    exe = _reg_val(sk, "exe")
                if name and path and os.path.isdir(path):
                    if exe and not os.path.isabs(exe):
                        exe = os.path.join(path, exe)
                    games.append(Game(name, os.path.normpath(path), "GOG", sub,
                                      exe if exe and os.path.isfile(exe) else None))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  UBISOFT CONNECT
# ═════════════════════════════════════════════════════════════════════════════
def detect_ubisoft():
    games = []
    for wow in (32, 64):
        base = r"SOFTWARE\Ubisoft\Launcher\Installs"
        k = _reg_open(winreg.HKEY_LOCAL_MACHINE, base, wow)
        if not k:
            continue
        with k:
            subs = _reg_subkeys(k)
        for sub in subs:
            sk = _reg_open(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{sub}", wow)
            if not sk:
                continue
            with sk:
                d = _reg_val(sk, "InstallDir")
            # Ubisoft leaves orphan keys with no InstallDir after uninstall.
            if not d:
                continue
            d = os.path.normpath(d.replace("/", "\\"))
            if os.path.isdir(d):
                games.append(Game(os.path.basename(d.rstrip("\\")) or d,
                                  d, "Ubisoft", sub))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  EA  /  ORIGIN
# ═════════════════════════════════════════════════════════════════════════════
def detect_ea():
    """EA has no single manifest store; walk its conventional library roots."""
    games, roots = [], []
    for pf in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
               os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")):
        for lib in ("EA Games", "Origin Games"):
            p = os.path.join(pf, lib)
            if os.path.isdir(p):
                roots.append(p)
    for r in roots:
        try:
            for d in os.listdir(r):
                full = os.path.join(r, d)
                if os.path.isdir(full):
                    games.append(Game(d, full, "EA"))
        except OSError:
            pass
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  RIOT
# ═════════════════════════════════════════════════════════════════════════════
def detect_riot():
    games = []
    seen = set()
    installs = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                            "Riot Games", "RiotClientInstalls.json")
    if os.path.isfile(installs):
        try:
            with open(installs, "r", encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            for v in data.values():
                if isinstance(v, str) and os.path.isfile(v):
                    d = os.path.dirname(v)
                    if d not in seen:
                        seen.add(d)
        except (OSError, ValueError):
            pass
    # Riot installs games as siblings under a single root (default C:\Riot Games).
    for base in ("C:\\Riot Games", os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Riot Games")):
        if not os.path.isdir(base):
            continue
        try:
            for d in os.listdir(base):
                full = os.path.join(base, d)
                if os.path.isdir(full) and "riot client" not in d.lower():
                    games.append(Game(d, full, "Riot"))
        except OSError:
            pass
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  BATTLE.NET
# ═════════════════════════════════════════════════════════════════════════════
_BNET_HINTS = ("world of warcraft", "diablo", "overwatch", "hearthstone",
               "starcraft", "heroes of the storm", "call of duty", "warcraft")


def detect_battlenet():
    """Blizzard installs to Program Files roots; product.db is protobuf so we
    match on well-known titles instead."""
    games = []
    for pf in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
               os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")):
        if not os.path.isdir(pf):
            continue
        try:
            entries = os.listdir(pf)
        except OSError:
            continue
        for d in entries:
            lo = d.lower()
            if any(h in lo for h in _BNET_HINTS):
                full = os.path.join(pf, d)
                if os.path.isdir(full):
                    games.append(Game(d, full, "Battle.net"))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  XBOX  /  MICROSOFT STORE
# ═════════════════════════════════════════════════════════════════════════════
def detect_xbox():
    """Modern Game Pass titles land in <drive>\\XboxGames\\<Name>\\Content."""
    games = []
    for d in _all_drives():
        base = os.path.join(d, "XboxGames")
        if not os.path.isdir(base):
            continue
        try:
            entries = os.listdir(base)
        except OSError:
            continue
        for name in entries:
            if name.lower() in ("gamesave", "temp"):
                continue
            content = os.path.join(base, name, "Content")
            target = content if os.path.isdir(content) else os.path.join(base, name)
            if os.path.isdir(target):
                games.append(Game(name, target, "Xbox"))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  UNINSTALL REGISTRY  (catch-all for standalone installers)
# ═════════════════════════════════════════════════════════════════════════════
_PUB_SKIP = re.compile(
    r"microsoft|nvidia|intel|advanced micro|realtek|adobe|google|mozilla|"
    r"oracle|python|dell|hp inc|lenovo|logitech|razer|corsair|asus|msi\b|"
    r"gigabyte|western digital|seagate|malwarebytes|avast|mcafee|norton|"
    r"cisco|citrix|vmware|docker|jetbrains|git for windows|nodejs", re.I)

_NAME_SKIP = re.compile(
    r"redistributable|runtime|\bsdk\b|driver|update for|hotfix|framework|"
    r"visual c\+\+|directx|\.net\b|codec|toolkit|service pack|"
    r"^windows |^microsoft |plugin|add-?on|uninstall", re.I)

# Directories that are never a game install root.
_LOC_SKIP = re.compile(
    r"\\windows\\|\\system32\\|\\syswow64\\|\\windowsapps\\|"
    r"\\common files\\|\\microsoft\b|\\internet explorer\\", re.I)


# Launcher clients themselves are not games.
_LAUNCHER_APPS = re.compile(
    r"^(steam|ubisoft connect|epic games launcher|ea app|ea desktop|origin|"
    r"battle\.net|gog galaxy|riot client|rockstar games launcher|"
    r"xbox|playnite|itch)\b", re.I)

# Files that only ever appear inside a game install. Presence of any one of
# these is what separates a real game from Spotify or WinRAR in the broad
# Add/Remove Programs sweep.
_GAME_MARKER_FILES = frozenset({
    # storefront / DRM
    "steam_api.dll", "steam_api64.dll", "gameoverlayrenderer64.dll",
    "galaxy.dll", "galaxy64.dll", "eossdk-win64-shipping.dll",
    "uplay_r1_loader64.dll", "uplay_r2_loader64.dll",
    # engines
    "unityplayer.dll", "gameassembly.dll", "crashreportclient.exe",
    "godot.windows.exe", "libgodot.dll",
    # graphics / audio middleware
    # NOTE: dxcompiler.dll is deliberately absent — Chromium/Electron apps
    # (Brave, Discord, Slack) ship it for WebGPU, so it flags browsers as games.
    # amd_ags_x64.dll is likewise absent: Zoom ships it for hardware encoding.
    "d3d12core.dll", "d3d12sdklayers.dll",
    "nvngx_dlss.dll", "sl.interposer.dll",
    "openvr_api.dll", "x3daudio1_7.dll",
    "bink2w64.dll", "binkw32.dll", "fmod.dll", "fmodstudio.dll",
    "fmodex64.dll", "physx3_x64.dll", "physx3common_x64.dll",
    # anti-cheat
    "easyanticheat.dll", "easyanticheat_x64.dll", "beclient_x64.dll",
})

_GAME_MARKER_SUFFIX = ("-win64-shipping.exe", "-shipping.exe")

# "engine" alone is too common (Windhawk has one), so Unreal is detected by the
# Engine/Binaries pair instead — see _dir_is_marker.
_GAME_MARKER_DIRS = frozenset({"easyanticheat", "battleye", "_commonredist"})


def _dir_is_marker(dirpath, name, filenames):
    lo = name.lower()
    if lo in _GAME_MARKER_DIRS:
        return True
    # Unity ships "Game.exe" next to "Game_Data". Requiring the matching .exe
    # keeps folders like Bitdefender's "apps_data" from counting.
    if lo.endswith("_data"):
        stem = name[:-5].lower()
        return any(f.lower() == stem + ".exe" for f in filenames)
    # Unreal: Engine/Binaries, not just any folder called Engine.
    if lo == "engine":
        return os.path.isdir(os.path.join(dirpath, name, "Binaries"))
    return False


def looks_like_game(root, max_depth=3, max_entries=6000, require_exe=False):
    """True if `root` carries the fingerprint of a game install.

    Walks a bounded slice of the tree looking for engine / storefront /
    graphics-middleware files. Bounded so a huge folder can't stall a scan.

    require_exe additionally demands at least one .exe anywhere in the tree,
    which distinguishes a real install from the shader/config residue Steam
    leaves behind after an uninstall.
    """
    seen = 0
    marker = False
    has_exe = not require_exe
    base_depth = root.rstrip("\\/").count(os.sep)
    for dp, dn, fn in os.walk(root, topdown=True, onerror=lambda e: None):
        if dp.count(os.sep) - base_depth >= max_depth:
            dn[:] = []
        if not marker:
            for d in dn:
                if _dir_is_marker(dp, d, fn):
                    marker = True
                    break
        for f in fn:
            lo = f.lower()
            if not marker and (lo in _GAME_MARKER_FILES
                               or lo.endswith(_GAME_MARKER_SUFFIX)):
                marker = True
            if not has_exe and lo.endswith(".exe"):
                has_exe = True
        if marker and has_exe:
            return True
        seen += len(fn) + len(dn)
        if seen > max_entries:
            return False
    return marker and has_exe


def detect_uninstall_registry():
    """Broad sweep of Add/Remove Programs. Noisier than launcher manifests, so
    heavily filtered — this exists to catch DRM-free / standalone installs."""
    games = []
    targets = [(winreg.HKEY_LOCAL_MACHINE, 64), (winreg.HKEY_LOCAL_MACHINE, 32),
               (winreg.HKEY_CURRENT_USER, None)]
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, wow in targets:
        k = _reg_open(hive, base, wow)
        if not k:
            continue
        with k:
            subs = _reg_subkeys(k)
        for sub in subs:
            sk = _reg_open(hive, rf"{base}\{sub}", wow)
            if not sk:
                continue
            with sk:
                name = _reg_val(sk, "DisplayName")
                loc = _reg_val(sk, "InstallLocation")
                pub = _reg_val(sk, "Publisher") or ""
                sysc = _reg_val(sk, "SystemComponent")
                icon = _reg_val(sk, "DisplayIcon")
            if not name or not loc or sysc:
                continue
            loc = os.path.normpath(loc.strip().strip('"'))
            if not os.path.isdir(loc) or len(loc) < 6:
                continue
            if _PUB_SKIP.search(pub) or _NAME_SKIP.search(name):
                continue
            if _LOC_SKIP.search(loc + "\\") or _LAUNCHER_APPS.match(name):
                continue
            if not looks_like_game(loc):
                continue
            exe = None
            if icon:
                cand = icon.split(",")[0].strip().strip('"')
                if cand.lower().endswith(".exe") and os.path.isfile(cand):
                    exe = cand
            games.append(Game(name.strip(), loc, "Installed", None, exe))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  LIBRARY FOLDER SWEEP  (orphans + manual installs)
# ═════════════════════════════════════════════════════════════════════════════
def library_roots():
    """Directories that hold one game per subfolder."""
    roots = []
    sr = _steam_root()
    if sr:
        for lib in _steam_libraries(sr):
            p = os.path.join(lib, "steamapps", "common")
            if os.path.isdir(p):
                roots.append(p)
    for pf in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
               os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")):
        for sub in ("Epic Games", os.path.join("GOG Galaxy", "Games"),
                    "EA Games", "Origin Games"):
            p = os.path.join(pf, sub)
            if os.path.isdir(p):
                roots.append(p)
    for d in _all_drives():
        for sub in ("Games", "XboxGames", os.path.join("Epic Games"),
                    os.path.join("GOG Games")):
            p = os.path.join(d, sub)
            if os.path.isdir(p):
                roots.append(p)
    seen, out = set(), []
    for p in roots:
        n = os.path.normcase(p)
        if n not in seen:
            seen.add(n)
            out.append(p)
    return out


def detect_library_folders():
    """Game folders sitting in a library root that no launcher claimed.

    Steam deletes the .acf manifest on uninstall but often leaves the files, and
    plenty of people drop a repacked game straight into a Games folder. Those
    still contain an Agility SDK, so they matter to this tool.
    """
    games = []
    roots = library_roots()
    # A generic root like G:\Games can be the parent of another root
    # (G:\Games\steamapps\common); never offer that parent's subfolder as a game.
    root_set = {os.path.normcase(r) for r in roots}
    for root in roots:
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        for d in entries:
            full = os.path.join(root, d)
            if not os.path.isdir(full):
                continue
            if d.lower() in ("steamapps", "steamworks shared", "gamesave",
                             "temp", "downloading", "workshop"):
                continue
            nc = os.path.normcase(full)
            if any(r == nc or r.startswith(nc + os.sep) for r in root_set):
                continue
            if looks_like_game(full, require_exe=True):
                games.append(Game(d, full, "Folder"))
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  AGGREGATION
# ═════════════════════════════════════════════════════════════════════════════
def _all_drives():
    if not IS_WINDOWS:
        return ["/"]
    out = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if mask & (1 << i):
            d = f"{chr(65 + i)}:\\"
            # 2 == DRIVE_REMOVABLE, 4 == DRIVE_REMOTE, 5 == DRIVE_CDROM
            if ctypes.windll.kernel32.GetDriveTypeW(d) in (2, 3, 6):
                out.append(d)
    return out


# Launcher manifests are authoritative; the registry sweep is the fallback.
_SOURCE_RANK = {"Steam": 0, "Epic": 1, "GOG": 2, "Ubisoft": 3, "EA": 4,
                "Battle.net": 5, "Riot": 6, "Xbox": 7,
                "Installed": 90, "Folder": 95}

_DETECTORS = (
    ("Steam", detect_steam),
    ("Epic", detect_epic),
    ("GOG", detect_gog),
    ("Ubisoft", detect_ubisoft),
    ("EA", detect_ea),
    ("Battle.net", detect_battlenet),
    ("Riot", detect_riot),
    ("Xbox", detect_xbox),
    ("Installed", detect_uninstall_registry),
    ("Folder", detect_library_folders),
)


def find_games(on_progress=None):
    """Run every detector and merge. Returns a list sorted by name.

    on_progress(launcher_name, count_so_far) is called after each detector so a
    UI can show live progress; it must be safe to call from a worker thread.
    """
    if not IS_WINDOWS:
        return []
    found = {}
    for label, fn in _DETECTORS:
        try:
            batch = fn()
        except Exception:
            batch = []
        for g in batch:
            k = g.key
            prev = found.get(k)
            if prev is None:
                found[k] = g
            elif _SOURCE_RANK.get(g.launcher, 50) < _SOURCE_RANK.get(prev.launcher, 50):
                # Prefer the launcher's own name over an Add/Remove Programs entry.
                g.exe = g.exe or prev.exe
                found[k] = g
        if on_progress:
            try:
                on_progress(label, len(found))
            except Exception:
                pass

    games = list(found.values())
    # Drop entries that are a subdirectory of another detected game
    # (e.g. an installer's own uninstall folder inside a Steam game).
    keys = sorted(found.keys(), key=len)
    nested = set()
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if b.startswith(a + os.sep):
                nested.add(b)
    games = [g for g in games if g.key not in nested or g.launcher != "Installed"]
    games.sort(key=lambda g: g.name.lower())
    return games


# ═════════════════════════════════════════════════════════════════════════════
#  LAUNCH-EXE HEURISTIC
# ═════════════════════════════════════════════════════════════════════════════
_EXE_PENALTY = re.compile(
    r"unins|setup|install|crashn?(report|handler)|crashpad|redist|vcredist|"
    r"directx|dxsetup|dotnet|oalinst|touchup|helper|service|updater|patch|"
    r"anticheat|easyanticheat|battleye|be_?service|\beos\b|epicwebhelper|"
    r"ubisoftconnect|overlay|diag|report|console|dedicated|"
    r"config|editor|activation|cleanup|createdump|"
    r"\btest\b|-test|_test|probe|prereq|vulkan|ffmpeg|python|node", re.I)

# Shipping binaries are the surest signal a file is the game itself.
_EXE_STRONG = re.compile(r"(-win64-shipping|-shipping)\.exe$", re.I)

_EXE_BONUS_DIRS = ("binaries\\win64", "bin\\x64", "bin\\64bit", "bin64",
                   "win64", "x64", "bin")


def _norm_words(s):
    # Split at letter/digit boundaries so "obs64" matches "OBS", and "Civ7"
    # matches "Civilization VII" style names.
    return set(re.findall(r"[a-z]+|[0-9]+", s.lower()))


_EXE_SKIP_DIRS = frozenset({"engine", "_commonredist", "redist", "directx",
                            "dotnet", "vcredist", "installers", "support",
                            "tools"})


def _score_exe(install_dir, name_words, path):
    """Higher = more likely to be the game's main executable."""
    dp, f = os.path.split(path)
    rel = dp[len(install_dir):].lower()
    depth = rel.count(os.sep)
    stem = f[:-4]
    score = 0.0
    if _EXE_PENALTY.search(stem):
        score -= 500
    if _EXE_STRONG.search(f):
        score += 400
    overlap = len(name_words & _norm_words(stem))
    score += overlap * 220
    if overlap and len(_norm_words(stem)) <= len(name_words) + 1:
        score += 120
    # A stem that is mostly the game's name beats a same-prefix helper.
    extra = len(_norm_words(stem) - name_words)
    score -= extra * 45
    score -= depth * 60                       # prefer shallow
    if any(b in rel for b in _EXE_BONUS_DIRS):
        score += 90
    try:
        score += min(os.path.getsize(path) / 1e6, 120)
    except OSError:
        pass
    return score


def pick_from_candidates(install_dir, game_name, exe_paths, max_depth=3):
    """Choose the main executable from an already-collected list of .exe paths.

    The compatibility analysis walks each install once and hands its exe list
    here, so picking an icon source costs no extra directory walk.
    """
    best, best_score = None, -1e18
    name_words = _norm_words(game_name)
    root = install_dir.rstrip("\\/")
    for path in exe_paths:
        rel_dir = os.path.dirname(path)[len(root):].lower()
        if rel_dir.count(os.sep) > max_depth:
            continue
        if any(part in _EXE_SKIP_DIRS for part in rel_dir.split(os.sep) if part):
            continue
        score = _score_exe(root, name_words, path)
        if score > best_score:
            best, best_score = path, score
    return best


def pick_launch_exe(install_dir, game_name, max_depth=3):
    """Best guess at the game's main executable, used purely for its icon."""
    exes = []
    base_depth = install_dir.rstrip("\\/").count(os.sep)
    for dp, dn, fn in os.walk(install_dir, topdown=True, onerror=lambda e: None):
        depth = dp.count(os.sep) - base_depth
        if depth >= max_depth:
            dn[:] = []
        dn[:] = [d for d in dn if d.lower() not in _EXE_SKIP_DIRS]
        exes.extend(os.path.join(dp, f) for f in fn if f.lower().endswith(".exe"))
    return pick_from_candidates(install_dir, game_name, exes, max_depth)


# ═════════════════════════════════════════════════════════════════════════════
#  APP ROOT FROM A FILE PATH  (deep-scan grouping)
# ═════════════════════════════════════════════════════════════════════════════
# marker folder -> how many path components below it the game folder sits
_LIBRARY_MARKERS = {
    "epic games": 1, "gog galaxy": 2, "gog games": 1, "ubisoft": 2,
    "ea games": 1, "origin games": 1, "riot games": 1, "battlenet": 1,
    "battle.net": 1, "xboxgames": 1,
}


def app_root_for(filepath):
    """Which install folder does a file found by a raw drive walk belong to?"""
    parts = os.path.normpath(filepath).split(os.sep)
    for i, part in enumerate(parts):
        lo = part.lower()
        # steamapps/common/<Game> — the "common" check matters, otherwise
        # steamapps/downloading/... resolves to a bogus root.
        if (lo == "steamapps" and i + 2 < len(parts)
                and parts[i + 1].lower() == "common"):
            return os.sep.join(parts[:i + 3])
        if lo in _LIBRARY_MARKERS:
            ri = i + _LIBRARY_MARKERS[lo] + 1
            if ri < len(parts):
                return os.sep.join(parts[:ri])
        if lo in ("program files", "program files (x86)") and i + 1 < len(parts) - 1:
            return os.sep.join(parts[:i + 2])
    if len(parts) >= 4:
        return os.sep.join(parts[:3])
    return os.path.dirname(filepath)


# ═════════════════════════════════════════════════════════════════════════════
#  SDK FILE LOOKUP  (scoped to one game — far cheaper than a full drive walk)
# ═════════════════════════════════════════════════════════════════════════════
_SDK_SKIP_DIRS = frozenset({"_commonredist", "redist", "directx", "dotnet",
                            "vcredist", "installers", "__pycache__"})


def find_sdk_files(root, names_lower, limit=400):
    """Every file under `root` whose name is in `names_lower`.

    Returns [(dirpath, filename)]. Bounded by `limit` so a pathological folder
    can't stall the scan.
    """
    hits = []
    for dp, dn, fn in os.walk(root, topdown=True, onerror=lambda e: None):
        dn[:] = [d for d in dn if d.lower() not in _SDK_SKIP_DIRS]
        for f in fn:
            if f.lower() in names_lower:
                hits.append((dp, f))
                if len(hits) >= limit:
                    return hits
    return hits


def find_backup_files(root, backup_ext, limit=400):
    hits = []
    for dp, dn, fn in os.walk(root, topdown=True, onerror=lambda e: None):
        dn[:] = [d for d in dn if d.lower() not in _SDK_SKIP_DIRS]
        for f in fn:
            if f.endswith(backup_ext):
                hits.append((dp, f))
                if len(hits) >= limit:
                    return hits
    return hits


# ═════════════════════════════════════════════════════════════════════════════
#  PE ARCHITECTURE
# ═════════════════════════════════════════════════════════════════════════════
MACHINE_NAMES = {0x8664: "x64", 0xAA64: "ARM64", 0x14C: "x86", 0x1C4: "ARM"}


def file_version(path):
    """Win32 file version as a dotted string, or None.

    Used to show a game's current Agility SDK version next to the one we are
    about to install.
    """
    if not IS_WINDOWS:
        return None
    try:
        ver = ctypes.windll.version
        ver.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wt.DWORD
        ver.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD,
                                            ctypes.c_void_p]
        ver.GetFileVersionInfoW.restype = wt.BOOL
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wt.UINT)]
        ver.VerQueryValueW.restype = wt.BOOL

        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        block = ctypes.c_void_p()
        length = wt.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(block),
                                  ctypes.byref(length)):
            return None
        # VS_FIXEDFILEINFO: dwSignature, dwStrucVersion, then the two
        # 32-bit halves of the file version (high, low).
        data = ctypes.string_at(block, length.value)
        if len(data) < 16 or struct.unpack_from("<I", data, 0)[0] != 0xFEEF04BD:
            return None
        ms, ls = struct.unpack_from("<II", data, 8)
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return None


def pe_machine(path):
    """Read the PE COFF machine field. Returns an int, or None if unreadable.

    Used to make sure an x64 D3D12Core.dll never lands on top of the ARM64 copy
    some games ship alongside it.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(0x40)
            if len(head) < 0x40 or head[:2] != b"MZ":
                return None
            off = struct.unpack_from("<I", head, 0x3C)[0]
            f.seek(off)
            sig = f.read(6)
            if len(sig) < 6 or sig[:4] != b"PE\0\0":
                return None
            return struct.unpack_from("<H", sig, 4)[0]
    except OSError:
        return None


# ═════════════════════════════════════════════════════════════════════════════
#  ICON EXTRACTION  →  base64 PNG for tkinter
# ═════════════════════════════════════════════════════════════════════════════
if IS_WINDOWS:
    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _shell32 = ctypes.windll.shell32

    class _ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wt.BOOL), ("xHotspot", wt.DWORD),
                    ("yHotspot", wt.DWORD), ("hbmMask", wt.HBITMAP),
                    ("hbmColor", wt.HBITMAP)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [("bmType", wt.LONG), ("bmWidth", wt.LONG),
                    ("bmHeight", wt.LONG), ("bmWidthBytes", wt.LONG),
                    ("bmPlanes", wt.WORD), ("bmBitsPixel", wt.WORD),
                    ("bmBits", ctypes.c_void_p)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG),
                    ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    class _SHFILEINFOW(ctypes.Structure):
        _fields_ = [("hIcon", wt.HICON), ("iIcon", ctypes.c_int),
                    ("dwAttributes", wt.DWORD), ("szDisplayName", wt.WCHAR * 260),
                    ("szTypeName", wt.WCHAR * 80)]

    # Explicit signatures — without these, 64-bit HANDLEs get truncated to int.
    _user32.PrivateExtractIconsW.argtypes = [
        wt.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(wt.HICON), ctypes.POINTER(wt.UINT), wt.UINT, wt.UINT]
    _user32.PrivateExtractIconsW.restype = wt.UINT
    _user32.GetIconInfo.argtypes = [wt.HICON, ctypes.POINTER(_ICONINFO)]
    _user32.GetIconInfo.restype = wt.BOOL
    _user32.DestroyIcon.argtypes = [wt.HICON]
    _user32.DestroyIcon.restype = wt.BOOL
    _gdi32.GetObjectW.argtypes = [wt.HGDIOBJ, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetObjectW.restype = ctypes.c_int
    _gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    _gdi32.DeleteObject.restype = wt.BOOL
    _gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    _gdi32.CreateCompatibleDC.restype = wt.HDC
    _gdi32.DeleteDC.argtypes = [wt.HDC]
    _gdi32.DeleteDC.restype = wt.BOOL
    _gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT,
                                 ctypes.c_void_p, ctypes.POINTER(_BITMAPINFO),
                                 wt.UINT]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _shell32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD,
                                        ctypes.POINTER(_SHFILEINFOW),
                                        wt.UINT, wt.UINT]
    _shell32.SHGetFileInfoW.restype = ctypes.c_void_p


def _png_rgba(width, height, rows_with_filter_bytes):
    """Minimal RGBA PNG encoder. Tk 8.6 reads PNG from a base64 -data string."""
    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows_with_filter_bytes, 6))
            + chunk(b"IEND", b""))


def _dib_bytes(hbm, width, height):
    """Read a GDI bitmap as top-down 32bpp BGRA."""
    hdc = _gdi32.CreateCompatibleDC(None)
    if not hdc:
        return None
    try:
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height         # negative == top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0          # BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        ok = _gdi32.GetDIBits(hdc, hbm, 0, height, buf, ctypes.byref(bmi), 0)
        return buf.raw if ok else None
    finally:
        _gdi32.DeleteDC(hdc)


class IconExtractor:
    """Extracts .exe icons as base64 PNG, memoised by (path, size).

    Safe to call from a worker thread: it touches only Win32, never Tk.
    """

    def __init__(self, max_entries=600):
        self._cache = {}
        self._max = max_entries

    def get(self, path, size=48):
        if not IS_WINDOWS or not path:
            return None
        key = (os.path.normcase(path), size)
        if key in self._cache:
            return self._cache[key]
        try:
            data = self._extract(path, size)
        except Exception:
            data = None
        if len(self._cache) < self._max:
            self._cache[key] = data
        return data

    @staticmethod
    def _extract(path, size):
        hicon = wt.HICON()
        iid = wt.UINT()
        n = _user32.PrivateExtractIconsW(path, 0, size, size,
                                         ctypes.byref(hicon), ctypes.byref(iid),
                                         1, 0)
        if n < 1 or not hicon:
            # Some executables carry no icon group; fall back to the shell icon.
            info = _SHFILEINFOW()
            if not _shell32.SHGetFileInfoW(path, 0, ctypes.byref(info),
                                           ctypes.sizeof(info), 0x100):
                return None
            hicon = wt.HICON(info.hIcon)
            if not hicon:
                return None
        try:
            ii = _ICONINFO()
            if not _user32.GetIconInfo(hicon, ctypes.byref(ii)):
                return None
            bm = _BITMAP()
            _gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(_BITMAP), ctypes.byref(bm))
            cw, ch = bm.bmWidth, bm.bmHeight
            color = _dib_bytes(ii.hbmColor, cw, ch) if cw and ch else None
            mask = _dib_bytes(ii.hbmMask, cw, ch) if cw and ch else None
            _gdi32.DeleteObject(ii.hbmColor)
            _gdi32.DeleteObject(ii.hbmMask)
            if not color:
                return None

            # Pre-XP icons have a zeroed alpha channel; derive it from the mask.
            has_alpha = any(color[i] for i in range(3, len(color), 4))
            stride = cw * 4
            rows = bytearray()
            for y in range(ch):
                rows.append(0)                       # filter type: None
                b0 = y * stride
                for i in range(b0, b0 + stride, 4):
                    b, g, r, a = color[i], color[i + 1], color[i + 2], color[i + 3]
                    if not has_alpha:
                        a = 0 if (mask and mask[i] > 127) else 255
                    rows += bytes((r, g, b, a))
            return base64.b64encode(_png_rgba(cw, ch, bytes(rows))).decode("ascii")
        finally:
            _user32.DestroyIcon(hicon)


# ═════════════════════════════════════════════════════════════════════════════
#  CLI SELF-TEST
# ═════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import time

    t0 = time.time()
    gs = find_games(lambda lbl, n: print(f"  {lbl:<12} -> {n} total"))
    print(f"\n{len(gs)} games in {time.time() - t0:.2f}s\n")
    ix = IconExtractor()
    for g in gs:
        exe = g.exe or pick_launch_exe(g.install_dir, g.name)
        ic = ix.get(exe, 48) if exe else None
        print(f"  [{g.launcher:<10}] {g.name[:38]:<38} "
              f"icon={'yes' if ic else 'NO ':<3} {os.path.basename(exe or '-')}")
