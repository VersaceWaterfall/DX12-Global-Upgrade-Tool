"""
engine.py  —  plans and performs every change this tool makes to a game.

Pure standard library, no Tk. The UI calls scan() / plan_*() / execute() and
renders what comes back.

ONE INVARIANT governs every write path in here:

    after an operation, the D3D12Core.dll a game will load declares exactly
    the SDK version that game's executable declares.

agility.py explains why (the Windows loader rejects anything else with
0x887E0003). The operations:

    update   install a newer build of the SAME SDK version       (always safe)
    repair   a mismatched runtime -> matching one                 (fixes launch)
    tidy     same as repair, for copies Windows never loads       (cosmetic)
    reset    back to factory: undo a force, restore originals
    force    EXPERIMENTAL: install any version AND re-declare the exe to match

Backups (.vw_backup) are only ever made of a file that is a genuine original
— right SDK version, right CPU type, not something this tool wrote — and are
only ever restored if the loader would accept them. A backup that fails that
test is a leftover from an older version of this tool and is deleted.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import struct
import sys
import time

import agility
from agility import (BACKUP_EXT, CORE, PATCH_EXT, ST_BROKEN, ST_TIDY,
                     ST_UPDATE, line_of)
from sdk_store import STORE_DIR, StoreError, sha1_of

TOOL_VERSION = "3.1.0"
MANIFEST_PATH = os.path.join(STORE_DIR, "dx12_manifest.json")
NEW_EXT = ".vw_new"


class EngineError(Exception):
    """An operation refused or failed for a reason worth showing the user."""


# ═════════════════════════════════════════════════════════════════════════════
#  DEVELOPER MODE   (only preview builds need it)
# ═════════════════════════════════════════════════════════════════════════════
_DEVMODE_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"
_DEVMODE_VAL = "AllowDevelopmentWithoutDevLicense"


def developer_mode_enabled():
    """True / False, or None when it can't be read."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DEVMODE_KEY, 0,
                            winreg.KEY_READ) as k:
            v, _ = winreg.QueryValueEx(k, _DEVMODE_VAL)
            return bool(v)
    except FileNotFoundError:
        return False
    except OSError:
        return None


def set_developer_mode(on):
    """Returns True on success, False when not elevated / not permitted."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _DEVMODE_KEY, 0,
                                 winreg.KEY_SET_VALUE)
        with key:
            winreg.SetValueEx(key, _DEVMODE_VAL, 0, winreg.REG_DWORD,
                              1 if on else 0)
        return True
    except OSError:
        return False


# ═════════════════════════════════════════════════════════════════════════════
#  RUNNING PROCESSES
# ═════════════════════════════════════════════════════════════════════════════
def running_images():
    """(full paths, bare names) of running processes, lower-cased.

    A game that is running has its DLLs locked; better to say so up front than
    to fail half-way through its files.
    """
    paths, names = set(), set()
    if sys.platform != "win32":
        return paths, names
    try:
        from ctypes import wintypes as wt

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                        ("th32ProcessID", wt.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                        ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                        ("szExeFile", wt.WCHAR * 260)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wt.BOOL
        k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wt.BOOL
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD,
                                                   wt.LPWSTR,
                                                   ctypes.POINTER(wt.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL

        snap = k32.CreateToolhelp32Snapshot(2, 0)
        if not snap or snap == wt.HANDLE(-1).value:
            return paths, names
        try:
            e = PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = k32.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                name = e.szExeFile.lower()
                h = k32.OpenProcess(0x1000, False, e.th32ProcessID)
                got = False
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        n = wt.DWORD(1024)
                        if k32.QueryFullProcessImageNameW(h, 0, buf,
                                                          ctypes.byref(n)):
                            paths.add(os.path.normcase(buf.value))
                            got = True
                    finally:
                        k32.CloseHandle(h)
                if not got and name:
                    names.add(name)
                ok = k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        pass
    return paths, names


# ═════════════════════════════════════════════════════════════════════════════
#  MANIFEST
# ═════════════════════════════════════════════════════════════════════════════
class Manifest:
    """Remembers what this tool wrote, so it never mistakes its own output for
    a developer's original (which is how v1/v2 backups got poisoned)."""

    def __init__(self, path=MANIFEST_PATH):
        self.path = path
        self.files = {}
        self.exes = {}
        self.load()

    @staticmethod
    def key(p):
        return os.path.normcase(os.path.abspath(p))

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        if d.get("version") == 1:                       # v2.x layout
            for k, e in (d.get("entries") or {}).items():
                if isinstance(e, dict) and e.get("installed_sha1"):
                    self.files[k] = {"sha1": e["installed_sha1"],
                                     "version": e.get("sdk"),
                                     "ts": e.get("ts", 0)}
        else:
            self.files = d.get("files") or {}
            self.exes = d.get("exes") or {}

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 2, "tool": TOOL_VERSION,
                           "files": self.files, "exes": self.exes}, f, indent=1)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def is_tool_file(self, path, sha1=None):
        e = self.files.get(self.key(path))
        if not e:
            return False
        sha1 = sha1 or sha1_of(path)
        return bool(sha1 and e.get("sha1") == sha1)

    def record_file(self, path, sha1, version):
        self.files[self.key(path)] = {"sha1": sha1, "version": version,
                                      "ts": int(time.time())}

    def forget_file(self, path):
        self.files.pop(self.key(path), None)

    def record_exe(self, path, offset, original, patched):
        self.exes[self.key(path)] = {"offset": offset, "original": original,
                                     "patched": patched, "ts": int(time.time())}

    def forget_exe(self, path):
        self.exes.pop(self.key(path), None)


# ═════════════════════════════════════════════════════════════════════════════
#  ACTIONS / RESULTS
# ═════════════════════════════════════════════════════════════════════════════
class Action:
    __slots__ = ("kind", "site", "root", "name", "version")

    def __init__(self, kind, site, root, name="", version=None):
        self.kind = kind            # update | repair | tidy | reset | force
        self.site = site
        self.root = root
        self.name = name
        self.version = version

    def __repr__(self):
        return f"<Action {self.kind} {self.name!r} -> {self.version}>"


class Result:
    __slots__ = ("action", "ok", "message", "changed", "skipped")

    def __init__(self, action, ok, message, changed=0, skipped=False):
        self.action = action
        self.ok = ok
        self.message = message
        self.changed = changed      # files written
        self.skipped = skipped      # nothing attempted (busy, nothing to do)


def _arch_ok(f, site):
    return not (f.machine and site.machine and f.machine != site.machine)


# ═════════════════════════════════════════════════════════════════════════════
#  ENGINE
# ═════════════════════════════════════════════════════════════════════════════
class Engine:
    def __init__(self, store, manifest=None, log=None, inbox=None):
        self.store = store
        self.manifest = manifest if manifest is not None else Manifest()
        self._log = log or (lambda msg, tag="dim": None)
        self.inbox = inbox if inbox is not None else agility.inbox_sdk_version()
        self._emit = lambda e: None
        self._busy = (set(), set())

    def log(self, msg, tag="dim"):
        try:
            self._log(msg, tag)
        except Exception:
            pass

    # ── read side ───────────────────────────────────────────────────────────
    def scan(self, root):
        ga = agility.analyze_install(root)
        return agility.evaluate_game(ga, self.inbox, self.store.versions())

    def reevaluate(self, ga):
        return agility.evaluate_game(ga, self.inbox, self.store.versions())

    @staticmethod
    def _pool(ga):
        """Sites that count: the ones an executable points at, unless the game
        declares nothing — then whatever is bundled."""
        referenced = [s for s in ga.sites if not s.orphan]
        return referenced or list(ga.sites)

    def modified(self, ga):
        """Has this tool left anything in the game that 'restore' could undo?"""
        for s in self._pool(ga):
            if s.forced or s.backups or s.state in (ST_BROKEN, ST_TIDY):
                return True
            for f in s.files.values():
                if self.manifest.key(f.path) in self.manifest.files:
                    return True
        return False

    # ── planning ────────────────────────────────────────────────────────────
    def plan_auto(self, ga, name="", include_protected=False):
        """The safe default: repair what's broken, apply same-version updates,
        tidy leftovers. Anti-cheat installs are only ever repaired."""
        out = []
        for s in self._pool(ga):
            kind = {ST_BROKEN: "repair", ST_UPDATE: "update",
                    ST_TIDY: "tidy"}.get(s.state)
            if kind is None:
                continue
            if ga.protected and kind != "repair" and not include_protected:
                continue
            out.append(Action(kind, s, ga.root, name, s.target))
        return out

    def plan_reset(self, ga, name=""):
        return [Action("reset", s, ga.root, name) for s in self._pool(ga)
                if s.files or s.backups or s.forced]

    def force_blockers(self, ga, site, version):
        """Why forcing `version` onto this site is refused. Empty = allowed."""
        why = []
        M = line_of(version)
        if M is None:
            return ["that isn't a valid SDK version"]
        if not site.exes or site.requested is None:
            why.append("this game doesn't declare its SDK version in a way "
                       "that can be changed (it picks one while running)")
            return why
        if ga.protected:
            why.append(f"anti-cheat detected ({', '.join(ga.anticheat)}) — a "
                       f"changed executable would be rejected")
        if any(r.packed for r in site.exes):
            why.append("the executable is protected against modification "
                       "(DRM / anti-tamper) and would likely refuse to start")
        if "conflict" in site.flags:
            why.append("two executables here disagree about the SDK version")
        if agility.MACHINE_ARCH.get(site.machine) is None:
            why.append("unsupported CPU architecture")
        if M <= (self.inbox or 0):
            why.append(f"SDK {M} is not newer than Windows' built-in "
                       f"{self.inbox}, so Windows would ignore it")
        return why

    def plan_force(self, ga, version, name=""):
        """([actions], {site: [blockers]}) for forcing `version` game-wide."""
        actions, blocked = [], {}
        base = version.split("-")[0]
        for s in self._pool(ga):
            if not s.exes:
                continue
            M = line_of(version)
            at_build = s.core is not None and s.core.build == base
            if not s.forced and s.requested == M:
                # same SDK version: that's just a normal, safe update
                if not at_build:
                    actions.append(Action("update", s, ga.root, name, version))
                continue
            if s.forced and s.declared == M and at_build:
                continue                      # already forced to exactly this
            why = self.force_blockers(ga, s, version)
            if why:
                blocked[s] = why
            else:
                actions.append(Action("force", s, ga.root, name, version))
        return actions, blocked

    # ── execution ───────────────────────────────────────────────────────────
    def execute(self, actions, on_event=None):
        self._emit = on_event or (lambda e: None)
        self._busy = running_images()
        results = []
        self._emit({"type": "start", "total": len(actions)})
        for i, a in enumerate(actions):
            self._emit({"type": "action", "index": i, "action": a})
            try:
                r = self._run(a)
            except (StoreError, EngineError) as e:
                r = Result(a, False, str(e))
            except PermissionError:
                r = Result(a, False, "access denied — close the game and its "
                                     "launcher, and run this tool as administrator")
            except OSError as e:
                r = Result(a, False, f"file error: {e}")
            tag = "ok" if r.ok else ("warn" if r.skipped else "err")
            self.log(f"{a.kind.upper():<6} {a.name or os.path.basename(a.root)} "
                     f"— {r.message}", tag)
            results.append(r)
            self._emit({"type": "result", "index": i, "result": r})
        self.manifest.save()
        self._emit({"type": "finish", "results": results})
        self._emit = lambda e: None
        return results

    def _is_running(self, site):
        paths, names = self._busy
        for r in site.exes:
            if os.path.normcase(r.path) in paths:
                return os.path.basename(r.path)
            if os.path.basename(r.path).lower() in names:
                return os.path.basename(r.path)
        return None

    def _fresh_site(self, a):
        """Re-read the action's site from disk."""
        ga = self.scan(a.root)
        key = os.path.normcase(a.site.sdk_dir)
        for s in ga.sites:
            if os.path.normcase(s.sdk_dir) == key:
                return s
        return None

    def _run(self, a):
        s = a.site
        exe = self._is_running(s)
        if exe:
            return Result(a, False, f"{exe} is running — close the game first",
                          skipped=True)
        try:
            r = self._perform(a)
        except BaseException as e:
            if a.kind != "force":
                raise
            # A half-applied force is the one thing that must never survive:
            # put the runtime back so it matches the executable again.
            fresh = self._fresh_site(a)
            if fresh is not None and (fresh.state == ST_BROKEN or fresh.forced):
                try:
                    self._factory(fresh)
                except (StoreError, EngineError, OSError):
                    pass
            if isinstance(e, PermissionError):
                raise EngineError("could not change the executable (access "
                                  "denied) — the game was left as it was")
            if isinstance(e, (StoreError, EngineError, OSError)):
                raise EngineError(f"{e} — the game was left as it was")
            raise

        # Safety net: whatever we just did, the loader must accept the result.
        if r.ok and not r.skipped:
            fresh = self._fresh_site(a)
            if fresh is not None and fresh.state == ST_BROKEN:
                try:
                    self._factory(fresh)
                except (StoreError, EngineError, OSError):
                    pass
                return Result(a, False, "the result failed the compatibility "
                                        "check and was undone")
        return r

    def _perform(self, a):
        s = a.site
        if a.kind == "update":
            line = s.requested if s.requested is not None else (
                s.core.line if s.core else None)
            if s.forced:
                line = s.declared
            if not a.version or line_of(a.version) != line:
                raise EngineError("update must stay on the game's own SDK version")
            n = self._install(s, a.version, original_line=s.requested
                              if s.requested is not None else line)
            return Result(a, True, f"now on {a.version}", n)
        if a.kind in ("repair", "tidy", "reset"):
            n, how = self._factory(s)
            if n == 0:
                return Result(a, True, "already original — nothing to change",
                              0, skipped=True)
            return Result(a, True, how, n)
        if a.kind == "force":
            n = self._force(s, a.version)
            return Result(a, True, f"forced to {a.version} "
                                   f"(declares SDK {line_of(a.version)})", n)
        raise EngineError(f"unknown action {a.kind}")

    # ── file primitives ─────────────────────────────────────────────────────
    def _event_file(self, op, path):
        self._emit({"type": "file", "op": op, "path": path})

    def _replace(self, src, dest):
        """Copy src over dest atomically: a crash can never leave a torn DLL."""
        tmp = dest + NEW_EXT
        try:
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _put(self, src, dest, site, original_line, version, keep_backup):
        """Install src at dest. Backs the current file up first, but only if
        it is a genuine original the loader would accept."""
        bak = dest + BACKUP_EXT
        if os.path.exists(bak):
            b = agility.SdkFile(os.path.basename(dest), bak)
            if not (b.line == original_line and _arch_ok(b, site)):
                os.remove(bak)
                self._event_file("clean", bak)
                self.log(f"       removed stale backup {bak}", "dim")
        if keep_backup and not os.path.exists(bak) and os.path.exists(dest):
            cur = agility.SdkFile(os.path.basename(dest), dest)
            original = (cur.line == original_line and _arch_ok(cur, site)
                        and not self.manifest.is_tool_file(dest))
            if original:
                shutil.copy2(dest, bak)
                self._event_file("backup", bak)
        self._replace(src, dest)
        self._event_file("install", dest)
        want = sha1_of(src)
        if sha1_of(dest) != want:
            raise EngineError(f"verification failed after writing {dest}")
        self.manifest.record_file(dest, want, version)

    def _targets(self, site, need_core):
        """Lower-case runtime names this site should hold."""
        names = set(site.files)
        if need_core:
            names.add(CORE)
        return names

    def _fetch(self, site, version):
        arch = agility.MACHINE_ARCH.get(site.machine)
        if arch is None:
            raise EngineError("unsupported CPU architecture")

        def prog(done, total, label):
            self._emit({"type": "download", "done": done, "total": total,
                        "label": f"{version} · {label}"})

        if not self.store.has(version, arch):
            self.log(f"       fetching SDK {version} ({arch}) ...", "dim")
        return self.store.ensure(version, arch, prog)

    def _install(self, site, version, original_line, keep_backup=True):
        """Put `version`'s runtime files over the ones this site already has."""
        if agility.is_preview(version) and developer_mode_enabled() is False:
            if set_developer_mode(True):
                self.log("       Developer Mode enabled — Windows requires it "
                         "for preview runtimes", "warn")
            else:
                raise EngineError(
                    "this is a preview build and Windows Developer Mode is off "
                    "(run elevated, or enable it in Settings > System > For "
                    "developers)")
        lib = self._fetch(site, version)
        os.makedirs(site.sdk_dir, exist_ok=True)
        n = 0
        for lo in sorted(self._targets(site, need_core=True)):
            src = lib.get(lo)
            if src is None:
                continue                  # this build has no such component
            have = site.files.get(lo)
            dest = have.path if have else os.path.join(
                site.sdk_dir, os.path.basename(src))
            self._put(src, dest, site, original_line, version, keep_backup)
            n += 1
        core_path = (site.files[CORE].path if CORE in site.files
                     else os.path.join(site.sdk_dir, os.path.basename(lib[CORE])))
        if agility.dll_export_line(core_path) != line_of(version):
            raise EngineError("installed runtime does not declare the expected "
                              "SDK version")
        return n

    # ── factory state ───────────────────────────────────────────────────────
    def _factory(self, site):
        """Return a site to what its executable was built for.

        Exact originals from valid backups when every file has one; otherwise a
        consistent set of the newest published build of the game's own SDK
        version. Returns (files changed, description).
        """
        changed = 0
        if site.forced or any(r.stale_sidecar for r in site.exes):
            changed += self._unforce(site)
        R = site.requested
        if R is None:
            raise EngineError(
                "this game picks its DirectX runtime while running, so its "
                "original version can't be determined — use Verify in its "
                "launcher to restore the developer's files")

        redist_used = R > (self.inbox or 0)
        names = self._targets(site, need_core=redist_used and bool(site.exes))
        need_fetch, from_backup = False, []
        for lo in names:
            cur = site.files.get(lo)
            bak = site.backups.get(lo)
            bak_ok = (bak is not None and bak.line == R and _arch_ok(bak, site))
            cur_ok = (cur is not None and cur.line == R and _arch_ok(cur, site))
            if bak_ok:
                from_backup.append(lo)
            elif not cur_ok:
                need_fetch = True

        if need_fetch:
            version = agility.latest_in_line(self.store.versions(), R)
            if version is None:
                raise EngineError(
                    f"Microsoft hasn't published SDK {R} builds, so a matching "
                    f"runtime can't be downloaded — use Verify in the game's "
                    f"launcher instead")
            # current files are not originals: don't back them up, and drop
            # every old backup so nothing stale can be restored later
            n = self._install(site, version, original_line=R, keep_backup=False)
            for lo, bak in list(site.backups.items()):
                try:
                    os.remove(bak.path)
                    self._event_file("clean", bak.path)
                except OSError:
                    pass
            return changed + n, f"matching runtime installed ({version})"

        for lo in from_backup:
            bak = site.backups[lo]
            cur = site.files.get(lo)
            dest = cur.path if cur else bak.path[:-len(BACKUP_EXT)]
            self._replace(bak.path, dest)
            self._event_file("restore", dest)
            os.remove(bak.path)
            self.manifest.forget_file(dest)
            changed += 1
        # any backup left over at this point is one the loader would reject
        for lo, bak in site.backups.items():
            if lo not in from_backup and os.path.exists(bak.path):
                os.remove(bak.path)
                self._event_file("clean", bak.path)
                changed += 1
        how = ("original files restored" if from_backup
               else "executable declaration restored" if changed
               else "nothing to change")
        return changed, how

    # ── force (experimental) ────────────────────────────────────────────────
    def _write_declared(self, req, expect, new):
        st = os.stat(req.path)
        with open(req.path, "r+b") as f:
            f.seek(req.version_offset)
            cur = struct.unpack("<I", f.read(4))[0]
            if cur != expect:
                raise EngineError("the executable changed on disk since the "
                                  "scan — rescan and try again")
            f.seek(req.version_offset)
            f.write(struct.pack("<I", new))
        try:
            os.utime(req.path, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        check = agility.read_exe_request(req.path)
        if check is None or check.declared != new:
            raise EngineError("could not verify the executable after writing")

    def _force(self, site, version):
        M = line_of(version)
        R = site.requested
        n = self._install(site, version, original_line=R, keep_backup=True)
        done = []
        try:
            for req in site.exes:
                if req.declared == M:
                    continue
                self._write_declared(req, req.declared, M)
                with open(req.path + PATCH_EXT, "w", encoding="utf-8") as f:
                    json.dump({"offset": req.version_offset, "original": req.original,
                               "patched": M, "ts": int(time.time()),
                               "tool": TOOL_VERSION}, f)
                self.manifest.record_exe(req.path, req.version_offset,
                                         req.original, M)
                self._event_file("patch", req.path)
                done.append((req, req.declared))
                req.forced_from, req.declared = req.original, M
        except BaseException:
            # never leave an executable declaring a version its runtime isn't
            for req, old in done:
                try:
                    self._write_declared(req, M, old)
                    req.declared = old
                    if old == req.original:
                        req.forced_from = None
                        os.remove(req.path + PATCH_EXT)
                        self.manifest.forget_exe(req.path)
                except (OSError, EngineError):
                    pass
            raise
        return n + len(done)

    def _unforce(self, site):
        n = 0
        for req in site.exes:
            side = req.path + PATCH_EXT
            if req.forced_from is not None:
                self._write_declared(req, req.declared, req.forced_from)
                req.declared, req.forced_from = req.forced_from, None
                self._event_file("unpatch", req.path)
                n += 1
            if os.path.exists(side):
                os.remove(side)
            self.manifest.forget_exe(req.path)
            req.stale_sidecar = False
        site.forced = False
        site.declared = site.exes[0].declared if site.exes else None
        return n
