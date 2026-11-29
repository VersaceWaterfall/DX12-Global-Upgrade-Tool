"""Shared fixtures: staged fake games and an offline SDK store."""

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import agility                      # noqa: E402
import engine                       # noqa: E402
import sdk_store                    # noqa: E402
import pe_factory as pf             # noqa: E402

INBOX = 616
VERSIONS = ["1.610.5", "1.611.0", "1.611.2", "1.616.1", "1.618.1", "1.618.5",
            "1.619.6", "1.620.2", "1.721.3-preview", "1.722.1-preview"]

X64, ARM64 = 0x8664, 0xAA64


def no_network(*a, **k):
    raise AssertionError("the network was used by an offline test")


def make_store(tmp, versions=VERSIONS, machines=(X64, ARM64)):
    """A library pre-filled with stand-in builds; any download is a failure."""
    lib = os.path.join(tmp, "lib")
    for v in versions:
        line, patch = agility.line_of(v), agility.patch_of(v)
        for m in machines:
            d = os.path.join(lib, v, agility.MACHINE_ARCH[m])
            pf.make_core(os.path.join(d, "D3D12Core.dll"), line, patch, m)
            pf.make_layers(os.path.join(d, "d3d12SDKLayers.dll"), line, patch, m)
    store = sdk_store.SdkStore(root=lib, cache=os.path.join(tmp, "versions.json"),
                               get=no_network, require_signature=False)
    store._versions = list(versions)
    return store


def make_engine(tmp, **kw):
    store = kw.pop("store", None) or make_store(tmp)
    log = []
    eng = engine.Engine(store,
                        manifest=engine.Manifest(os.path.join(tmp, "manifest.json")),
                        log=lambda m, t="dim": log.append((t, m)), inbox=INBOX)
    eng.test_log = log
    return eng


def stage_game(root, *, request=618, sdk_rel="D3D12", core=(618, 1),
               layers=True, exe_name="Game.exe", machine=X64,
               core_machine=None, exe_kw=None):
    """Lay out a fake install. Returns a dict of the paths created."""
    os.makedirs(root, exist_ok=True)
    out = {"root": root}
    sdk_path = ".\\" if sdk_rel in (".", "") else ".\\" + sdk_rel.replace("/", "\\") + "\\"
    kw = dict(exe_kw or {})
    if request is not None:
        out["exe"] = pf.make_game_exe(os.path.join(root, exe_name), request,
                                      sdk_path=sdk_path, machine=machine, **kw)
    else:
        out["exe"] = pf.build_pe(os.path.join(root, exe_name), machine=machine)
    sdk_dir = os.path.normpath(os.path.join(root, sdk_rel))
    out["sdk_dir"] = sdk_dir
    if core is not None:
        cm = core_machine or machine
        out["core"] = pf.make_core(os.path.join(sdk_dir, "D3D12Core.dll"),
                                   core[0], core[1], cm)
        if layers:
            out["layers"] = pf.make_layers(
                os.path.join(sdk_dir, "d3d12SDKLayers.dll"), core[0], core[1], cm)
    return out


class Sandbox:
    """Temp dir + engine with Developer Mode stubbed out — tests must never
    touch the real registry."""

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="vw_test_")
        self._dm = (engine.developer_mode_enabled, engine.set_developer_mode,
                    engine.running_images)
        engine.developer_mode_enabled = lambda: True

        def _never(on):
            raise AssertionError("a test tried to change Developer Mode")
        engine.set_developer_mode = _never
        engine.running_images = lambda: (set(), set())
        self.engine = make_engine(self.tmp)
        return self

    def __exit__(self, *exc):
        (engine.developer_mode_enabled, engine.set_developer_mode,
         engine.running_images) = self._dm
        for dp, _dn, fn in os.walk(self.tmp):
            for f in fn:
                try:
                    os.chmod(os.path.join(dp, f), 0o666)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False

    def game(self, name="Game", **kw):
        return stage_game(os.path.join(self.tmp, "games", name), **kw)

    def scan(self, g):
        return self.engine.scan(g["root"])

    def site(self, g):
        return self.scan(g).primary
