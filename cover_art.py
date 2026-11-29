"""
cover_art.py  —  high-res game cover art + game/software classification.

Pure standard library, same rule as the rest of the project. The one hard
problem that creates is JPEG: Steam covers are JPEGs and tkinter can only
decode GIF/PNG/PPM. Instead of bundling Pillow, we hand the decode to
Windows' own GDI+ (gdiplus.dll, flat C API, present since XP) via ctypes,
then re-encode to PNG with zlib — the same trick game_library.py uses for
icons, one level up.

Cover resolution order for a Steam appid:
  1. Steam's own local cache   <steam>/appcache/librarycache/<appid>/library_600x900.jpg
  2. our disk cache            %LOCALAPPDATA%/VersaceWaterfall/covers/s<appid>.jpg
  3. classic CDN               cdn.cloudflare.steamstatic.com/steam/apps/<id>/library_600x900.jpg
  4. hashed store assets       IStoreBrowseService/GetItems -> shared.cloudflare.steamstatic.com
     (newer titles only exist here; GetItems is batched — one call for all)

Non-Steam games are matched to an appid by name through the storesearch API,
then follow the same chain from step 2.

Classification: Steam's `type` field says "game" even for OBS Studio, so it is
useless for filtering. Genres are the real signal — software carries
"Utilities", "Video Production", "Animation & Modeling", etc. Verified against
this machine: OBS / Wallpaper Engine / Lossless Scaling / 3DMark all classify
as software by genre while every actual game classifies as game.

Every network result is cached on disk so runs after the first are offline-
capable and instant.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import math
import os
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

IS_WINDOWS = sys.platform == "win32"

UA = "DX12UpgradeTool/3.0"

CACHE_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                         "VersaceWaterfall")
COVER_DIR = os.path.join(CACHE_DIR, "covers")
META_PATH = os.path.join(CACHE_DIR, "steam_meta.json")

# Genres that mark a Steam "game" as actually being software. `type` cannot be
# used for this — Steam reports type="game" for OBS Studio.
SOFTWARE_GENRES = frozenset({
    "utilities", "video production", "audio production",
    "design & illustration", "animation & modeling", "photo editing",
    "software training", "web publishing", "accounting", "game development",
})

CDN_COVER = "https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/library_600x900.jpg"
STORE_ASSETS = "https://shared.cloudflare.steamstatic.com/store_item_assets/"
APPDETAILS = ("https://store.steampowered.com/api/appdetails"
              "?appids={aid}&filters=basic,genres&cc=us&l=english")
STORESEARCH = ("https://store.steampowered.com/api/storesearch/"
               "?term={term}&l=english&cc=US")
GETITEMS = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json={q}"


def _http_get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ═════════════════════════════════════════════════════════════════════════════
#  GDI+  (JPEG/PNG decode + high-quality resize, stdlib-only)
# ═════════════════════════════════════════════════════════════════════════════
_PIXFMT_32ARGB = 0x0026200A          # BGRA in memory (little-endian ARGB)
_UNIT_PIXEL = 2
_INTERP_HQ_BICUBIC = 7
_PIXOFF_HQ = 2

_gdip = None
_gdip_token = ctypes.c_size_t()
_gdip_lock = threading.Lock()


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wt.BOOL),
                ("SuppressExternalCodecs", wt.BOOL)]


class _GpRect(ctypes.Structure):
    _fields_ = [("X", ctypes.c_int), ("Y", ctypes.c_int),
                ("Width", ctypes.c_int), ("Height", ctypes.c_int)]


class _BitmapData(ctypes.Structure):
    _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint),
                ("Stride", ctypes.c_int), ("PixelFormat", ctypes.c_int),
                ("Scan0", ctypes.c_void_p), ("Reserved", ctypes.c_size_t)]


def _ensure_gdiplus():
    """Start GDI+ once, lazily. Safe to call from worker threads."""
    global _gdip
    with _gdip_lock:
        if _gdip is not None:
            return _gdip
        g = ctypes.WinDLL("gdiplus")
        P, I = ctypes.c_void_p, ctypes.c_int
        g.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t),
                                     ctypes.POINTER(_GdiplusStartupInput), P]
        g.GdiplusStartup.restype = I
        g.GdipCreateBitmapFromFile.argtypes = [wt.LPCWSTR, ctypes.POINTER(P)]
        g.GdipCreateBitmapFromFile.restype = I
        g.GdipGetImageWidth.argtypes = [P, ctypes.POINTER(ctypes.c_uint)]
        g.GdipGetImageWidth.restype = I
        g.GdipGetImageHeight.argtypes = [P, ctypes.POINTER(ctypes.c_uint)]
        g.GdipGetImageHeight.restype = I
        g.GdipCreateBitmapFromScan0.argtypes = [I, I, I, I, P, ctypes.POINTER(P)]
        g.GdipCreateBitmapFromScan0.restype = I
        g.GdipGetImageGraphicsContext.argtypes = [P, ctypes.POINTER(P)]
        g.GdipGetImageGraphicsContext.restype = I
        g.GdipSetInterpolationMode.argtypes = [P, I]
        g.GdipSetInterpolationMode.restype = I
        g.GdipSetPixelOffsetMode.argtypes = [P, I]
        g.GdipSetPixelOffsetMode.restype = I
        g.GdipDrawImageRectRectI.argtypes = [P, P, I, I, I, I, I, I, I, I, I,
                                             P, P, P]
        g.GdipDrawImageRectRectI.restype = I
        g.GdipBitmapLockBits.argtypes = [P, ctypes.POINTER(_GpRect), ctypes.c_uint,
                                         I, ctypes.POINTER(_BitmapData)]
        g.GdipBitmapLockBits.restype = I
        g.GdipBitmapUnlockBits.argtypes = [P, ctypes.POINTER(_BitmapData)]
        g.GdipBitmapUnlockBits.restype = I
        g.GdipDisposeImage.argtypes = [P]
        g.GdipDisposeImage.restype = I
        g.GdipDeleteGraphics.argtypes = [P]
        g.GdipDeleteGraphics.restype = I

        inp = _GdiplusStartupInput(1, None, False, False)
        if g.GdiplusStartup(ctypes.byref(_gdip_token), ctypes.byref(inp), None):
            raise OSError("GdiplusStartup failed")
        _gdip = g
        return g


def decode_and_resize(path, tw, th):
    """Decode any GDI+-supported image and cover-fit it to tw x th.

    Returns top-down BGRA bytes (tw*th*4), or None. Cover-fit = scale to fill,
    center-crop the overflow, so any aspect ratio yields a full 2:3 card.
    """
    if not IS_WINDOWS:
        return None
    g = _ensure_gdiplus()
    src = ctypes.c_void_p()
    if g.GdipCreateBitmapFromFile(path, ctypes.byref(src)) or not src:
        return None
    dst = gfx = None
    try:
        sw, sh = ctypes.c_uint(), ctypes.c_uint()
        g.GdipGetImageWidth(src, ctypes.byref(sw))
        g.GdipGetImageHeight(src, ctypes.byref(sh))
        sw, sh = sw.value, sh.value
        if not sw or not sh:
            return None

        # center-crop source to the target aspect ratio
        want = tw / th
        if sw / sh > want:
            ch = sh
            cw = max(1, int(round(sh * want)))
            cx, cy = (sw - cw) // 2, 0
        else:
            cw = sw
            ch = max(1, int(round(sw / want)))
            cx, cy = 0, (sh - ch) // 2

        dst = ctypes.c_void_p()
        if g.GdipCreateBitmapFromScan0(tw, th, 0, _PIXFMT_32ARGB, None,
                                       ctypes.byref(dst)) or not dst:
            return None
        gfx = ctypes.c_void_p()
        if g.GdipGetImageGraphicsContext(dst, ctypes.byref(gfx)) or not gfx:
            return None
        g.GdipSetInterpolationMode(gfx, _INTERP_HQ_BICUBIC)
        g.GdipSetPixelOffsetMode(gfx, _PIXOFF_HQ)
        if g.GdipDrawImageRectRectI(gfx, src, 0, 0, tw, th,
                                    cx, cy, cw, ch, _UNIT_PIXEL,
                                    None, None, None):
            return None

        rect = _GpRect(0, 0, tw, th)
        bd = _BitmapData()
        if g.GdipBitmapLockBits(dst, ctypes.byref(rect), 1, _PIXFMT_32ARGB,
                                ctypes.byref(bd)):
            return None
        try:
            stride = bd.Stride
            out = bytearray(tw * th * 4)
            row_len = tw * 4
            for y in range(th):
                ctypes.memmove((ctypes.c_char * row_len).from_buffer(out, y * row_len),
                               bd.Scan0 + y * stride, row_len)
            return bytes(out)
        finally:
            g.GdipBitmapUnlockBits(dst, ctypes.byref(bd))
    finally:
        if gfx: g.GdipDeleteGraphics(gfx)
        if dst: g.GdipDisposeImage(dst)
        g.GdipDisposeImage(src)


# ═════════════════════════════════════════════════════════════════════════════
#  CARD TREATMENT  (the VERSACE WATERFALL look, baked into the pixels)
# ═════════════════════════════════════════════════════════════════════════════
def _png(width, height, rows_with_filter_bytes):
    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows_with_filter_bytes, 6))
            + chunk(b"IEND", b""))


def _corner_alpha(w, h, radius):
    """Alpha map for rounded corners: dict (x, y) -> 0..255 near the corners."""
    out = {}
    r = radius
    for cy, cx, sy, sx in ((r - 1, r - 1, -1, -1),
                           (r - 1, w - r, -1, 1),
                           (h - r, r - 1, 1, -1),
                           (h - r, w - r, 1, 1)):
        for dy in range(r):
            for dx in range(r):
                x = cx + sx * dx
                y = cy + sy * dy
                d = math.hypot(dx, dy)
                if d > r:
                    out[(x, y)] = 0
                elif d > r - 1.5:
                    out[(x, y)] = max(0, min(255, int((r - d) / 1.5 * 255)))
    return out


def bgra_to_card_png(bgra, w, h, dim=False, radius=None):
    """BGRA pixels -> base64 PNG with the house treatment baked in:

      - CRT scanlines (every 3rd row slightly darkened)
      - corner vignette
      - a black scrim ramping up the bottom third, so canvas text sits on it
      - rounded corners via the alpha channel (something Tk can't do itself)
      - `dim=True` drains the art to a dark blood-red monochrome — used for
        games with no Agility SDK, visually "dormant"
    """
    if radius is None:
        radius = max(4, w // 18)
    corners = _corner_alpha(w, h, radius)

    # vignette lookup tables — cheap multiplicative edge falloff
    edge = max(6, w // 9)
    fx = [1.0] * w
    for i in range(edge):
        f = 0.80 + 0.20 * (i / edge)
        fx[i] = min(fx[i], f)
        fx[w - 1 - i] = min(fx[w - 1 - i], f)
    fy = [1.0] * h
    for i in range(edge):
        f = 0.80 + 0.20 * (i / edge)
        fy[i] = min(fy[i], f)
        fy[h - 1 - i] = min(fy[h - 1 - i], f)

    scrim_top = int(h * 0.60)
    rows = bytearray()
    for y in range(h):
        rows.append(0)                                   # PNG filter: None
        vy = fy[y]
        scan = 0.93 if (y % 3 == 0) else 1.0
        if y >= scrim_top:
            t = (y - scrim_top) / max(1, h - scrim_top)
            scrim = 1.0 - (t * t) * 0.82                 # ease-in to 18% at bottom
        else:
            scrim = 1.0
        base = y * w * 4
        for x in range(w):
            i = base + x * 4
            b, g_, r = bgra[i], bgra[i + 1], bgra[i + 2]
            if dim:
                luma = (r * 299 + g_ * 587 + b * 114) // 1000
                r = int(luma * 0.52) + 14
                g_ = int(luma * 0.10)
                b = int(luma * 0.12)
            f = vy * fx[x] * scan * scrim
            if f < 1.0:
                r = int(r * f); g_ = int(g_ * f); b = int(b * f)
            a = corners.get((x, y), 255)
            rows += bytes((r if r < 255 else 255,
                           g_ if g_ < 255 else 255,
                           b if b < 255 else 255, a))
    return base64.b64encode(_png(w, h, bytes(rows))).decode("ascii")


def card_from_file(path, w, h, dim=False):
    bgra = decode_and_resize(path, w, h)
    if not bgra:
        return None
    return bgra_to_card_png(bgra, w, h, dim=dim)


# ═════════════════════════════════════════════════════════════════════════════
#  STEAM METADATA SERVICE  (covers + classification, disk-cached)
# ═════════════════════════════════════════════════════════════════════════════
def _norm_name(s):
    s = re.sub(r"[®™©]", "", s)
    return " ".join(re.findall(r"[a-z]+|[0-9]+", s.lower()))


class SteamMeta:
    """Covers and game/software classification with a persistent JSON cache.

    All methods are safe to call from a worker thread; nothing here touches Tk.
    Network failures degrade gracefully: classification returns None (callers
    should treat unknown as "game" — hiding a real game on a network hiccup is
    worse than showing OBS), covers fall back to icons.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._offline = False
        self._data = {"apps": {}, "names": {}}
        try:
            with open(META_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self._data["apps"] = d.get("apps", {}) or {}
                self._data["names"] = d.get("names", {}) or {}
        except (OSError, ValueError):
            pass

    def save(self):
        with self._lock:
            try:
                os.makedirs(CACHE_DIR, exist_ok=True)
                tmp = META_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._data, f, indent=1)
                os.replace(tmp, META_PATH)
            except OSError:
                pass

    # ── cache-only lookups (no network, cheap) ──────────────────────────────
    def known_cls(self, appid):
        e = self._data["apps"].get(str(appid))
        return e.get("cls") if e else None

    def cover_cached(self, appid, steam_root=None):
        appid = str(appid)
        if self._local_steam_cover(steam_root, appid):
            return True
        p = os.path.join(COVER_DIR, f"s{appid}.jpg")
        return os.path.isfile(p) and os.path.getsize(p) > 0

    def prefetch_assets(self, appids):
        return self._asset_paths_batch(list(appids))

    # ── classification ─────────────────────────────────────────────────────
    def classify(self, appid):
        """'game' | 'software' | None (unknown). Cached forever once known."""
        appid = str(appid)
        e = self._data["apps"].get(appid)
        if e and e.get("cls"):
            return e["cls"]
        if self._offline:
            return None
        try:
            raw = json.loads(_http_get(APPDETAILS.format(aid=appid)))
            node = raw.get(appid, {})
            if not node.get("success"):
                # delisted / region-locked: remember the miss so we don't retry
                # every launch, but leave it unclassified
                self._data["apps"][appid] = {"cls": None, "ts": int(time.time())}
                return None
            data = node.get("data", {})
            genres = [g.get("description", "") for g in data.get("genres", [])]
            typ = data.get("type", "")
            if typ in ("dlc", "music", "demo", "advertising"):
                cls = "software"
            elif any(g.lower() in SOFTWARE_GENRES for g in genres):
                cls = "software"
            else:
                cls = "game"
            self._data["apps"][appid] = {
                "cls": cls, "name": data.get("name", ""),
                "genres": genres, "ts": int(time.time()),
            }
            return cls
        except urllib.error.HTTPError as e:
            if e.code == 429:                 # rate-limited: stop for this run
                self._offline = True
            return None
        except Exception:
            self._offline = True
            return None

    # ── name -> appid (for Epic / Xbox / folder installs) ──────────────────
    def resolve_appid(self, name):
        key = _norm_name(name)
        if not key or len(key) < 3:
            return None
        e = self._data["names"].get(key)
        if e is not None:
            return e.get("appid")
        if self._offline:
            return None
        try:
            raw = json.loads(_http_get(
                STORESEARCH.format(term=urllib.parse.quote(name))))
            appid = None
            for item in raw.get("items", []):
                iname = _norm_name(item.get("name", ""))
                if iname == key:
                    appid = item.get("id")
                    break
                # accept "dune awakening" ⊂ "dune awakening deluxe" only when
                # the query is fully contained — conservative on purpose
                if appid is None and key and set(key.split()) <= set(iname.split()):
                    appid = item.get("id")
            self._data["names"][key] = {"appid": appid, "ts": int(time.time())}
            return appid
        except Exception:
            self._offline = True
            return None

    # ── covers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _local_steam_cover(steam_root, appid):
        if not steam_root:
            return None
        base = os.path.join(steam_root, "appcache", "librarycache")
        for cand in (os.path.join(base, str(appid), "library_600x900.jpg"),
                     os.path.join(base, f"{appid}_library_600x900.jpg")):
            if os.path.isfile(cand):
                return cand
        return None

    def _asset_paths_batch(self, appids):
        """IStoreBrowseService/GetItems for many appids at once. Returns
        {appid: full_cover_url}. This is where brand-new titles live — the
        classic CDN 404s for them because their assets use hashed paths."""
        if not appids or self._offline:
            return {}
        q = json.dumps({
            "ids": [{"appid": int(a)} for a in appids],
            "context": {"language": "english", "country_code": "US"},
            "data_request": {"include_assets": True},
        }, separators=(",", ":"))
        try:
            raw = json.loads(_http_get(GETITEMS.format(q=urllib.parse.quote(q))))
        except Exception:
            self._offline = True
            return {}
        out = {}
        for item in raw.get("response", {}).get("store_items", []):
            a = item.get("assets") or {}
            fmt = a.get("asset_url_format")
            fn = a.get("library_capsule_2x") or a.get("library_capsule")
            if fmt and fn:
                out[str(item.get("appid"))] = (
                    STORE_ASSETS + fmt.replace("${FILENAME}", fn))
        return out

    def cover_jpeg_path(self, appid, steam_root=None, asset_url=None):
        """Return a local path to the cover JPEG, downloading if needed.
        (path, source) where source in {steam-cache, disk, cdn, assets, none}."""
        appid = str(appid)
        p = self._local_steam_cover(steam_root, appid)
        if p:
            return p, "steam-cache"
        os.makedirs(COVER_DIR, exist_ok=True)
        cached = os.path.join(COVER_DIR, f"s{appid}.jpg")
        if os.path.isfile(cached) and os.path.getsize(cached) > 0:
            return cached, "disk"
        if self._offline:
            return None, "none"
        for url, src in ((CDN_COVER.format(aid=appid), "cdn"),
                         (asset_url, "assets")):
            if not url:
                continue
            try:
                data = _http_get(url, timeout=15)
                if data[:3] == b"\xFF\xD8\xFF" or data[:8] == b"\x89PNG\r\n\x1a\n":
                    with open(cached, "wb") as f:
                        f.write(data)
                    return cached, src
            except urllib.error.HTTPError:
                continue
            except Exception:
                self._offline = True
                return None, "none"
        # negative-cache the miss so we don't re-hit the CDN every launch
        try:
            with open(cached + ".miss", "w") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass
        return None, "none"

    def cover_known_missing(self, appid):
        miss = os.path.join(COVER_DIR, f"s{appid}.jpg.miss")
        try:
            # retry misses after a week — art gets added for new titles
            return (time.time() - os.path.getmtime(miss)) < 7 * 86400
        except OSError:
            return False


# ═════════════════════════════════════════════════════════════════════════════
#  CLI SELF-TEST
# ═════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import game_library as glib
    import tempfile

    outdir = os.path.join(tempfile.gettempdir(), "vw_covertest")
    os.makedirs(outdir, exist_ok=True)
    meta = SteamMeta()
    steam_root = glib._steam_root()

    games = glib.find_games()
    print(f"{len(games)} games; steam root = {steam_root}\n")

    aids = {}
    need_assets = []
    for g in games:
        aid = g.app_id if g.launcher == "Steam" else meta.resolve_appid(g.name)
        aids[g.key] = aid
        if aid and not meta._local_steam_cover(steam_root, aid) \
               and not os.path.isfile(os.path.join(COVER_DIR, f"s{aid}.jpg")):
            need_assets.append(aid)
    assets = meta._asset_paths_batch(need_assets)
    print(f"asset-path lookups needed: {len(need_assets)}, got {len(assets)}\n")

    t0 = time.time()
    for g in games:
        aid = aids[g.key]
        cls = meta.classify(aid) if aid else None
        path = src = None
        if aid:
            path, src = meta.cover_jpeg_path(aid, steam_root, assets.get(str(aid)))
        b64 = None
        ms = 0
        if path:
            t1 = time.time()
            b64 = card_from_file(path, 150, 225, dim=False)
            ms = int((time.time() - t1) * 1000)
            if b64:
                with open(os.path.join(outdir, f"{aid}.png"), "wb") as f:
                    f.write(base64.b64decode(b64))
        print(f"  {g.name[:34]:<34} aid={str(aid):<8} cls={str(cls):<9} "
              f"cover={src:<11} {'ok' if b64 else '--':<3} {ms:>4}ms")
    meta.save()
    print(f"\ntotal {time.time() - t0:.1f}s   cards written to {outdir}")
