"""The SDK library: range fetching, validation, layout, offline behaviour."""

import io
import json
import os
import shutil
import struct
import tempfile
import unittest
import urllib.error
import zipfile

import sandbox                      # noqa: F401  (sets sys.path)
import agility
import sdk_store
import pe_factory as pf
from sdk_store import SdkStore, StoreError


def make_nupkg(version, *, lie_about_line=None, arches=("x64", "arm64"),
               junk_mb=2):
    """Bytes of a fake .nupkg: runtime DLLs plus bulk the fetcher must skip."""
    tmp = tempfile.mkdtemp(prefix="vw_pkg_")
    try:
        line, patch = agility.line_of(version), agility.patch_of(version)
        mach = {"x64": 0x8664, "arm64": 0xAA64, "win32": 0x14C}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("build/native/include/d3d12.h", os.urandom(junk_mb << 20))
            for a in arches:
                core = pf.make_core(os.path.join(tmp, a, "D3D12Core.dll"),
                                    lie_about_line or line, patch, mach[a])
                lay = pf.make_layers(os.path.join(tmp, a, "d3d12SDKLayers.dll"),
                                     line, patch, mach[a])
                zf.write(core, f"build/native/bin/{a}/D3D12Core.dll")
                zf.write(lay, f"build/native/bin/{a}/d3d12SDKLayers.dll")
                zf.writestr(f"build/native/bin/{a}/d3dconfig.exe", b"tool" * 4000)
                zf.writestr(f"build/native/bin/{a}/D3D12Core.pdb",
                            os.urandom(300_000))
        return buf.getvalue()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class FakeNuGet:
    """Stands in for api.nuget.org. Counts bytes actually served."""

    def __init__(self, packages, versions, ranges=True, corrupt=False):
        self.packages = packages            # version -> bytes
        self.versions = versions
        self.ranges = ranges
        self.corrupt = corrupt
        self.served = 0
        self.calls = 0

    def __call__(self, url, rng=None, timeout=30, on_chunk=None):
        self.calls += 1
        if url.endswith("index.json"):
            body = json.dumps({"versions": self.versions}).encode()
            return 200, {}, body
        version = url.rsplit("/", 2)[1]
        data = self.packages.get(version)
        if data is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {},
                                         io.BytesIO(b""))
        if not rng or not self.ranges:
            self.served += len(data)
            if on_chunk:
                on_chunk(len(data))
            return 200, {}, data
        spec = rng.split("=", 1)[1]
        if spec.startswith("-"):
            n = min(int(spec[1:]), len(data))
            start, end = len(data) - n, len(data) - 1
        else:
            a, b = spec.split("-")
            start, end = int(a), min(int(b), len(data) - 1)
        body = data[start:end + 1]
        if self.corrupt and not spec.startswith("-") and body[:4] == b"PK\x03\x04":
            # flip bytes just inside the member's compressed stream
            nlen, elen = struct.unpack_from("<HH", body, 26)
            s = 30 + nlen + elen + 4
            body = body[:s] + bytes(b ^ 0xFF for b in body[s:s + 24]) + body[s + 24:]
        self.served += len(body)
        if on_chunk:
            on_chunk(len(body))
        return 206, {"Content-Range": f"bytes {start}-{end}/{len(data)}"}, body


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vw_store_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def store(self, net):
        return SdkStore(root=os.path.join(self.tmp, "lib"),
                        cache=os.path.join(self.tmp, "versions.json"),
                        get=net, require_signature=False)


class Fetching(StoreCase):
    def test_range_fetch_downloads_only_what_is_needed(self):
        pkg = make_nupkg("1.618.5")
        net = FakeNuGet({"1.618.5": pkg}, ["1.618.5"])
        st = self.store(net)
        files = st.ensure("1.618.5", "x64")
        self.assertEqual(sorted(files), ["d3d12core.dll", "d3d12sdklayers.dll"])
        self.assertEqual(agility.dll_export_line(files["d3d12core.dll"]), 618)
        self.assertLess(net.served, len(pkg) * 0.2,
                        "most of the package must never be downloaded")
        self.assertNotIn("d3dconfig.exe", os.listdir(st.dir_for("1.618.5", "x64")))
        self.assertTrue(os.path.exists(
            os.path.join(st.root, "1.618.5", "meta.json")))

    def test_cached_build_needs_no_network(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5")}, ["1.618.5"])
        st = self.store(net)
        st.ensure("1.618.5", "x64")
        calls = net.calls
        st.ensure("1.618.5", "x64")
        self.assertEqual(net.calls, calls)
        offline = self.store(sandbox.no_network)
        self.assertTrue(offline.has("1.618.5", "x64"))
        offline.ensure("1.618.5", "x64")

    def test_arm64_is_fetched_separately(self):
        net = FakeNuGet({"1.610.5": make_nupkg("1.610.5")}, ["1.610.5"])
        st = self.store(net)
        files = st.ensure("1.610.5", "arm64")
        self.assertEqual(agility.glib.pe_machine(files["d3d12core.dll"]), 0xAA64)
        self.assertFalse(st.has("1.610.5", "x64"))
        self.assertEqual(st.cached(), [("1.610.5", ["arm64"])])

    def test_server_without_range_support_still_works(self):
        pkg = make_nupkg("1.618.5")
        net = FakeNuGet({"1.618.5": pkg}, ["1.618.5"], ranges=False)
        files = self.store(net).ensure("1.618.5", "x64")
        self.assertEqual(agility.build_of(files["d3d12core.dll"]), "1.618.5")
        self.assertEqual(net.served, len(pkg))

    def test_progress_reaches_total(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5")}, ["1.618.5"])
        seen = []
        self.store(net).ensure("1.618.5", "x64",
                               lambda done, total, label: seen.append((done, total)))
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertTrue(all(d <= t for d, t in seen))


class Validation(StoreCase):
    def test_corrupt_download_is_rejected_and_not_stored(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5")}, ["1.618.5"],
                        corrupt=True)
        st = self.store(net)
        with self.assertRaises(StoreError):
            st.ensure("1.618.5", "x64")
        self.assertFalse(st.has("1.618.5", "x64"))
        self.assertFalse(os.path.exists(st.dir_for("1.618.5", "x64") + ".part"))

    def test_dll_that_lies_about_its_version_is_rejected(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5", lie_about_line=721)},
                        ["1.618.5"])
        st = self.store(net)
        with self.assertRaises(StoreError) as cm:
            st.ensure("1.618.5", "x64")
        self.assertIn("declares SDK 721", str(cm.exception))
        self.assertFalse(st.has("1.618.5", "x64"))

    def test_unknown_version_and_arch(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5", arches=("x64",))},
                        ["1.618.5"])
        st = self.store(net)
        with self.assertRaises(StoreError):
            st.ensure("1.999.0", "x64")
        with self.assertRaises(StoreError):
            st.ensure("1.618.5", "arm64")
        with self.assertRaises(StoreError):
            st.ensure("1.618.5", "mips")

    def test_signature_gate(self):
        net = FakeNuGet({"1.618.5": make_nupkg("1.618.5")}, ["1.618.5"])
        strict = SdkStore(root=os.path.join(self.tmp, "strict"),
                          cache=os.path.join(self.tmp, "v2.json"), get=net,
                          require_signature=True)
        with self.assertRaises(StoreError) as cm:
            strict.ensure("1.618.5", "x64")      # stand-in DLLs are unsigned
        self.assertIn("signature", str(cm.exception))
        self.assertFalse(strict.has("1.618.5", "x64"))


class Library(StoreCase):
    def test_versions_are_cached_for_offline_use(self):
        net = FakeNuGet({}, ["1.618.5", "1.620.2", "1.722.1-preview"])
        st = self.store(net)
        self.assertEqual(st.versions(), [])
        self.assertEqual(len(st.refresh_versions()), 3)
        again = self.store(sandbox.no_network)
        self.assertEqual(again.versions(), ["1.618.5", "1.620.2", "1.722.1-preview"])

    def test_refresh_failure_keeps_last_known_list(self):
        st = self.store(FakeNuGet({}, ["1.618.5"]))
        st.refresh_versions()

        def down(*a, **k):
            raise urllib.error.URLError("no route")
        st._get = down
        with self.assertRaises(StoreError):
            st.refresh_versions()
        self.assertEqual(st.versions(), ["1.618.5"])

    def test_v25_flat_layout_is_migrated(self):
        st = self.store(sandbox.no_network)
        vdir = os.path.join(st.root, "1.721.3-preview")
        pf.make_core(os.path.join(vdir, "D3D12Core.dll"), 721, 3)
        pf.make_layers(os.path.join(vdir, "d3d12SDKLayers.dll"), 721, 3)
        for junk in ("D3D12Core.pdb", "d3dconfig.exe"):
            with open(os.path.join(vdir, junk), "wb") as f:
                f.write(b"x" * 1000)
        self.assertTrue(st.has("1.721.3-preview", "x64"))
        self.assertEqual(sorted(os.listdir(vdir)), ["x64"])
        self.assertEqual(sorted(st.files("1.721.3-preview", "x64")),
                         ["d3d12core.dll", "d3d12sdklayers.dll"])

    def test_import_from_folder(self):
        st = self.store(sandbox.no_network)
        st._versions = ["1.721.3-preview"]
        src = os.path.join(self.tmp, "manual")
        pf.make_core(os.path.join(src, "D3D12Core.dll"), 721, 3)
        pf.make_layers(os.path.join(src, "d3d12SDKLayers.dll"), 721, 3)
        with open(os.path.join(src, "notes.txt"), "w") as f:
            f.write("ignored")
        version, arch = st.import_folder(src)
        self.assertEqual((version, arch), ("1.721.3-preview", "x64"))
        self.assertTrue(st.has(version, arch))
        with self.assertRaises(StoreError):
            st.import_folder(self.tmp)

    def test_remove_and_size(self):
        st = self.store(FakeNuGet({"1.618.5": make_nupkg("1.618.5")}, ["1.618.5"]))
        st.ensure("1.618.5", "x64")
        self.assertGreater(st.size(), 0)
        st.remove("1.618.5")
        self.assertEqual(st.cached(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
