"""
agility.py  —  what the Windows D3D12 loader will actually do with a game.

Pure standard library, no Tk. This module is the reason v3 exists.

THE RULE (Microsoft's D3D12 redistributable spec, and verified on a live
machine with ID3D12SDKConfiguration::SetSDKVersion — see CLAUDE.md):

    A game's .exe exports two symbols:
        D3D12SDKVersion   UINT   the SDK version it was built for   (e.g. 618)
        D3D12SDKPath      char*  where its bundled D3D12Core.dll is (e.g. ".\\D3D12\\")

    * requested <= Windows' built-in ("inbox") version
          -> Windows uses ITS OWN D3D12Core.dll. The bundled copy is never
             even opened. Replacing it changes nothing.
    * requested >  inbox
          -> the bundled D3D12Core.dll is loaded, and its own exported
             D3D12SDKVersion must equal the requested one EXACTLY.
             Any other DLL -> D3D12CreateDevice fails with 0x887E0003
             (D3D12_ERROR_INVALID_REDIST) and the game cannot start.

So "drop the newest D3D12Core.dll into every game" — what v1/v2 of this tool
did — is a no-op for old games and fatal for new ones. The only swap that the
loader accepts is a newer BUILD OF THE SAME SDK VERSION (1.618.1 -> 1.618.5:
both declare 618). Anything else needs the exe's declaration changed too.

Everything here is read-only analysis; engine.py does the writing.
"""

from __future__ import annotations

import json
import os
import struct
import sys

import game_library as glib

BACKUP_EXT = ".vw_backup"
PATCH_EXT = ".vw_patch"

# The redistributable runtime. Only these are ever touched — never d3dconfig,
# PDBs, or anything else that happens to share a folder.
RUNTIME_FILES = ("D3D12Core.dll", "d3d12SDKLayers.dll",
                 "D3D12StateObjectCompiler.dll")
RUNTIME_LOWER = frozenset(f.lower() for f in RUNTIME_FILES)
CORE = "d3d12core.dll"

MACHINE_ARCH = {0x8664: "x64", 0xAA64: "arm64", 0x14C: "win32"}
ARCH_LABEL = {0x8664: "x64", 0xAA64: "ARM64", 0x14C: "x86"}

# states, most urgent first
ST_BROKEN = "broken"      # loader will reject the bundled DLL: game can't start
ST_UPDATE = "update"      # a newer build of the SAME SDK version exists
ST_TIDY = "tidy"          # Windows serves the game; bundled copy isn't factory
ST_FORCED = "forced"      # exe re-declared by this tool (experimental)
ST_UNKNOWN = "unknown"    # can't tell what the game expects
ST_CURRENT = "current"    # bundled copy matches and is the newest build
ST_WINDOWS = "windows"    # Windows' built-in runtime serves this game
ST_NOSDK = "nosdk"        # no Agility SDK here at all

STATE_RANK = {ST_BROKEN: 0, ST_UPDATE: 1, ST_TIDY: 2, ST_FORCED: 3,
              ST_UNKNOWN: 4, ST_CURRENT: 5, ST_WINDOWS: 6, ST_NOSDK: 7}

PREVIEW_LINE_START = 700   # 7xx SDK versions are previews (need Developer Mode)


# ═════════════════════════════════════════════════════════════════════════════
#  VERSION STRINGS      "1.618.5"  /  "1.721.3-preview"
# ═════════════════════════════════════════════════════════════════════════════
def semver_key(v):
    """Sort key. A pre-release ranks below its own release (SemVer)."""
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


def line_of(version):
    """SDK version number a package declares: '1.618.5' -> 618."""
    try:
        return int(version.split("-")[0].split(".")[1])
    except (IndexError, ValueError, AttributeError):
        return None


def patch_of(version):
    try:
        return int(version.split("-")[0].split(".")[2])
    except (IndexError, ValueError, AttributeError):
        return None


def is_preview(version):
    if not version:
        return False
    if "preview" in version.lower():
        return True
    ln = line_of(version)
    return ln is not None and ln >= PREVIEW_LINE_START


def latest_in_line(versions, line):
    """Newest published build that declares SDK version `line`."""
    pool = [v for v in versions or () if line_of(v) == line]
    return max(pool, key=semver_key) if pool else None


def latest_of_channel(versions, channel):
    """Newest build on 'stable' or 'preview'."""
    want_preview = channel == "preview"
    pool = [v for v in versions or () if is_preview(v) == want_preview]
    return max(pool, key=semver_key) if pool else None


def match_published(versions, build):
    """Map a file's '1.721.3' to the published name '1.721.3-preview'."""
    if not build:
        return None
    for v in versions or ():
        if v.split("-")[0] == build:
            return v
    return build


# ═════════════════════════════════════════════════════════════════════════════
#  PE READER
# ═════════════════════════════════════════════════════════════════════════════
class PEFile:
    """Just enough PE parsing to read (and locate) exported data symbols.

    Never raises on malformed input — `ok` is False instead. Reads lazily, so
    a 600 MB Denuvo'd executable costs a few small seeks.
    """

    def __init__(self, path):
        self.path = path
        self.ok = False
        self.machine = 0
        self.pe64 = True
        self.image_base = 0
        self.export_rva = 0
        self.sections = []          # (name, va, vsize, rsize, rptr)
        self.f = None
        try:
            self.f = open(path, "rb")
            self._parse()
        except (OSError, struct.error, ValueError):
            self.ok = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        if self.f:
            try:
                self.f.close()
            except OSError:
                pass
            self.f = None

    def _parse(self):
        head = self.f.read(4096)
        if len(head) < 0x40 or head[:2] != b"MZ":
            return
        off = struct.unpack_from("<I", head, 0x3C)[0]
        if off <= 0 or off > 0x100000:
            return
        if off + 0x108 > len(head):
            self.f.seek(0)
            head = self.f.read(off + 4096)
        if head[off:off + 4] != b"PE\0\0":
            return
        self.machine, nsec = struct.unpack_from("<HH", head, off + 4)
        opt_size = struct.unpack_from("<H", head, off + 20)[0]
        opt = off + 24
        magic = struct.unpack_from("<H", head, opt)[0]
        if magic == 0x20B:
            self.pe64 = True
            self.image_base = struct.unpack_from("<Q", head, opt + 24)[0]
            ndirs = struct.unpack_from("<I", head, opt + 108)[0]
            dd = opt + 112
        elif magic == 0x10B:
            self.pe64 = False
            self.image_base = struct.unpack_from("<I", head, opt + 28)[0]
            ndirs = struct.unpack_from("<I", head, opt + 92)[0]
            dd = opt + 96
        else:
            return
        if ndirs >= 1:
            self.export_rva = struct.unpack_from("<I", head, dd)[0]
        if nsec > 96:
            return
        sec = opt + opt_size
        need = sec + nsec * 40
        if need > len(head):
            self.f.seek(0)
            head = self.f.read(need)
            if len(head) < need:
                return
        for i in range(nsec):
            s = sec + i * 40
            name = head[s:s + 8].rstrip(b"\0").decode("latin1")
            vsize, va, rsize, rptr = struct.unpack_from("<IIII", head, s + 8)
            self.sections.append((name, va, vsize, rsize, rptr))
        self.ok = True

    def rva2off(self, rva):
        for _name, va, vsize, rsize, rptr in self.sections:
            if va <= rva < va + max(vsize, rsize):
                d = rva - va
                return rptr + d if d < rsize else None
        return None

    def read(self, rva, n):
        off = self.rva2off(rva)
        if off is None or n <= 0:
            return None
        self.f.seek(off)
        return self.f.read(n)

    def cstr(self, rva, limit=300):
        b = self.read(rva, limit)
        if not b:
            return None
        return b.split(b"\0", 1)[0]

    def find_exports(self, wanted):
        """{name: rva} for each wanted export that exists."""
        out = {}
        if not self.ok or not self.export_rva:
            return out
        d = self.read(self.export_rva, 40)
        if not d or len(d) < 40:
            return out
        nfunc, nnames, afunc, anames, aord = struct.unpack_from("<IIIII", d, 20)
        if not (0 < nnames <= 400_000) or nfunc > 2_000_000:
            return out
        names = self.read(anames, nnames * 4)
        ords = self.read(aord, nnames * 2)
        if (not names or len(names) < nnames * 4
                or not ords or len(ords) < nnames * 2):
            return out
        rvas = struct.unpack_from(f"<{nnames}I", names)
        want = {w.encode("ascii") for w in wanted}
        lo, hi = min(rvas), max(rvas)
        blob = None
        if hi - lo <= 16 * 1024 * 1024:
            blob = self.read(lo, hi - lo + 256)
        for i, r in enumerate(rvas):
            if blob is not None:
                s = blob[r - lo:r - lo + 48].split(b"\0", 1)[0]
            else:
                s = self.cstr(r, 48) or b""
            if s in want:
                o = struct.unpack_from("<H", ords, i * 2)[0]
                fr = self.read(afunc + o * 4, 4)
                if fr and len(fr) == 4:
                    out[s.decode("ascii")] = struct.unpack("<I", fr)[0]
                if len(out) == len(want):
                    break
        return out


# Section names that come from protectors, not compilers. Their presence means
# the executable verifies or rebuilds itself at start-up — patching it on disk
# is likely to make it refuse to run.
_PACKER_STRONG = frozenset({
    ".arch", ".xcode", ".ecode", ".xpdata", ".srdata", ".vmp0", ".vmp1",
    ".vmp2", ".themida", ".winlice", ".bind", ".enigma1", ".enigma2",
    ".denuvo", ".xtext", ".2k", ".svmp", ".mpress1", ".upx0", "upx0", "upx1",
})
_PACKER_WEAK = frozenset({
    ".impdata", ".udata", ".text1", ".data1", ".data2", ".sdata", ".sbss",
    ".xtls", ".didata", ".link", ".trace", ".code", ".sxdata", ".shared",
})


def is_packed(sections):
    names = {s.lower() for s in sections}
    if names & _PACKER_STRONG:
        return True
    return len(names & _PACKER_WEAK) >= 3


def _valid_rel_path(raw):
    """A real D3D12SDKPath is a short, printable, relative path. Protected
    executables keep the string encrypted on disk, which reads as noise."""
    if not raw or len(raw) > 200:
        return None
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        return None
    if ":" in s or s.startswith("\\\\") or s.startswith("//"):
        return None
    if not any(c.isalnum() or c == "." for c in s):
        return None
    return s


class ExeRequest:
    """What one executable asks the D3D12 loader for."""

    __slots__ = ("path", "machine", "declared", "version_offset", "sdk_path",
                 "packed", "sections", "forced_from", "stale_sidecar")

    def __init__(self, path, machine, declared, version_offset, sdk_path,
                 packed, sections):
        self.path = path
        self.machine = machine
        self.declared = declared              # what the file says right now
        self.version_offset = version_offset  # file offset of that UINT
        self.sdk_path = sdk_path              # validated relative path or None
        self.packed = packed
        self.sections = sections
        self.forced_from = None               # original value if we re-declared it
        self.stale_sidecar = False

    @property
    def original(self):
        return self.forced_from if self.forced_from is not None else self.declared

    def sdk_dir(self):
        if not self.sdk_path:
            return None
        rel = self.sdk_path.replace("/", "\\")
        return os.path.normpath(os.path.join(os.path.dirname(self.path), rel))


def read_exe_request(path):
    """Parse an .exe's Agility SDK declaration. None if it has none."""
    try:
        with PEFile(path) as pe:
            if not pe.ok:
                return None
            ex = pe.find_exports(("D3D12SDKVersion", "D3D12SDKPath"))
            rva = ex.get("D3D12SDKVersion")
            if rva is None:
                return None
            off = pe.rva2off(rva)
            raw = pe.read(rva, 4)
            if off is None or not raw or len(raw) < 4:
                return None
            declared = struct.unpack("<I", raw)[0]
            if not 1 <= declared <= 9999:
                return None          # encrypted on disk — not a readable value
            sdk_path = None
            prva = ex.get("D3D12SDKPath")
            if prva is not None:
                # documented form: `const char* D3D12SDKPath = ".\\D3D12\\"`
                psz = 8 if pe.pe64 else 4
                p = pe.read(prva, psz)
                if p and len(p) == psz:
                    va = struct.unpack("<Q" if pe.pe64 else "<I", p)[0]
                    if va > pe.image_base:
                        sdk_path = _valid_rel_path(pe.cstr(va - pe.image_base))
                if sdk_path is None:
                    # some engines export the characters directly
                    sdk_path = _valid_rel_path(pe.cstr(prva))
            sections = tuple(s[0] for s in pe.sections)
            return ExeRequest(path, pe.machine, declared, off, sdk_path,
                              is_packed(sections), sections)
    except (OSError, struct.error, ValueError):
        return None


def dll_export_line(path):
    """D3D12Core.dll exports its own D3D12SDKVersion — the number the loader
    compares against the game's request."""
    try:
        with PEFile(path) as pe:
            if not pe.ok:
                return None
            rva = pe.find_exports(("D3D12SDKVersion",)).get("D3D12SDKVersion")
            if rva is None:
                return None
            raw = pe.read(rva, 4)
            if not raw or len(raw) < 4:
                return None
            v = struct.unpack("<I", raw)[0]
            return v if 1 <= v <= 9999 else None
    except (OSError, struct.error, ValueError):
        return None


def build_of(path):
    """'1.618.5' from a redistributable's version resource, else None.
    (Windows' own copy reports 10.0.x and is deliberately not matched.)"""
    fv = glib.file_version(path)
    if not fv:
        return None
    parts = fv.split(".")
    if len(parts) < 3 or parts[0] != "1":
        return None
    try:
        return f"1.{int(parts[1])}.{int(parts[2])}"
    except ValueError:
        return None


_inbox_cache = {}


def inbox_sdk_version(refresh=False):
    """SDK version of the D3D12Core.dll that ships inside Windows."""
    if "v" in _inbox_cache and not refresh:
        return _inbox_cache["v"]
    root = os.environ.get("SystemRoot", r"C:\Windows")
    v = dll_export_line(os.path.join(root, "System32", "D3D12Core.dll"))
    _inbox_cache["v"] = v
    return v


# ═════════════════════════════════════════════════════════════════════════════
#  ANTI-CHEAT
# ═════════════════════════════════════════════════════════════════════════════
# Kernel/launcher anti-cheats hash the game's files. A swapped DLL — even a
# perfectly valid one — can get the launch blocked, so these installs are never
# changed unless the user explicitly overrides it for that one game.
_AC_PATTERNS = (
    ("easyanticheat", "Easy Anti-Cheat"),
    ("start_protected_game", "Easy Anti-Cheat"),
    ("battleye", "BattlEye"),
    ("beservice", "BattlEye"),
    ("beclient", "BattlEye"),
    ("gameguard", "nProtect GameGuard"),
    ("eaanticheat", "EA anticheat"),
    ("xigncode", "XIGNCODE3"),
    ("anticheatexpert", "Anti-Cheat Expert"),
    ("ace-base", "Anti-Cheat Expert"),
    ("mhyprot", "HoYoProtect"),
    ("hoyokprotect", "HoYoProtect"),
    ("denuvo-anti-cheat", "Denuvo Anti-Cheat"),
    ("denuvoanticheat", "Denuvo Anti-Cheat"),
    ("xhunter", "XHUNTER"),
    ("pnkbstr", "PunkBuster"),
    ("equ8", "EQU8"),
    ("uncheater", "UnCheater"),
    ("nexonguard", "Nexon Game Security"),
)


def _anticheat_hits(names, into):
    for n in names:
        lo = n.lower()
        for needle, label in _AC_PATTERNS:
            if needle in lo:
                into.add(label)


# ═════════════════════════════════════════════════════════════════════════════
#  ANALYSIS MODEL
# ═════════════════════════════════════════════════════════════════════════════
class SdkFile:
    """One runtime DLL on disk (or one of its .vw_backup copies)."""

    __slots__ = ("name", "path", "machine", "line", "build")

    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.machine = glib.pe_machine(path)
        self.build = build_of(path)
        line = dll_export_line(path) if name.lower() == CORE else None
        if line is None:
            line = line_of(self.build) if self.build else None
        self.line = line

    def __repr__(self):
        return f"<SdkFile {self.name} line={self.line} build={self.build}>"


class Site:
    """One bundled-SDK location together with the executables that load it."""

    __slots__ = ("sdk_dir", "machine", "exes", "requested", "declared",
                 "forced", "files", "backups", "state", "target", "flags")

    def __init__(self, sdk_dir):
        self.sdk_dir = sdk_dir
        self.machine = None
        self.exes = []            # [ExeRequest]
        self.requested = None     # what the game was BUILT to ask for
        self.declared = None      # what its exe says right now
        self.forced = False
        self.files = {}           # lower name -> SdkFile
        self.backups = {}         # lower name -> SdkFile (the .vw_backup)
        self.state = ST_NOSDK
        self.target = None        # published version that would fix / update it
        self.flags = set()

    @property
    def core(self):
        return self.files.get(CORE)

    @property
    def orphan(self):
        return not self.exes

    def backup_valid(self, name_lower=CORE):
        """A backup is only worth restoring if the loader would accept it."""
        b = self.backups.get(name_lower)
        if b is None or self.requested is None:
            return False
        if b.line != self.requested:
            return False
        return not (b.machine and self.machine and b.machine != self.machine)

    def __repr__(self):
        return (f"<Site {self.state} req={self.requested} "
                f"core={self.core.line if self.core else None} {self.sdk_dir}>")


class GameAnalysis:
    __slots__ = ("root", "sites", "anticheat", "exes", "state", "error")

    def __init__(self, root):
        self.root = root
        self.sites = []
        self.anticheat = []       # labels
        self.exes = []            # every .exe seen (icon picking reuses this)
        self.state = ST_NOSDK
        self.error = None

    @property
    def protected(self):
        return bool(self.anticheat)

    @property
    def primary(self):
        """The site that drives the badge: referenced ones first, worst first."""
        if not self.sites:
            return None
        return min(self.sites, key=lambda s: (STATE_RANK.get(s.state, 9),
                                              s.orphan, s.sdk_dir))

    def actionable(self):
        return [s for s in self.sites
                if s.state in (ST_BROKEN, ST_UPDATE, ST_TIDY)]


_SKIP_DIRS = frozenset({"_commonredist", "redist", "directx", "dotnet",
                        "vcredist", "installers", "__pycache__",
                        "node_modules", ".git"})
_MAX_DEPTH = 10
_MAX_EXES = 600
_AC_DEPTH = 4


def _load_sidecar(exe_path):
    try:
        with open(exe_path + PATCH_EXT, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _guess_sdk_dir(req, sites):
    """An exe whose path string is unreadable (encrypted) still loads from
    somewhere conventional — find the bundled copy nearest to it."""
    here = os.path.dirname(req.path)
    for rel in ("D3D12", "", os.path.join("D3D12", "x64"), "x64",
                os.path.join("D3D12", "arm64")):
        d = os.path.normcase(os.path.normpath(os.path.join(here, rel)))
        s = sites.get(d)
        if s is not None and s.core is not None:
            if not s.core.machine or s.core.machine == req.machine:
                return s.sdk_dir
    same = [s for s in sites.values()
            if s.core is not None and s.core.machine == req.machine]
    if len(same) == 1:
        return same[0].sdk_dir
    return None


def analyze_install(root):
    """Walk one install folder once and describe every Agility SDK site in it.

    Read-only. Returns a GameAnalysis whose sites still need evaluate().
    """
    root = os.path.normpath(root)
    ga = GameAnalysis(root)
    dll_dirs, backups, ac = {}, {}, set()
    base = root.rstrip(os.sep).count(os.sep)
    try:
        for dp, dn, fn in os.walk(root, topdown=True, onerror=lambda e: None):
            depth = dp.count(os.sep) - base
            dn[:] = [d for d in dn if d.lower() not in _SKIP_DIRS]
            if depth >= _MAX_DEPTH:
                dn[:] = []
            if depth <= _AC_DEPTH:
                _anticheat_hits(dn, ac)
                _anticheat_hits(fn, ac)
            for f in fn:
                lo = f.lower()
                if lo.endswith(".exe"):
                    if len(ga.exes) < _MAX_EXES:
                        ga.exes.append(os.path.join(dp, f))
                elif lo in RUNTIME_LOWER:
                    dll_dirs.setdefault(dp, {})[lo] = os.path.join(dp, f)
                elif lo.endswith(BACKUP_EXT):
                    stem = lo[:-len(BACKUP_EXT)]
                    if stem in RUNTIME_LOWER:
                        backups.setdefault(dp, {})[stem] = os.path.join(dp, f)
    except OSError as e:
        ga.error = str(e)
    ga.anticheat = sorted(ac)

    sites = {}

    def site_for(d):
        k = os.path.normcase(os.path.normpath(d))
        s = sites.get(k)
        if s is None:
            s = sites[k] = Site(os.path.normpath(d))
        return s

    for d, files in dll_dirs.items():
        if CORE in files or CORE in backups.get(d, {}):
            s = site_for(d)
            for lo, p in files.items():
                s.files[lo] = SdkFile(os.path.basename(p), p)
    for d, files in backups.items():
        if CORE in files or CORE in dll_dirs.get(d, {}):
            s = site_for(d)
            for lo, p in files.items():
                s.backups[lo] = SdkFile(lo, p)

    for exe in ga.exes:
        req = read_exe_request(exe)
        if req is None:
            continue
        sc = _load_sidecar(exe)
        if sc is not None:
            if (sc.get("patched") == req.declared
                    and sc.get("offset") == req.version_offset
                    and isinstance(sc.get("original"), int)):
                req.forced_from = sc["original"]
            else:
                req.stale_sidecar = True      # exe was replaced by an update
        d = req.sdk_dir() or _guess_sdk_dir(req, sites)
        if d is None:
            d = os.path.join(os.path.dirname(exe), "D3D12")
        site_for(d).exes.append(req)

    for s in sites.values():
        core = s.core
        if s.exes:
            s.machine = s.exes[0].machine
            originals = {r.original for r in s.exes}
            if len(originals) == 1:
                s.requested = originals.pop()
            else:
                # two executables disagree — side with the one the DLL fits
                s.flags.add("conflict")
                s.requested = (core.line if core and core.line in originals
                               else max(originals))
            s.declared = s.exes[0].declared
            s.forced = any(r.forced_from is not None for r in s.exes)
        elif core is not None:
            s.machine = core.machine
        ga.sites.append(s)

    ga.sites.sort(key=lambda s: s.sdk_dir.lower())
    return ga


# ═════════════════════════════════════════════════════════════════════════════
#  VERDICT
# ═════════════════════════════════════════════════════════════════════════════
def _newer_build(f, versions):
    """Published build newer than file `f` within f's own SDK version."""
    if f is None or f.build is None or f.line is None:
        return None
    latest = latest_in_line(versions, f.line)
    if latest is None:
        return None
    have, new = patch_of(f.build), patch_of(latest)
    if have is None or new is None or new <= have:
        return None
    return latest


def evaluate(site, inbox, versions):
    """Decide what the loader will do with this site and what would help.

    Sets site.state, site.target and site.flags. `inbox` is Windows' built-in
    SDK version; `versions` is the published NuGet version list (may be empty
    when offline — detection still works, only update discovery is lost).
    """
    keep = {f for f in site.flags if f == "conflict"}
    site.flags = keep
    site.target = None
    core = site.core
    R = site.requested
    W = inbox or 0

    if any(r.stale_sidecar for r in site.exes):
        site.flags.add("stale_sidecar")
    bak = site.backups.get(CORE)
    if bak is not None and R is not None and not site.backup_valid():
        site.flags.add("bad_backup")
    wrong_arch = bool(core and core.machine and site.machine
                      and core.machine != site.machine)
    if wrong_arch:
        site.flags.add("wrong_arch")

    # ── nothing declares a version: the game picks its SDK at run time ──────
    if R is None:
        if core is None:
            site.state = ST_NOSDK
            return site
        if (core.line or 0) >= PREVIEW_LINE_START:
            # a preview runtime inside a retail game is this tool's old doing
            site.flags.add("suspect_preview")
            site.state = ST_UNKNOWN
            return site
        site.flags.add("assumed")
        site.target = _newer_build(core, versions)
        site.state = ST_UPDATE if site.target else ST_CURRENT
        return site

    # ── exe re-declared by this tool ────────────────────────────────────────
    if site.forced:
        M = site.declared
        if core is not None and core.line == M and not wrong_arch:
            site.state = ST_FORCED
            site.target = _newer_build(core, versions)
        else:
            site.flags.add("forced_mismatch")
            site.state = ST_BROKEN
            site.target = latest_in_line(versions, R)
        return site

    # ── Windows' own runtime is at least as new: bundled copy is ignored ────
    if R <= W:
        if core is not None and (core.line != R or wrong_arch):
            site.state = ST_TIDY
            site.target = latest_in_line(versions, R)
        else:
            site.state = ST_WINDOWS
        return site

    # ── the bundled copy IS the runtime and must match exactly ──────────────
    if core is None:
        site.flags.add("missing_core")
        site.state = ST_BROKEN
        site.target = latest_in_line(versions, R)
    elif core.line != R or wrong_arch:
        site.state = ST_BROKEN
        site.target = latest_in_line(versions, R)
    else:
        site.target = _newer_build(core, versions)
        site.state = ST_UPDATE if site.target else ST_CURRENT
    return site


def evaluate_game(ga, inbox, versions):
    for s in ga.sites:
        evaluate(s, inbox, versions)
    referenced = [s for s in ga.sites if not s.orphan]
    pool = referenced or ga.sites
    ga.state = (min((s.state for s in pool), key=lambda st: STATE_RANK.get(st, 9))
                if pool else ST_NOSDK)
    return ga


# ═════════════════════════════════════════════════════════════════════════════
#  PLAIN-LANGUAGE EXPLANATION
# ═════════════════════════════════════════════════════════════════════════════
def describe(site, inbox):
    """(headline, explanation) for one site, written for a non-developer."""
    core = site.core
    R, W = site.requested, inbox
    have = (core.build or (f"SDK {core.line}" if core and core.line else "unknown")
            ) if core else "nothing"
    st = site.state

    if st == ST_NOSDK:
        return ("No Agility SDK",
                "This install doesn't bundle a DirectX 12 runtime, so there is "
                "nothing here to manage. It runs on Windows' built-in DirectX.")
    if st == ST_WINDOWS:
        return ("Running on Windows' DirectX 12",
                f"This game was built for SDK {R}. Windows already ships "
                f"version {W}, which is the same or newer, so Windows uses its "
                f"own runtime and never opens the copy in the game folder. "
                f"Nothing to do — Windows Update keeps this one current.")
    if st == ST_TIDY:
        why = ("for a different CPU type" if "wrong_arch" in site.flags
               else f"build {have}")
        return ("Leftover files (harmless)",
                f"The game asks for SDK {R}; Windows' own version {W} serves it, "
                f"so the copy in the game folder isn't used. That copy is "
                f"currently {why} — not the developer's original, left behind "
                f"by an older version of this tool. Fixing it puts a correct "
                f"SDK {R} build back.")
    if st == ST_BROKEN:
        if "missing_core" in site.flags:
            return ("Runtime missing — game can't start",
                    f"The game asks for SDK {R}, newer than Windows' {W}, so it "
                    f"must load its own D3D12Core.dll — and that file is "
                    f"missing. Repair installs a matching SDK {R} build.")
        if "forced_mismatch" in site.flags:
            return ("Forced version is inconsistent",
                    "The executable was re-declared by this tool but the "
                    "runtime next to it no longer matches. Repair returns the "
                    "game to its original files.")
        if "wrong_arch" in site.flags:
            return ("Wrong CPU type — game can't start",
                    f"The runtime in this folder was built for a different "
                    f"processor type than the game. Repair installs the right "
                    f"SDK {R} build.")
        return ("Version mismatch — game can't start",
                f"The game asks Windows for SDK {R}. That is newer than "
                f"Windows' built-in {W}, so Windows must load the copy in the "
                f"game folder — and it only accepts an exact match. The copy "
                f"there is {have}, so DirectX 12 refuses to start "
                f"(error 0x887E0003). Repair puts a matching SDK {R} build back.")
    if st == ST_UPDATE:
        note = ("" if "assumed" not in site.flags else
                " (This game chooses its runtime while running, so the "
                "requested version can't be read; staying on the same SDK "
                "version keeps it compatible.)")
        return ("Update available",
                f"The game uses its bundled runtime, build {have}. Microsoft "
                f"has published {site.target} for the same SDK version — a "
                f"drop-in servicing update the loader accepts as-is.{note}")
    if st == ST_CURRENT:
        if "assumed" in site.flags:
            return ("Up to date",
                    f"Bundled runtime is build {have}, the newest published for "
                    f"its SDK version. (This game chooses its runtime while "
                    f"running, so the requested version can't be read.)")
        return ("Up to date",
                f"The game asks for SDK {R} and uses its bundled runtime, build "
                f"{have} — an exact match and the newest build published for "
                f"SDK {R}.")
    if st == ST_FORCED:
        orig = site.requested
        return ("Forced to a newer SDK (experimental)",
                f"This game was built for SDK {orig}. Its executable has been "
                f"re-declared to SDK {site.declared} and the matching runtime "
                f"({have}) installed, so it genuinely runs on the newer "
                f"DirectX 12. Restore undoes both changes.")
    if st == ST_UNKNOWN:
        return ("Can't verify — check with the store",
                f"This game picks its DirectX runtime while running, so what it "
                f"expects can't be read from disk. The copy in its folder is "
                f"{have}, a preview build that a retail game would not ship — "
                f"most likely left by an older version of this tool. Verifying "
                f"the game's files in its launcher restores the original.")
    return ("", "")


# ═════════════════════════════════════════════════════════════════════════════
#  CLI SELF-TEST  (read-only)
# ═════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import time

    W = inbox_sdk_version()
    print(f"Windows built-in D3D12 SDK version: {W}\n")
    t0 = time.time()
    for g in glib.find_games():
        ga = evaluate_game(analyze_install(g.install_dir), W, [])
        if not ga.sites:
            continue
        ac = f"  [{', '.join(ga.anticheat)}]" if ga.anticheat else ""
        print(f"{ga.state.upper():<8} {g.name}{ac}")
        for s in ga.sites:
            core = s.core
            print(f"         {s.state:<8} requests={str(s.requested):<5} "
                  f"bundled={(core.build or core.line) if core else '-':<10} "
                  f"{ARCH_LABEL.get(s.machine, '?'):<6}"
                  f"{'packed ' if any(r.packed for r in s.exes) else ''}"
                  f"{sorted(s.flags) or ''}  "
                  f"{os.path.relpath(s.sdk_dir, ga.root)}")
    print(f"\n{time.time() - t0:.2f}s")
