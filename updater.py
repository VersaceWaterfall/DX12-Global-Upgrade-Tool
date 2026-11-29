"""
updater.py — the tool updating *itself* (nothing to do with the games' SDK).

    check(current)        the newest published release, if newer than current
                          (the API first; github.com's own redirect when the
                          API will not answer — see latest())
    download(rel, dest)   fetch its exe and verify it before it is trusted
    install_target()      which file an update would replace (frozen builds)
    swap(new, exe)        put the new exe where the running one is
    relaunch(exe)         start it as an independent process
    cleanup(exe)          remove what an earlier update left behind

Nothing here runs on its own. The window calls check() at start-up (a
Settings switch turns that off) and everything else only after the update
button was pressed and confirmed. No Tk in this module.

TRUST — be exact about this, because the exe is unsigned and runs elevated:

  * The source is pinned in code: one repository, one asset name, HTTPS, and
    a download URL that must be exactly that repository's release asset. No
    environment variable, setting or command-line switch can redirect it —
    do not add one, not even "for testing": an elevated process reads the
    unelevated user's environment.
  * The download must match the SHA-256 GitHub publishes for it (the API's
    digest and/or the .sha256 file the release workflow attaches; if both
    exist they must agree). That proves the file arrived as published. It
    does NOT prove who published it: whoever controls the GitHub account
    controls both. Only a code-signing certificate would close that gap,
    which is why an update is always a click and never automatic.

SWAP — Windows will not overwrite a running exe, but it will rename one. So
the download is written beside it as <exe>.vw_update, the running copy is
renamed to <exe>.vw_old, the new one is renamed into place and started, and
the next start deletes .vw_old. If the second rename fails, the first is
undone: the running copy is always left usable.

RELAUNCH — a PyInstaller one-file exe unpacks into a temp folder that the
exiting copy deletes. A process started from it is, by default (PyInstaller
>= 6.9), assumed to be a worker that shares that folder, so the new copy is
started with PYINSTALLER_RESET_ENVIRONMENT=1 and the DLL search path the
bootloader set is cleared first. tests/update_harness.py proves this against
a real frozen build; CI runs it on every push.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

import agility
import sdk_store

REPO = "VersaceWaterfall/DX12-Global-Upgrade-Tool"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases"
DOWNLOAD_PREFIX = f"{RELEASES_URL}/download/"
ASSET_NAME = "DX12_Global_Upgrade_Tool.exe"
SHA_NAME = ASSET_NAME + ".sha256"

UPDATE_EXT = ".vw_update"       # the download, until it has been verified
OLD_EXT = ".vw_old"             # the copy that was running, until the next start

MAX_EXE_BYTES = 200 * 1024 * 1024
_VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")
_SHA_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")


class UpdateError(Exception):
    """Anything that stops an update. The running copy is left usable."""


class Release:
    """What GitHub says about one published release, already validated."""

    __slots__ = ("version", "tag", "summary", "page_url", "exe_url", "exe_size",
                 "exe_sha256", "sha_url")

    def __init__(self, version, tag=None, summary="", page_url=None, exe_url=None,
                 exe_size=None, exe_sha256=None, sha_url=None):
        self.version = version
        self.tag = tag or f"v{version}"
        self.summary = summary
        self.page_url = page_url or f"{RELEASES_URL}/tag/{self.tag}"
        self.exe_url = exe_url
        self.exe_size = exe_size
        self.exe_sha256 = exe_sha256
        self.sha_url = sha_url


# ═════════════════════════════════════════════════════════════════════════════
#  ASKING GITHUB
# ═════════════════════════════════════════════════════════════════════════════
NO_RELEASE = "no release has been published"


def _reason(e, missing=NO_RELEASE):
    code = getattr(e, "code", None)
    if code in (403, 429):
        return "GitHub is limiting requests from this network; try again later"
    if code == 404:
        return missing
    if code:
        return f"GitHub answered {code}"
    why = getattr(e, "reason", None)
    return f"no connection ({why})" if why else (str(e) or type(e).__name__)


def _fetch(get, url, timeout, on_chunk=None, missing=NO_RELEASE):
    try:
        status, _headers, body = get(url, None, timeout, on_chunk)
    except (OSError, http.client.HTTPException, ValueError) as e:
        why = _reason(e, missing)
        if isinstance(e, urllib.error.HTTPError):
            e.close()
        raise UpdateError(why) from None
    if status != 200:
        raise UpdateError(f"the server answered {status}")
    return body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None                               # surface the 3xx instead


def redirect_target(url, timeout=10):
    """Where `url` redirects to (one hop), without fetching what is behind it.
    None if it does not redirect."""
    req = urllib.request.Request(url, method="HEAD",
                                 headers={"User-Agent": sdk_store.UA})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout):
            return None
    except urllib.error.HTTPError as e:
        try:
            if e.code in (301, 302, 303, 307, 308):
                return e.headers.get("Location")
            raise UpdateError(_reason(e)) from None
        finally:
            e.close()
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise UpdateError(_reason(e)) from None


def summary_of(markdown, limit=300):
    """The first paragraph of the release notes as plain text.

    That paragraph is what the update dialog shows, so the notes in
    docs/release-notes/ start with one plain sentence saying what is new.
    """
    if not isinstance(markdown, str):
        return ""
    for block in re.split(r"\r?\n[ \t]*\r?\n", markdown.strip()):
        block = block.strip()
        if not block or block.startswith(("#", "|", "```", "<", "- ", "* ", ">")):
            continue
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", block)   # [text](url)
        text = " ".join(text.replace("*", "").replace("`", "").split())
        if len(text) > limit:
            text = text[:limit - 1].rsplit(" ", 1)[0] + "…"
        return text
    return ""


def parse_release(data):
    """GitHub's JSON as a Release. None of its URLs is taken on trust: an
    asset whose address is not exactly this repository's is treated as absent."""
    if not isinstance(data, dict):
        raise UpdateError("GitHub's answer could not be read")
    tag = data.get("tag_name")
    tag = tag if isinstance(tag, str) else ""
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    if not _VERSION_RE.match(version):
        raise UpdateError(f"unexpected release tag {tag!r}")

    assets = {}
    for a in data.get("assets") or []:
        if isinstance(a, dict) and isinstance(a.get("name"), str):
            assets[a["name"]] = a

    def url_of(name):
        u = assets.get(name, {}).get("browser_download_url")
        return u if u == f"{DOWNLOAD_PREFIX}{tag}/{name}" else None

    exe = assets.get(ASSET_NAME, {})
    sha = None
    digest = exe.get("digest")
    if isinstance(digest, str) and digest.lower().startswith("sha256:"):
        m = _SHA_RE.fullmatch(digest[7:].strip())
        sha = m.group(0).lower() if m else None
    size = exe.get("size")
    page = data.get("html_url")
    if not (isinstance(page, str) and page.startswith(RELEASES_URL + "/")):
        page = None
    return Release(version, tag, summary_of(data.get("body")), page,
                   url_of(ASSET_NAME),
                   size if isinstance(size, int) and size > 0 else None,
                   sha, url_of(SHA_NAME))


def release_from_tag(tag):
    """A Release built from nothing but its tag: the asset addresses follow
    from it. No size, digest or notes — download() then relies on the .sha256
    file, and refuses if there is none."""
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    if not _VERSION_RE.match(version):
        raise UpdateError(f"unexpected release tag {tag!r}")
    base = f"{DOWNLOAD_PREFIX}{tag}/"
    return Release(version, tag, exe_url=base + ASSET_NAME, sha_url=base + SHA_NAME)


def latest_from_website(locate=None, timeout=10):
    """The newest release, read from where github.com/…/releases/latest
    redirects. Used when the API will not answer."""
    where = (locate or redirect_target)(f"{RELEASES_URL}/latest", timeout)
    prefix = f"{RELEASES_URL}/tag/"
    if not (isinstance(where, str) and where.startswith(prefix)):
        raise UpdateError(NO_RELEASE)
    return release_from_tag(where[len(prefix):])


def is_newer(candidate, current):
    return agility.semver_key(candidate) > agility.semver_key(current)


def latest(get=None, timeout=10, locate=None):
    """The newest published release.

    The API is asked first: it also gives the notes, the size and a digest.
    But it allows a network address only 60 anonymous requests an hour, and a
    VPN, campus or mobile address shares that with everyone behind it — so
    when it will not answer, the website's own redirect is used instead.
    """
    try:
        body = _fetch(get or sdk_store.http_get, API_LATEST, timeout)
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise UpdateError("GitHub's answer could not be read") from None
        return parse_release(data)
    except UpdateError as api_error:
        try:
            return latest_from_website(locate, timeout)
        except UpdateError:
            raise api_error from None


def check(current, get=None, timeout=10, locate=None):
    """The newest release if it is newer than `current`, else None."""
    rel = latest(get, timeout, locate)
    return rel if is_newer(rel.version, current) else None


# ═════════════════════════════════════════════════════════════════════════════
#  DOWNLOAD + VERIFY
# ═════════════════════════════════════════════════════════════════════════════
def _remove(path):
    """True when nothing is left at `path`."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return not os.path.exists(path)
    return True


def download(rel, dest, get=None, progress=None, timeout=60):
    """Fetch the release's exe to `dest`, verified. On any failure raises
    UpdateError and leaves nothing at `dest`."""
    get = get or sdk_store.http_get
    if not rel.exe_url:
        raise UpdateError("this release has no Windows build attached")

    expected = set()
    if rel.exe_sha256:
        expected.add(rel.exe_sha256.lower())
    if rel.sha_url:
        text = _fetch(get, rel.sha_url, timeout, missing=(
            "the release publishes no checksum, so the download could not be "
            "verified")).decode("ascii", "replace")
        m = _SHA_RE.search(text)
        if not m:
            raise UpdateError("the published checksum file could not be read")
        expected.add(m.group(0).lower())
    if not expected:
        raise UpdateError("the release publishes no checksum, so the download "
                          "could not be verified")
    if len(expected) > 1:
        raise UpdateError("the release's two published checksums disagree")
    want = expected.pop()

    got = [0]

    def on_chunk(n):
        got[0] += n
        if progress:
            progress(got[0], rel.exe_size or 0)

    data = _fetch(get, rel.exe_url, timeout, on_chunk,
                  missing="this release has no Windows build attached")
    if rel.exe_size and len(data) != rel.exe_size:
        raise UpdateError(f"the download is incomplete ({len(data)} of "
                          f"{rel.exe_size} bytes)")
    if not 2 < len(data) <= MAX_EXE_BYTES or data[:2] != b"MZ":
        raise UpdateError("the download is not a Windows program")
    if hashlib.sha256(data).hexdigest() != want:
        raise UpdateError("the download does not match its published SHA-256 "
                          "and was discarded")
    try:
        with open(dest, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        _remove(dest)
        raise UpdateError(f"the update could not be saved beside the program "
                          f"({e.strerror or e})") from None
    return dest


# ═════════════════════════════════════════════════════════════════════════════
#  SWAP + RELAUNCH
# ═════════════════════════════════════════════════════════════════════════════
def install_target():
    """(the exe an update would replace, "") — or (None, why it can't)."""
    if not getattr(sys, "frozen", False):
        return None, "it is running from source, not as the exe"
    exe = os.path.abspath(sys.executable)
    probe = exe + ".vw_probe"
    try:
        with open(probe, "wb"):
            pass
        os.remove(probe)
    except OSError:
        _remove(probe)
        return None, "Windows will not let it write to its own folder"
    return exe, ""


def _replace(src, dst, tries=8, delay=0.25, sleep=time.sleep):
    """os.replace, patient with the virus scanner that is reading a new exe."""
    for attempt in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            sleep(delay)


def swap(new_path, exe_path):
    """Put new_path where exe_path is. Returns where the old copy went.

    Either both renames happen or neither is left standing.
    """
    old = exe_path + OLD_EXT
    if not _remove(old):                          # still locked from last time
        old = f"{exe_path}.{int(time.time())}{OLD_EXT}"
    try:
        _replace(exe_path, old)
    except OSError as e:
        raise UpdateError(f"the running copy could not be moved aside "
                          f"({e.strerror or e})") from None
    try:
        _replace(new_path, exe_path)
    except OSError as e:
        try:
            os.replace(old, exe_path)             # put the running copy back
        except OSError:
            pass
        raise UpdateError(f"the new version could not be put in place "
                          f"({e.strerror or e})") from None
    return old


def relaunch_env(environ=None):
    """The environment for a copy that must outlive this one."""
    env = dict(os.environ if environ is None else environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def relaunch(exe_path):
    """Start exe_path as an independent process."""
    try:                                          # undo the bootloader's DLL path
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
        k32.SetDllDirectoryW.restype = ctypes.c_int
        k32.SetDllDirectoryW(None)
    except Exception:
        pass
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        subprocess.Popen([exe_path], env=relaunch_env(),
                         cwd=os.path.dirname(exe_path) or None, close_fds=True,
                         creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    except OSError as e:
        if getattr(e, "winerror", None) != 740:   # 740 = needs elevation
            raise UpdateError(f"the new version could not be started "
                              f"({e.strerror or e})") from None
    # This copy is not elevated (the shipped manifest prevents that, but a
    # compatibility shim can): let the shell start it, which may ask via UAC.
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        os.startfile(exe_path)
    except OSError as e:
        raise UpdateError(f"the new version could not be started "
                          f"({e.strerror or e})") from None


def leftovers(exe_path):
    folder, name = os.path.split(os.path.abspath(exe_path))
    low = name.lower()
    out = []
    try:
        for f in os.listdir(folder):
            fl = f.lower()
            if fl != low and fl.startswith(low) and fl.endswith((OLD_EXT, UPDATE_EXT)):
                out.append(os.path.join(folder, f))
    except OSError:
        pass
    return out


def cleanup(exe_path, tries=12, delay=1.0, sleep=time.sleep):
    """Delete what an earlier update left beside the exe.

    Returns True if an old copy was there — i.e. this start follows an update.
    Retries, because the copy that started us may still be shutting down.
    """
    found = leftovers(exe_path)
    updated = any(p.lower().endswith(OLD_EXT) for p in found)
    for attempt in range(tries):
        found = [p for p in found if not _remove(p)]
        if not found:
            break
        if attempt < tries - 1:
            sleep(delay)
    return updated
