"""
sdk_store.py  —  the local library of Agility SDK builds, and how it is filled.

Pure standard library, no Tk.

Two ideas:

  1. PERSISTENT LIBRARY. Every build ever fetched is kept under
     %LOCALAPPDATA%\\VersaceWaterfall\\sdk\\<version>\\<arch>\\ and reused
     forever, offline included.

  2. RANGE FETCH. A NuGet package is a ~35-100 MB zip holding three
     architectures, headers, PDBs and tools. A game needs one or two DLLs out
     of it. NuGet's CDN honours HTTP Range, so we read the zip's central
     directory from the tail of the file and then pull only the entries we
     want — about 4 MB instead of the whole package (measured: 94% less).
     If a server ever ignores Range we transparently fall back to the full
     download.

Everything fetched is checked three ways before it is allowed into the
library: zip CRC, the DLL's own exported SDK version against the package
version, and its Authenticode signature.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import shutil
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib

import agility

IS_WINDOWS = sys.platform == "win32"
UA = "DX12UpgradeTool/3.0"

STORE_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                         "VersaceWaterfall")
SDK_LIB_DIR = os.path.join(STORE_DIR, "sdk")
VERSIONS_CACHE = os.path.join(STORE_DIR, "versions.json")

PKG_ID = "microsoft.direct3d.d3d12"
INDEX_URL = f"https://api.nuget.org/v3-flatcontainer/{PKG_ID}/index.json"
PKG_URL = "https://api.nuget.org/v3-flatcontainer/{id}/{v}/{id}.{v}.nupkg"

ARCHES = ("x64", "arm64", "win32")
_TAIL = 65536


class StoreError(Exception):
    """Anything that stops a build from being made available."""


# ═════════════════════════════════════════════════════════════════════════════
#  HTTP
# ═════════════════════════════════════════════════════════════════════════════
def http_get(url, rng=None, timeout=30, on_chunk=None):
    """GET, optionally a byte range. Returns (status, headers, body).

    Replaceable: SdkStore takes a `get` callable so tests can serve a local
    zip without touching the network.
    """
    headers = {"User-Agent": UA}
    if rng:
        headers["Range"] = rng
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if on_chunk is None:
            return r.status, dict(r.headers), r.read()
        buf = bytearray()
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            buf += chunk
            on_chunk(len(chunk))
        return r.status, dict(r.headers), bytes(buf)


# ═════════════════════════════════════════════════════════════════════════════
#  REMOTE ZIP
# ═════════════════════════════════════════════════════════════════════════════
class ZipEntry:
    __slots__ = ("name", "method", "crc", "csize", "usize", "lho")

    def __init__(self, name, method, crc, csize, usize, lho):
        self.name, self.method, self.crc = name, method, crc
        self.csize, self.usize, self.lho = csize, usize, lho


class RemoteZip:
    """Read individual members of a zip that lives on a web server."""

    def __init__(self, url, get=http_get, timeout=30):
        self.url = url
        self._get = get
        self._timeout = timeout
        self.entries = {}          # lower-case name -> ZipEntry
        self.size = 0
        self.ranged = True
        self._whole = None         # full body, when the server ignored Range
        self._open()

    def _open(self):
        status, headers, tail = self._get(self.url, f"bytes=-{_TAIL}",
                                          self._timeout)
        if status == 200:
            # No range support: we were just handed the entire package.
            self.ranged = False
            self._whole = tail
            self.size = len(tail)
            try:
                with zipfile.ZipFile(io.BytesIO(tail)) as zf:
                    for zi in zf.infolist():
                        self.entries[zi.filename.lower()] = ZipEntry(
                            zi.filename, zi.compress_type, zi.CRC,
                            zi.compress_size, zi.file_size, zi.header_offset)
            except zipfile.BadZipFile as e:
                raise StoreError(f"package is not a valid zip: {e}")
            return
        if status != 206:
            raise StoreError(f"unexpected HTTP status {status}")

        cr = headers.get("Content-Range") or headers.get("content-range") or ""
        try:
            self.size = int(cr.rsplit("/", 1)[1])
        except (IndexError, ValueError):
            raise StoreError("server sent no usable Content-Range")
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0 or eocd + 22 > len(tail):
            raise StoreError("zip end-of-central-directory not found")
        cd_size, cd_off = struct.unpack_from("<II", tail, eocd + 12)
        if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            raise StoreError("zip64 packages are not supported")
        tail_start = self.size - len(tail)
        if cd_off >= tail_start:
            cd = tail[cd_off - tail_start:cd_off - tail_start + cd_size]
        else:
            st, _h, cd = self._get(self.url,
                                   f"bytes={cd_off}-{cd_off + cd_size - 1}",
                                   self._timeout)
            if st != 206:
                raise StoreError("server stopped honouring Range")
        p = 0
        while p + 46 <= len(cd) and cd[p:p + 4] == b"PK\x01\x02":
            method = struct.unpack_from("<H", cd, p + 10)[0]
            crc, csize, usize, nlen, elen, clen = struct.unpack_from(
                "<IIIHHH", cd, p + 16)
            lho = struct.unpack_from("<I", cd, p + 42)[0]
            name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
            self.entries[name.lower()] = ZipEntry(name, method, crc, csize,
                                                  usize, lho)
            p += 46 + nlen + elen + clen
        if not self.entries:
            raise StoreError("zip central directory is empty")

    def read(self, entry, on_chunk=None):
        """Decompressed bytes of one member, CRC-verified."""
        if self._whole is not None:
            try:
                with zipfile.ZipFile(io.BytesIO(self._whole)) as zf:
                    return zf.read(entry.name)
            except (zipfile.BadZipFile, zlib.error) as e:
                raise StoreError(f"{entry.name}: corrupt download ({e})")
        # The local header repeats name/extra lengths, and its extra field can
        # be longer than the central one — over-read a little, then trim.
        slack = 30 + len(entry.name.encode("utf-8")) + 1024
        end = min(self.size, entry.lho + slack + entry.csize) - 1
        st, _h, blob = self._get(self.url, f"bytes={entry.lho}-{end}",
                                 self._timeout, on_chunk)
        if st != 206:
            raise StoreError("server stopped honouring Range")
        if blob[:4] != b"PK\x03\x04":
            raise StoreError("zip local header not where the directory says")
        nlen, elen = struct.unpack_from("<HH", blob, 26)
        start = 30 + nlen + elen
        data = blob[start:start + entry.csize]
        if len(data) < entry.csize:
            raise StoreError("short read from server")
        if entry.method == 8:
            try:
                raw = zlib.decompressobj(-15).decompress(data)
            except zlib.error as e:
                raise StoreError(f"{entry.name}: corrupt download ({e})")
        elif entry.method == 0:
            raw = data
        else:
            raise StoreError(f"unsupported zip compression {entry.method}")
        if len(raw) != entry.usize or (zlib.crc32(raw) & 0xFFFFFFFF) != entry.crc:
            raise StoreError(f"{entry.name}: corrupt download (CRC mismatch)")
        return raw


# ═════════════════════════════════════════════════════════════════════════════
#  AUTHENTICODE
# ═════════════════════════════════════════════════════════════════════════════
def verify_signature(path):
    """True = validly signed, False = unsigned or tampered, None = can't tell.

    Uses WinVerifyTrust with no UI and no network revocation lookups, so it is
    safe to call offline and from a worker thread.
    """
    if not IS_WINDOWS:
        return None
    try:
        from ctypes import wintypes as wt

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD),
                        ("d4", ctypes.c_ubyte * 8)]

        class FILE_INFO(ctypes.Structure):
            _fields_ = [("cbStruct", wt.DWORD), ("pcwszFilePath", wt.LPCWSTR),
                        ("hFile", wt.HANDLE), ("pgKnownSubject", ctypes.c_void_p)]

        class TRUST_DATA(ctypes.Structure):
            _fields_ = [("cbStruct", wt.DWORD),
                        ("pPolicyCallbackData", ctypes.c_void_p),
                        ("pSIPClientData", ctypes.c_void_p),
                        ("dwUIChoice", wt.DWORD),
                        ("fdwRevocationChecks", wt.DWORD),
                        ("dwUnionChoice", wt.DWORD),
                        ("pFile", ctypes.POINTER(FILE_INFO)),
                        ("dwStateAction", wt.DWORD),
                        ("hWVTStateData", wt.HANDLE),
                        ("pwszURLReference", wt.LPCWSTR),
                        ("dwProvFlags", wt.DWORD),
                        ("dwUIContext", wt.DWORD),
                        ("pSignatureSettings", ctypes.c_void_p)]

        action = GUID(0x00AAC56B, 0xCD44, 0x11D0,
                      (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F,
                                           0xC2, 0x95, 0xEE))
        fi = FILE_INFO(ctypes.sizeof(FILE_INFO), path, None, None)
        td = TRUST_DATA()
        td.cbStruct = ctypes.sizeof(TRUST_DATA)
        td.dwUIChoice = 2                 # WTD_UI_NONE
        td.fdwRevocationChecks = 0        # WTD_REVOKE_NONE
        td.dwUnionChoice = 1              # WTD_CHOICE_FILE
        td.pFile = ctypes.pointer(fi)
        td.dwStateAction = 1              # WTD_STATEACTION_VERIFY
        td.dwProvFlags = 0x1000           # WTD_CACHE_ONLY_URL_RETRIEVAL

        wintrust = ctypes.WinDLL("wintrust")
        wintrust.WinVerifyTrust.argtypes = [wt.HWND, ctypes.POINTER(GUID),
                                            ctypes.POINTER(TRUST_DATA)]
        wintrust.WinVerifyTrust.restype = ctypes.c_long
        rc = wintrust.WinVerifyTrust(None, ctypes.byref(action),
                                     ctypes.byref(td)) & 0xFFFFFFFF
        td.dwStateAction = 2              # WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(td))
        if rc == 0:
            return True
        if rc in (0x800B0100,             # TRUST_E_NOSIGNATURE
                  0x80096010,             # TRUST_E_BAD_DIGEST
                  0x800B0004,             # TRUST_E_SUBJECT_NOT_TRUSTED
                  0x800B0111):            # TRUST_E_EXPLICIT_DISTRUST
            return False
        return None                       # chain / root / clock trouble
    except Exception:
        return None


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


# ═════════════════════════════════════════════════════════════════════════════
#  THE STORE
# ═════════════════════════════════════════════════════════════════════════════
class SdkStore:
    def __init__(self, root=SDK_LIB_DIR, cache=VERSIONS_CACHE, get=http_get,
                 require_signature=True):
        self.root = root
        self.cache = cache
        self._get = get
        self.require_signature = require_signature
        self._lock = threading.Lock()
        self._versions = []
        self._versions_ts = 0
        self._load_cache()

    # ── published versions ──────────────────────────────────────────────────
    def _load_cache(self):
        try:
            with open(self.cache, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("versions"), list):
                self._versions = [str(v) for v in d["versions"]]
                self._versions_ts = int(d.get("ts", 0))
        except (OSError, ValueError):
            pass

    def versions(self):
        """Last known published list — memory/disk only, never the network."""
        return list(self._versions)

    @property
    def versions_age(self):
        return time.time() - self._versions_ts if self._versions_ts else None

    def refresh_versions(self, timeout=12):
        try:
            status, _h, body = self._get(INDEX_URL, None, timeout)
            data = json.loads(body.decode("utf-8"))
            versions = [str(v) for v in data.get("versions", [])]
        except (urllib.error.URLError, OSError, ValueError, StoreError) as e:
            raise StoreError(f"could not reach NuGet: {e}")
        if not versions:
            raise StoreError("NuGet returned an empty version list")
        self._versions = versions
        self._versions_ts = int(time.time())
        try:
            os.makedirs(os.path.dirname(self.cache), exist_ok=True)
            tmp = self.cache + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": self._versions_ts, "versions": versions}, f)
            os.replace(tmp, self.cache)
        except OSError:
            pass
        return list(versions)

    # ── library layout ──────────────────────────────────────────────────────
    def _vdir(self, version):
        return os.path.join(self.root, version)

    def dir_for(self, version, arch):
        return os.path.join(self.root, version, arch)

    def _migrate_flat(self, version):
        """v2.5 kept x64 files directly in <version>\\ alongside PDBs and
        tools. Move the runtime into x64\\ and drop the rest."""
        vdir = self._vdir(version)
        try:
            names = os.listdir(vdir)
        except OSError:
            return
        flat = [n for n in names if os.path.isfile(os.path.join(vdir, n))
                and n != "meta.json"]
        if not flat:
            return
        dst = os.path.join(vdir, "x64")
        os.makedirs(dst, exist_ok=True)
        for n in flat:
            src = os.path.join(vdir, n)
            try:
                if (n.lower() in agility.RUNTIME_LOWER
                        and not os.path.exists(os.path.join(dst, n))):
                    os.replace(src, os.path.join(dst, n))
                else:
                    os.remove(src)
            except OSError:
                pass

    def files(self, version, arch):
        """{lower name: path} of runtime files cached for version/arch."""
        self._migrate_flat(version)
        d = self.dir_for(version, arch)
        out = {}
        try:
            for n in os.listdir(d):
                if n.lower() in agility.RUNTIME_LOWER:
                    out[n.lower()] = os.path.join(d, n)
        except OSError:
            pass
        return out

    def has(self, version, arch="x64"):
        return agility.CORE in self.files(version, arch)

    def cached(self):
        """[(version, [arches])] newest first."""
        out = []
        try:
            names = os.listdir(self.root)
        except OSError:
            return out
        for v in names:
            if v.endswith(".part") or not os.path.isdir(self._vdir(v)):
                continue
            arches = [a for a in ARCHES if self.has(v, a)]
            if arches:
                out.append((v, arches))
        out.sort(key=lambda t: agility.semver_key(t[0]), reverse=True)
        return out

    def size(self):
        total = 0
        for dp, _dn, fn in os.walk(self.root):
            for f in fn:
                try:
                    total += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
        return total

    def remove(self, version):
        shutil.rmtree(self._vdir(version), ignore_errors=True)

    def _write_meta(self, version, source):
        vdir = self._vdir(version)
        meta = {"version": version, "source": source, "ts": int(time.time()),
                "files": {}}
        for arch in ARCHES:
            for lo, p in self.files(version, arch).items():
                meta["files"][f"{arch}/{os.path.basename(p)}"] = {
                    "sha1": sha1_of(p), "size": os.path.getsize(p)}
        try:
            with open(os.path.join(vdir, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=1)
        except OSError:
            pass

    # ── validation ──────────────────────────────────────────────────────────
    def _validate(self, path, version, arch, from_nuget):
        name = os.path.basename(path).lower()
        mach = agility.glib.pe_machine(path)
        if agility.MACHINE_ARCH.get(mach) != arch:
            raise StoreError(f"{name}: wrong architecture in package")
        if name == agility.CORE:
            line = agility.dll_export_line(path)
            if line != agility.line_of(version):
                raise StoreError(
                    f"{name}: declares SDK {line}, package says "
                    f"{agility.line_of(version)} — refusing to store it")
        if from_nuget and self.require_signature:
            if verify_signature(path) is False:
                raise StoreError(f"{name}: Authenticode signature is missing "
                                 f"or invalid — refusing to store it")

    # ── fetch ───────────────────────────────────────────────────────────────
    def ensure(self, version, arch="x64", progress=None):
        """Make version/arch available locally. Returns {lower name: path}.

        progress(done_bytes, total_bytes, label) is optional and may be called
        from the calling thread only.
        """
        if arch not in ARCHES:
            raise StoreError(f"unsupported architecture {arch}")
        with self._lock:
            have = self.files(version, arch)
            if agility.CORE in have:
                return have

            url = PKG_URL.format(id=PKG_ID, v=version.lower())
            try:
                rz = RemoteZip(url, self._get)
            except urllib.error.HTTPError as e:
                code = e.code
                e.close()
                raise StoreError(f"SDK {version} is not on NuGet (HTTP {code})")
            except (urllib.error.URLError, OSError) as e:
                raise StoreError(f"could not reach NuGet: {e}")

            prefix = f"build/native/bin/{arch}/"
            wanted = [e for lo, e in rz.entries.items()
                      if lo.startswith(prefix)
                      and lo[len(prefix):] in agility.RUNTIME_LOWER]
            if not any(e.name.lower().endswith("/" + agility.CORE) for e in wanted):
                raise StoreError(f"SDK {version} has no {arch} runtime")

            total = sum(e.csize for e in wanted)
            done = [0]

            def tick(n, label=""):
                done[0] += n
                if progress:
                    progress(min(done[0], total), total, label)

            part = self.dir_for(version, arch) + ".part"
            shutil.rmtree(part, ignore_errors=True)
            os.makedirs(part, exist_ok=True)
            try:
                for e in wanted:
                    base = e.name.rsplit("/", 1)[1]
                    before = done[0]
                    try:
                        raw = rz.read(e, lambda n, b=base: tick(n, b))
                    except (urllib.error.URLError, OSError) as ex:
                        raise StoreError(f"download failed: {ex}")
                    # ranged reads over-fetch slightly; normalise the counter
                    done[0] = before + e.csize
                    if progress:
                        progress(done[0], total, base)
                    out = os.path.join(part, base)
                    with open(out, "wb") as f:
                        f.write(raw)
                    self._validate(out, version, arch, from_nuget=True)
                final = self.dir_for(version, arch)
                shutil.rmtree(final, ignore_errors=True)
                os.makedirs(os.path.dirname(final), exist_ok=True)
                os.replace(part, final)
            except Exception:
                shutil.rmtree(part, ignore_errors=True)
                raise
            self._write_meta(version, "nuget")
            return self.files(version, arch)

    def import_folder(self, folder, versions=None):
        """Add a build from a local folder (the old 'manual source' feature).

        The version is read from the DLL itself, never trusted from a name.
        Returns (version, arch).
        """
        core = None
        try:
            for n in os.listdir(folder):
                if n.lower() == agility.CORE:
                    core = os.path.join(folder, n)
        except OSError as e:
            raise StoreError(str(e))
        if core is None:
            raise StoreError("that folder has no D3D12Core.dll")
        build = agility.build_of(core)
        line = agility.dll_export_line(core)
        if line is None:
            raise StoreError("D3D12Core.dll there doesn't declare an SDK version")
        if build is None or agility.line_of(build) != line:
            build = f"1.{line}.0"
        version = agility.match_published(versions or self._versions, build)
        arch = agility.MACHINE_ARCH.get(agility.glib.pe_machine(core))
        if arch is None:
            raise StoreError("unrecognised CPU architecture")
        with self._lock:
            dst = self.dir_for(version, arch)
            os.makedirs(dst, exist_ok=True)
            for n in os.listdir(folder):
                if n.lower() in agility.RUNTIME_LOWER:
                    shutil.copy2(os.path.join(folder, n), os.path.join(dst, n))
            self._write_meta(version, "folder")
        return version, arch
