"""The self-updater: what it offers, what it refuses, and how it swaps.

Everything runs against a fake GitHub and temp files. The one thing this file
cannot prove — renaming a *running* one-file exe and starting its replacement
— is covered by tests/update_harness.py, which CI freezes and runs.
"""

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import updater                                   # noqa: E402
from updater import UpdateError                  # noqa: E402

EXE = b"MZ" + bytes(range(256)) * 40             # stands in for the real exe
REAL_REDIRECT_TARGET = updater.redirect_target


def _offline(url, timeout=10):
    raise UpdateError("no connection (this test is offline)")


def setUpModule():
    # check() falls back to github.com when the API fails. No test may reach
    # the real site: unless a test passes its own `locate`, that path is dead.
    updater.redirect_target = _offline


def tearDownModule():
    updater.redirect_target = REAL_REDIRECT_TARGET


class FakeGitHub:
    """Serves one release the way api.github.com and github.com do."""

    def __init__(self, tag="v3.2.0", exe=EXE, digest=True, sha_file=True,
                 body="Adds a thing.\n\n## Details\n\n- more"):
        self.tag, self.exe, self.body = tag, exe, body
        self.digest, self.sha_file = digest, sha_file
        self.served = exe                        # tamper with this to corrupt
        self.sha_text = None
        self.exe_url = f"{updater.DOWNLOAD_PREFIX}{tag}/{updater.ASSET_NAME}"
        self.sha_url = f"{updater.DOWNLOAD_PREFIX}{tag}/{updater.SHA_NAME}"
        self.calls = []

    def sha(self):
        return hashlib.sha256(self.exe).hexdigest()

    def release(self):
        exe = {"name": updater.ASSET_NAME, "size": len(self.exe),
               "browser_download_url": self.exe_url}
        if self.digest:
            exe["digest"] = "sha256:" + self.sha()
        assets = [exe]
        if self.sha_file:
            assets.append({"name": updater.SHA_NAME, "size": 90,
                           "browser_download_url": self.sha_url})
        return {"tag_name": self.tag, "name": f"DX12 Upgrade Tool {self.tag}",
                "html_url": f"{updater.RELEASES_URL}/tag/{self.tag}",
                "body": self.body, "draft": False, "prerelease": False,
                "assets": assets}

    def __call__(self, url, rng=None, timeout=30, on_chunk=None):
        self.calls.append(url)
        if url == updater.API_LATEST:
            return 200, {}, json.dumps(self.release()).encode("utf-8")
        if url == self.exe_url:
            if on_chunk:
                half = len(self.served) // 2
                on_chunk(half)
                on_chunk(len(self.served) - half)
            return 200, {}, self.served
        if url == self.sha_url and self.sha_file:
            text = self.sha_text or f"{self.sha()}  {updater.ASSET_NAME}\r\n"
            return 200, {}, text.encode("ascii")
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vw_upd_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, name, data):
        p = self.path(name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def read(self, name):
        with open(self.path(name), "rb") as f:
            return f.read()


# ═════════════════════════════════════════════════════════════════════════════
class WhatIsOffered(unittest.TestCase):
    def test_a_newer_release_is_offered(self):
        rel = updater.check("3.1.0", get=FakeGitHub("v3.2.0"))
        self.assertEqual(rel.version, "3.2.0")
        self.assertEqual(rel.tag, "v3.2.0")
        self.assertEqual(rel.exe_size, len(EXE))
        self.assertEqual(rel.summary, "Adds a thing.")

    def test_the_same_or_an_older_release_is_not(self):
        self.assertIsNone(updater.check("3.2.0", get=FakeGitHub("v3.2.0")))
        self.assertIsNone(updater.check("3.2.1", get=FakeGitHub("v3.2.0")))
        self.assertIsNone(updater.check("4.0", get=FakeGitHub("v3.9.9")))

    def test_versions_compare_as_numbers_not_text(self):
        self.assertTrue(updater.is_newer("3.10.0", "3.9.0"))
        self.assertTrue(updater.is_newer("3.1.1", "3.1"))
        self.assertFalse(updater.is_newer("3.1", "3.1.0"))

    def test_a_tag_that_is_not_a_plain_version_is_refused(self):
        for tag in ("nightly", "v3.2.0-beta", "", "v3", "3.2.0; rm"):
            with self.assertRaises(UpdateError, msg=tag):
                updater.check("3.1.0", get=FakeGitHub(tag))

    def test_an_asset_hosted_anywhere_else_is_treated_as_absent(self):
        gh = FakeGitHub()
        for bad in ("https://evil.example/DX12_Global_Upgrade_Tool.exe",
                    "http://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/"
                    "releases/download/v3.2.0/DX12_Global_Upgrade_Tool.exe",
                    "https://github.com/someone-else/DX12-Global-Upgrade-Tool/"
                    "releases/download/v3.2.0/DX12_Global_Upgrade_Tool.exe",
                    gh.exe_url + "?x=1", gh.exe_url.replace("v3.2.0", "v3.1.0")):
            data = gh.release()
            data["assets"][0]["browser_download_url"] = bad
            rel = updater.parse_release(data)
            self.assertIsNone(rel.exe_url, bad)

    def test_the_release_page_link_cannot_point_elsewhere(self):
        data = FakeGitHub().release()
        data["html_url"] = "https://evil.example/releases/tag/v3.2.0"
        self.assertEqual(updater.parse_release(data).page_url,
                         f"{updater.RELEASES_URL}/tag/v3.2.0")

    def test_junk_from_the_server_is_an_error_not_a_crash(self):
        for body in (b"<html>", b"[]", b"null", b"\xff\xfe", b'{"tag_name": 5}'):
            with self.assertRaises(UpdateError, msg=body):
                updater.check("3.1.0", get=lambda *a, body=body: (200, {}, body))

    def test_no_network_is_an_error_not_a_crash(self):
        def offline(*a):
            raise urllib.error.URLError("getaddrinfo failed")
        with self.assertRaises(UpdateError) as cm:
            updater.check("3.1.0", get=offline)
        self.assertIn("no connection", str(cm.exception))

    def test_rate_limiting_is_reported_as_such(self):
        def limited(url, *a):
            raise urllib.error.HTTPError(url, 403, "rate limit", {}, io.BytesIO(b""))
        with self.assertRaises(UpdateError) as cm:
            updater.check("3.1.0", get=limited)
        self.assertIn("limiting", str(cm.exception))


class WhenTheApiWillNotAnswer(Temp):
    """GitHub's API gives a network address 60 anonymous requests an hour; a
    VPN or campus address shares them. The website's redirect is the way out."""

    NEWEST = f"{updater.RELEASES_URL}/tag/v3.2.0"

    @staticmethod
    def limited(gh):
        def get(url, *a):
            if url == updater.API_LATEST:
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {},
                                             io.BytesIO(b""))
            return gh(url, *a)
        return get

    def test_the_websites_redirect_says_what_is_newest(self):
        gh, asked = FakeGitHub("v3.2.0"), []

        def locate(url, timeout):
            asked.append(url)
            return self.NEWEST
        rel = updater.check("3.1.0", get=self.limited(gh), locate=locate)
        self.assertEqual(asked, [f"{updater.RELEASES_URL}/latest"])
        self.assertEqual((rel.version, rel.tag), ("3.2.0", "v3.2.0"))
        self.assertEqual((rel.exe_url, rel.sha_url), (gh.exe_url, gh.sha_url))
        self.assertEqual(rel.page_url, self.NEWEST)
        self.assertIsNone(rel.exe_sha256)
        self.assertIsNone(rel.exe_size)
        self.assertIsNone(updater.check("3.2.0", get=self.limited(gh), locate=locate))

    def test_a_download_found_that_way_is_still_verified(self):
        gh = FakeGitHub("v3.2.0")
        get = self.limited(gh)
        rel = updater.check("3.1.0", get=get, locate=lambda u, t: self.NEWEST)
        dest = updater.download(rel, self.path("a" + updater.UPDATE_EXT), get=get)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), EXE)
        gh.served = EXE[:-1] + b"\x00"
        with self.assertRaises(UpdateError) as cm:
            updater.download(rel, self.path("b" + updater.UPDATE_EXT), get=get)
        self.assertIn("SHA-256", str(cm.exception))
        self.assertFalse(os.path.exists(self.path("b" + updater.UPDATE_EXT)))

    def test_without_a_checksum_file_there_is_then_no_update(self):
        gh = FakeGitHub("v3.2.0", sha_file=False)
        get = self.limited(gh)
        rel = updater.check("3.1.0", get=get, locate=lambda u, t: self.NEWEST)
        with self.assertRaises(UpdateError) as cm:
            updater.download(rel, self.path("a" + updater.UPDATE_EXT), get=get)
        self.assertIn("checksum", str(cm.exception))
        self.assertNotIn(gh.exe_url, gh.calls)

    def test_a_redirect_that_is_not_a_release_of_this_project_is_ignored(self):
        for where in ("https://evil.example/releases/tag/v9.9.9",
                      "https://github.com/someone-else/DX12-Global-Upgrade-Tool"
                      "/releases/tag/v9.9.9",
                      updater.RELEASES_URL, None, 5,
                      f"{updater.RELEASES_URL}/tag/nightly",
                      f"{updater.RELEASES_URL}/tag/v9.9.9/../../x",
                      f"{updater.RELEASES_URL}/tag/v9.9.9?x=1"):
            with self.assertRaises(UpdateError, msg=where) as cm:
                updater.check("3.1.0", get=self.limited(FakeGitHub()),
                              locate=lambda u, t, where=where: where)
            self.assertIn("limiting", str(cm.exception))   # the API's reason stands

    def test_the_api_is_used_when_it_answers(self):
        asked = []
        rel = updater.check("3.1.0", get=FakeGitHub("v3.2.0"),
                            locate=lambda u, t: asked.append(u))
        self.assertEqual(rel.summary, "Adds a thing.")
        self.assertEqual(asked, [])


class RedirectLookup(unittest.TestCase):
    """redirect_target() itself, against a server on this machine."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                if self.path == "/latest":
                    self.send_response(302)
                    self.send_header("Location", "http://example.invalid/tag/v1.2.3")
                elif self.path == "/plain":
                    self.send_response(200)
                else:
                    self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):                     # a followed redirect would land here
                cls.followed.append(self.path)
                self.do_HEAD()

            def log_message(self, *a):
                pass

        cls.followed = []
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def test_it_reports_the_target_without_going_there(self):
        self.assertEqual(REAL_REDIRECT_TARGET(self.base + "/latest", 5),
                         "http://example.invalid/tag/v1.2.3")
        self.assertEqual(self.followed, [])

    def test_no_redirect_is_none(self):
        self.assertIsNone(REAL_REDIRECT_TARGET(self.base + "/plain", 5))

    def test_an_error_is_an_update_error(self):
        with self.assertRaises(UpdateError):
            REAL_REDIRECT_TARGET(self.base + "/missing", 5)
        with self.assertRaises(UpdateError):
            REAL_REDIRECT_TARGET("http://127.0.0.1:9/latest", 2)


class ReleaseNotesSummary(unittest.TestCase):
    def test_first_paragraph_as_plain_text(self):
        md = ("# Title\n\nThe tool now **updates itself**: see "
              "[the notes](https://x.example) and `DX12_Global_Upgrade_Tool.exe`.\n\n"
              "## Download\n\nmore")
        self.assertEqual(updater.summary_of(md),
                         "The tool now updates itself: see the notes and "
                         "DX12_Global_Upgrade_Tool.exe.")

    def test_long_text_is_cut_at_a_word(self):
        s = updater.summary_of("word " * 200, limit=40)
        self.assertLessEqual(len(s), 40)
        self.assertTrue(s.endswith("…"))

    def test_nothing_usable_is_empty(self):
        for md in (None, "", "# Only a heading", "- a list\n- only", 7):
            self.assertEqual(updater.summary_of(md), "")


# ═════════════════════════════════════════════════════════════════════════════
class DownloadIsVerified(Temp):
    def fetch(self, gh, **kw):
        rel = updater.check("3.1.0", get=gh)
        return updater.download(rel, self.path("app.exe" + updater.UPDATE_EXT),
                                get=gh, **kw)

    def gone(self):
        self.assertFalse(os.path.exists(self.path("app.exe" + updater.UPDATE_EXT)))

    def test_a_matching_download_is_saved(self):
        seen = []
        dest = self.fetch(FakeGitHub(), progress=lambda d, t: seen.append((d, t)))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), EXE)
        self.assertEqual(seen[-1], (len(EXE), len(EXE)))

    def test_either_checksum_source_is_enough(self):
        self.fetch(FakeGitHub(digest=True, sha_file=False))
        self.fetch(FakeGitHub(digest=False, sha_file=True))

    def test_a_tampered_download_is_discarded(self):
        gh = FakeGitHub()
        gh.served = EXE[:-1] + b"\x00"                 # same size, one byte off
        with self.assertRaises(UpdateError) as cm:
            self.fetch(gh)
        self.assertIn("SHA-256", str(cm.exception))
        self.gone()

    def test_a_short_download_is_discarded(self):
        gh = FakeGitHub()
        gh.served = EXE[:1000]
        with self.assertRaises(UpdateError) as cm:
            self.fetch(gh)
        self.assertIn("incomplete", str(cm.exception))
        self.gone()

    def test_something_that_is_not_a_program_is_discarded(self):
        page = b"<html>blocked by your network</html>"
        with self.assertRaises(UpdateError):
            self.fetch(FakeGitHub(exe=page))
        self.gone()

    def test_no_published_checksum_means_no_update(self):
        gh = FakeGitHub(digest=False, sha_file=False)
        with self.assertRaises(UpdateError) as cm:
            self.fetch(gh)
        self.assertIn("checksum", str(cm.exception))
        self.assertNotIn(gh.exe_url, gh.calls)          # never even fetched
        self.gone()

    def test_two_checksums_that_disagree_mean_no_update(self):
        gh = FakeGitHub()
        gh.sha_text = "0" * 64 + "  " + updater.ASSET_NAME
        with self.assertRaises(UpdateError) as cm:
            self.fetch(gh)
        self.assertIn("disagree", str(cm.exception))
        self.assertNotIn(gh.exe_url, gh.calls)
        self.gone()

    def test_an_unreadable_checksum_file_means_no_update(self):
        gh = FakeGitHub(digest=False)
        gh.sha_text = "not a checksum"
        with self.assertRaises(UpdateError):
            self.fetch(gh)
        self.gone()

    def test_a_release_without_the_exe_cannot_be_installed(self):
        gh = FakeGitHub()
        data = gh.release()
        data["assets"] = []
        rel = updater.parse_release(data)
        with self.assertRaises(UpdateError) as cm:
            updater.download(rel, self.path("x"), get=gh)
        self.assertIn("no Windows build", str(cm.exception))

    def test_a_connection_lost_mid_download_leaves_nothing(self):
        gh = FakeGitHub()
        rel = updater.check("3.1.0", get=gh)

        def flaky(url, *a):
            if url == gh.exe_url:
                raise ConnectionResetError("reset")
            return gh(url, *a)
        with self.assertRaises(UpdateError):
            updater.download(rel, self.path("app.exe" + updater.UPDATE_EXT), get=flaky)
        self.gone()


# ═════════════════════════════════════════════════════════════════════════════
class Swap(Temp):
    def test_the_new_copy_takes_the_place_and_the_old_one_is_kept(self):
        exe = self.write("app.exe", b"OLD")
        new = self.write("app.exe" + updater.UPDATE_EXT, b"NEW")
        old = updater.swap(new, exe)
        self.assertEqual(self.read("app.exe"), b"NEW")
        self.assertEqual(old, exe + updater.OLD_EXT)
        self.assertEqual(self.read("app.exe" + updater.OLD_EXT), b"OLD")
        self.assertFalse(os.path.exists(new))

    def test_a_leftover_from_the_previous_update_is_replaced(self):
        exe = self.write("app.exe", b"OLD")
        self.write("app.exe" + updater.OLD_EXT, b"ANCIENT")
        updater.swap(self.write("app.exe" + updater.UPDATE_EXT, b"NEW"), exe)
        self.assertEqual(self.read("app.exe" + updater.OLD_EXT), b"OLD")

    def test_if_the_new_copy_cannot_be_placed_the_old_one_is_put_back(self):
        exe = self.write("app.exe", b"OLD")
        with self.assertRaises(UpdateError):
            updater.swap(self.path("missing" + updater.UPDATE_EXT), exe)
        self.assertEqual(self.read("app.exe"), b"OLD")
        self.assertFalse(os.path.exists(exe + updater.OLD_EXT))

    def test_a_brief_lock_on_the_new_file_is_waited_out(self):
        exe = self.write("app.exe", b"OLD")
        new = self.write("app.exe" + updater.UPDATE_EXT, b"NEW")
        real, fails = os.replace, [2]

        def scanner_is_reading(src, dst):
            if src == new and fails[0]:
                fails[0] -= 1
                raise PermissionError(13, "sharing violation")
            return real(src, dst)
        os.replace = scanner_is_reading
        self.addCleanup(setattr, os, "replace", real)
        naps = []
        slow = updater._replace
        updater._replace = lambda s, d: slow(s, d, sleep=naps.append)
        self.addCleanup(setattr, updater, "_replace", slow)
        updater.swap(new, exe)
        self.assertEqual(self.read("app.exe"), b"NEW")
        self.assertEqual(len(naps), 2)


class AfterAnUpdate(Temp):
    def test_cleanup_removes_what_was_left_and_says_an_update_happened(self):
        exe = self.write("App.exe", b"NEW")
        self.write("app.exe" + updater.OLD_EXT, b"OLD")            # other case
        self.write("App.exe.1700000000" + updater.OLD_EXT, b"OLDER")
        self.write("App.exe" + updater.UPDATE_EXT, b"half a download")
        self.write("Other.exe" + updater.OLD_EXT, b"not ours")
        self.assertTrue(updater.cleanup(exe, sleep=lambda s: None))
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["App.exe", "Other.exe" + updater.OLD_EXT])
        self.assertFalse(updater.cleanup(exe, sleep=lambda s: None))

    def test_cleanup_waits_for_a_copy_that_is_still_closing(self):
        exe = self.write("app.exe", b"NEW")
        old = self.write("app.exe" + updater.OLD_EXT, b"OLD")
        real, busy, naps = updater._remove, [3], []

        def remove(path):
            if path == old and busy[0]:
                busy[0] -= 1
                return False
            return real(path)
        updater._remove = remove
        self.addCleanup(setattr, updater, "_remove", real)
        self.assertTrue(updater.cleanup(exe, sleep=naps.append))
        self.assertFalse(os.path.exists(old))
        self.assertEqual(len(naps), 3)

    def test_cleanup_gives_up_quietly_on_a_file_it_cannot_delete(self):
        exe = self.write("app.exe", b"NEW")
        self.write("app.exe" + updater.OLD_EXT, b"OLD")
        real = updater._remove
        updater._remove = lambda p: False
        self.addCleanup(setattr, updater, "_remove", real)
        self.assertTrue(updater.cleanup(exe, tries=3, sleep=lambda s: None))


class Relaunch(unittest.TestCase):
    def test_the_new_copy_is_told_to_unpack_for_itself(self):
        env = updater.relaunch_env({"PATH": "x", "_PYI_ARCHIVE_FILE": "old.exe"})
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(env["PATH"], "x")

    def test_source_runs_cannot_replace_themselves(self):
        target, why = updater.install_target()
        self.assertIsNone(target)
        self.assertIn("source", why)

    def test_the_update_source_is_pinned(self):
        # No environment variable may redirect the updater: an elevated
        # process inherits the unelevated user's environment.
        with open(updater.__file__, encoding="utf-8") as f:
            code = f.read().split('"""', 2)[2]
        self.assertNotIn("getenv", code)
        self.assertNotIn("environ.get", code)
        self.assertNotIn("sys.argv", code)
        self.assertTrue(updater.API_LATEST.startswith("https://api.github.com/repos/"
                                                      + updater.REPO + "/"))
        self.assertTrue(updater.DOWNLOAD_PREFIX.startswith("https://github.com/"
                                                           + updater.REPO + "/"))


if __name__ == "__main__":
    unittest.main()
