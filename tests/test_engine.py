"""Every write path, and the invariant they share: after an operation the
runtime a game will load declares exactly what its executable declares."""

import json
import os
import stat
import unittest

from sandbox import INBOX, X64, ARM64, Sandbox, stage_game
import agility
import engine
import pe_factory as pf
from agility import (BACKUP_EXT, PATCH_EXT, ST_BROKEN, ST_CURRENT, ST_FORCED,
                     ST_TIDY, ST_UPDATE, ST_WINDOWS)
from sdk_store import sha1_of


def leftovers(root):
    """Temp files an operation must never leave behind."""
    return [f for _dp, _dn, fn in os.walk(root) for f in fn
            if f.endswith(engine.NEW_EXT) or f.endswith(".part")]


def run(sb, actions):
    return sb.engine.execute(actions)


class Updates(unittest.TestCase):
    def test_update_backs_up_original_and_reset_restores_it(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            orig_core, orig_lay = sha1_of(g["core"]), sha1_of(g["layers"])
            ga = sb.scan(g)
            self.assertEqual(ga.state, ST_UPDATE)

            res = run(sb, sb.engine.plan_auto(ga, "Game"))
            self.assertTrue(all(r.ok for r in res), [r.message for r in res])
            self.assertEqual(res[0].changed, 2)
            self.assertEqual(agility.build_of(g["core"]), "1.618.5")
            self.assertEqual(agility.build_of(g["layers"]), "1.618.5")
            self.assertEqual(sha1_of(g["core"] + BACKUP_EXT), orig_core)
            self.assertEqual(sb.scan(g).state, ST_CURRENT)
            self.assertTrue(sb.engine.manifest.is_tool_file(g["core"]))
            self.assertEqual(leftovers(g["root"]), [])

            ga = sb.scan(g)
            self.assertTrue(sb.engine.modified(ga))
            res = run(sb, sb.engine.plan_reset(ga, "Game"))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(sha1_of(g["core"]), orig_core)
            self.assertEqual(sha1_of(g["layers"]), orig_lay)
            self.assertFalse(os.path.exists(g["core"] + BACKUP_EXT))
            self.assertFalse(sb.engine.manifest.is_tool_file(g["core"]))
            self.assertEqual(sb.scan(g).state, ST_UPDATE)

    def test_second_update_is_a_no_op(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertEqual(sb.engine.plan_auto(sb.scan(g)), [])

    def test_backup_is_never_overwritten_by_a_later_update(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            orig = sha1_of(g["core"])
            sb.engine.store._versions = ["1.618.1", "1.618.3"]
            pf.make_core(os.path.join(sb.engine.store.dir_for("1.618.3", "x64"),
                                      "D3D12Core.dll"), 618, 3)
            run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertEqual(agility.build_of(g["core"]), "1.618.3")
            sb.engine.store._versions = ["1.618.1", "1.618.3", "1.618.5"]
            run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertEqual(agility.build_of(g["core"]), "1.618.5")
            self.assertEqual(sha1_of(g["core"] + BACKUP_EXT), orig)

    def test_update_refuses_to_cross_sdk_versions(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            s = sb.site(g)
            before = sha1_of(g["core"])
            res = run(sb, [engine.Action("update", s, g["root"], "G", "1.620.2")])
            self.assertFalse(res[0].ok)
            self.assertEqual(sha1_of(g["core"]), before)

    def test_runtime_selected_game_updates_within_its_version(self):
        with Sandbox() as sb:
            g = sb.game(request=None, core=(618, 1))
            orig = sha1_of(g["core"])
            res = run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(agility.build_of(g["core"]), "1.618.5")
            self.assertEqual(sha1_of(g["core"] + BACKUP_EXT), orig)


class Repairs(unittest.TestCase):
    def test_broken_game_gets_matching_runtime(self):
        """The real-world case: an old version of this tool dropped a 721
        preview into a game that asks for 618."""
        with Sandbox() as sb:
            g = sb.game(request=618, core=(721, 3))
            pf.make_core(g["core"] + BACKUP_EXT, 719, 1)       # poisoned backup
            ga = sb.scan(g)
            self.assertEqual(ga.state, ST_BROKEN)
            res = run(sb, sb.engine.plan_auto(ga, "Game"))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(agility.dll_export_line(g["core"]), 618)
            self.assertEqual(agility.build_of(g["layers"]), "1.618.5")
            self.assertFalse(os.path.exists(g["core"] + BACKUP_EXT),
                             "a poisoned backup must not survive a repair")
            self.assertEqual(sb.scan(g).state, ST_CURRENT)
            self.assertEqual(leftovers(g["root"]), [])

    def test_repair_prefers_a_valid_backup(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(721, 3), layers=False)
            original = pf.make_core(g["core"] + BACKUP_EXT, 618, 2)
            want = sha1_of(original)
            res = run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(sha1_of(g["core"]), want)
            self.assertFalse(os.path.exists(g["core"] + BACKUP_EXT))

    def test_missing_runtime_is_installed(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=None)
            res = run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertTrue(res[0].ok, res[0].message)
            core = os.path.join(g["sdk_dir"], "D3D12Core.dll")
            self.assertEqual(agility.dll_export_line(core), 618)
            self.assertFalse(os.path.exists(
                os.path.join(g["sdk_dir"], "d3d12SDKLayers.dll")),
                "never add components the game didn't ship")
            self.assertEqual(sb.scan(g).state, ST_CURRENT)

    def test_tidy_restores_correct_cpu_type(self):
        """3DMark's ARM64 folders were overwritten with x64 DLLs."""
        with Sandbox() as sb:
            g = sb.game(request=610, core=(721, 3), machine=ARM64,
                        core_machine=X64)
            ga = sb.scan(g)
            self.assertEqual(ga.state, ST_TIDY)
            res = run(sb, sb.engine.plan_auto(ga))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(agility.glib.pe_machine(g["core"]), ARM64)
            self.assertEqual(agility.dll_export_line(g["core"]), 610)
            self.assertEqual(sb.scan(g).state, ST_WINDOWS)

    def test_repair_with_no_published_build_explains(self):
        with Sandbox() as sb:
            g = sb.game(request=617, core=(721, 3))
            res = run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertFalse(res[0].ok)
            self.assertIn("Verify", res[0].message)

    def test_runtime_selected_game_cannot_be_reset_blindly(self):
        with Sandbox() as sb:
            g = sb.game(request=None, core=(719, 1))
            before = sha1_of(g["core"])
            res = run(sb, sb.engine.plan_reset(sb.scan(g)))
            self.assertFalse(res[0].ok)
            self.assertIn("launcher", res[0].message)
            self.assertEqual(sha1_of(g["core"]), before)

    def test_reset_on_untouched_game_changes_nothing(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            before = sha1_of(g["core"])
            ga = sb.scan(g)
            self.assertFalse(sb.engine.modified(ga))
            res = run(sb, sb.engine.plan_reset(ga))
            self.assertTrue(res[0].ok and res[0].skipped)
            self.assertEqual(sha1_of(g["core"]), before)


class Force(unittest.TestCase):
    def test_force_and_reset_roundtrip(self):
        with Sandbox() as sb:
            g = sb.game(request=611, core=(611, 2))
            orig_core, orig_exe = sha1_of(g["core"]), sha1_of(g["exe"])
            mtime = os.stat(g["exe"]).st_mtime_ns
            ga = sb.scan(g)
            self.assertEqual(ga.state, ST_WINDOWS)

            actions, blocked = sb.engine.plan_force(ga, "1.620.2", "Game")
            self.assertEqual(blocked, {})
            res = run(sb, actions)
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(agility.read_exe_request(g["exe"]).declared, 620)
            self.assertEqual(agility.dll_export_line(g["core"]), 620)
            self.assertEqual(sha1_of(g["core"] + BACKUP_EXT), orig_core)
            self.assertTrue(os.path.exists(g["exe"] + PATCH_EXT))
            self.assertEqual(os.stat(g["exe"]).st_mtime_ns, mtime)
            ga = sb.scan(g)
            self.assertEqual(ga.state, ST_FORCED)
            self.assertEqual(ga.primary.requested, 611)

            res = run(sb, sb.engine.plan_reset(ga, "Game"))
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(sha1_of(g["exe"]), orig_exe)
            self.assertEqual(sha1_of(g["core"]), orig_core)
            self.assertFalse(os.path.exists(g["exe"] + PATCH_EXT))
            self.assertFalse(os.path.exists(g["core"] + BACKUP_EXT))
            self.assertEqual(sb.scan(g).state, ST_WINDOWS)
            self.assertEqual(sb.engine.manifest.exes, {})

    def test_reforce_keeps_the_true_original(self):
        with Sandbox() as sb:
            g = sb.game(request=611, core=(611, 2))
            orig = sha1_of(g["core"])
            run(sb, sb.engine.plan_force(sb.scan(g), "1.620.2")[0])
            run(sb, sb.engine.plan_force(sb.scan(g), "1.722.1-preview")[0])
            self.assertEqual(agility.read_exe_request(g["exe"]).declared, 722)
            self.assertEqual(sha1_of(g["core"] + BACKUP_EXT), orig)
            with open(g["exe"] + PATCH_EXT) as f:
                self.assertEqual(json.load(f)["original"], 611)
            ga = sb.scan(g)
            self.assertEqual((ga.state, ga.primary.requested), (ST_FORCED, 611))
            run(sb, sb.engine.plan_reset(ga))
            self.assertEqual(sha1_of(g["core"]), orig)
            self.assertEqual(agility.read_exe_request(g["exe"]).declared, 611)

    def test_force_same_version_is_just_an_update(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            actions, blocked = sb.engine.plan_force(sb.scan(g), "1.618.5")
            self.assertEqual([a.kind for a in actions], ["update"])
            run(sb, actions)
            self.assertFalse(os.path.exists(g["exe"] + PATCH_EXT))
            self.assertEqual(agility.read_exe_request(g["exe"]).declared, 618)

    def test_blockers(self):
        with Sandbox() as sb:
            e = sb.engine
            packed = sb.game("packed", request=611, core=(611, 2), exe_kw={
                "sections": (".text", ".rdata", ".arch", ".xcode")})
            ga = sb.scan(packed)
            self.assertIn("protected against modification",
                          " ".join(e.force_blockers(ga, ga.primary, "1.620.2")))

            ac = sb.game("ac", request=611, core=(611, 2))
            os.makedirs(os.path.join(ac["root"], "BattlEye"))
            ga = sb.scan(ac)
            self.assertIn("anti-cheat",
                          " ".join(e.force_blockers(ga, ga.primary, "1.620.2")))

            plain = sb.game("plain", request=611, core=(611, 2))
            ga = sb.scan(plain)
            self.assertIn("not newer than Windows",
                          " ".join(e.force_blockers(ga, ga.primary, "1.616.1")))
            self.assertEqual(e.force_blockers(ga, ga.primary, "1.620.2"), [])

            runtime = sb.game("rt", request=None, core=(618, 1))
            ga = sb.scan(runtime)
            actions, blocked = e.plan_force(ga, "1.620.2")
            self.assertEqual(actions, [])

    def test_failed_force_leaves_the_game_exactly_as_it_was(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            orig_core, orig_exe = sha1_of(g["core"]), sha1_of(g["exe"])
            os.chmod(g["exe"], stat.S_IREAD)            # exe can't be written
            actions, _ = sb.engine.plan_force(sb.scan(g), "1.620.2")
            res = run(sb, actions)
            self.assertFalse(res[0].ok)
            self.assertIn("left as it was", res[0].message)
            self.assertEqual(sha1_of(g["exe"]), orig_exe)
            self.assertEqual(sha1_of(g["core"]), orig_core)
            self.assertFalse(os.path.exists(g["exe"] + PATCH_EXT))
            self.assertEqual(sb.scan(g).state, ST_CURRENT)
            self.assertEqual(leftovers(g["root"]), [])

    def test_preview_needs_developer_mode(self):
        with Sandbox() as sb:
            g = sb.game(request=611, core=(611, 2))
            before = sha1_of(g["core"])
            engine.developer_mode_enabled = lambda: False
            engine.set_developer_mode = lambda on: False        # not elevated
            res = run(sb, sb.engine.plan_force(sb.scan(g), "1.722.1-preview")[0])
            self.assertFalse(res[0].ok)
            self.assertIn("Developer Mode", res[0].message)
            self.assertEqual(sha1_of(g["core"]), before)

            calls = []
            engine.set_developer_mode = lambda on: calls.append(on) or True
            res = run(sb, sb.engine.plan_force(sb.scan(g), "1.722.1-preview")[0])
            self.assertTrue(res[0].ok, res[0].message)
            self.assertEqual(calls, [True])

    def test_stale_sidecar_is_cleaned_by_reset(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            req = agility.read_exe_request(g["exe"])
            with open(g["exe"] + PATCH_EXT, "w") as f:
                json.dump({"offset": req.version_offset, "original": 611,
                           "patched": 620}, f)
            exe_before = sha1_of(g["exe"])
            run(sb, sb.engine.plan_reset(sb.scan(g)))
            self.assertFalse(os.path.exists(g["exe"] + PATCH_EXT))
            self.assertEqual(sha1_of(g["exe"]), exe_before)


class Guards(unittest.TestCase):
    def test_running_game_is_skipped(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            before = sha1_of(g["core"])
            engine.running_images = lambda: ({os.path.normcase(g["exe"])}, set())
            res = run(sb, sb.engine.plan_auto(sb.scan(g)))
            self.assertTrue(res[0].skipped and not res[0].ok)
            self.assertIn("running", res[0].message)
            self.assertEqual(sha1_of(g["core"]), before)

    def test_anticheat_games_are_repaired_but_never_updated(self):
        with Sandbox() as sb:
            upd = sb.game("upd", request=618, core=(618, 1))
            os.makedirs(os.path.join(upd["root"], "EasyAntiCheat"))
            ga = sb.scan(upd)
            self.assertEqual(ga.state, ST_UPDATE)
            self.assertEqual(sb.engine.plan_auto(ga), [])
            self.assertEqual(len(sb.engine.plan_auto(ga, include_protected=True)), 1)

            brk = sb.game("brk", request=618, core=(721, 3))
            os.makedirs(os.path.join(brk["root"], "EasyAntiCheat"))
            self.assertEqual([a.kind for a in sb.engine.plan_auto(sb.scan(brk))],
                             ["repair"])

    def test_locked_file_reports_access_denied(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1), layers=False)
            before = sha1_of(g["core"])
            with open(g["core"], "rb"):                 # hold it open: Windows
                res = run(sb, sb.engine.plan_auto(sb.scan(g)))   # refuses replace
            self.assertFalse(res[0].ok)
            self.assertEqual(sha1_of(g["core"]), before)
            self.assertEqual(leftovers(g["root"]), [])
            self.assertEqual(sb.scan(g).state, ST_UPDATE)

    def test_only_runtime_files_are_ever_touched(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(721, 3))
            extras = {}
            for n in ("d3dconfig.exe", "D3D12Core.pdb", "readme.txt"):
                p = os.path.join(g["sdk_dir"], n)
                with open(p, "wb") as f:
                    f.write(n.encode() * 50)
                extras[p] = sha1_of(p)
            run(sb, sb.engine.plan_auto(sb.scan(g)))
            for p, h in extras.items():
                self.assertEqual(sha1_of(p), h, p)

    def test_invariant_holds_across_a_mixed_library(self):
        with Sandbox() as sb:
            staged = [sb.game("a", request=618, core=(618, 1)),
                      sb.game("b", request=618, core=(721, 3)),
                      sb.game("c", request=611, core=(721, 3)),
                      sb.game("d", request=619, sdk_rel=".", core=(619, 6)),
                      sb.game("e", request=611, core=(611, 2)),
                      sb.game("f", request=618, core=None)]
            actions = []
            for g in staged:
                actions += sb.engine.plan_auto(sb.scan(g), os.path.basename(g["root"]))
            res = run(sb, actions)
            self.assertTrue(all(r.ok for r in res), [r.message for r in res])
            for g in staged:
                ga = sb.scan(g)
                self.assertIn(ga.state, (ST_CURRENT, ST_WINDOWS), g["root"])
                for s in ga.sites:
                    if s.requested and s.requested > INBOX:
                        self.assertEqual(s.core.line, s.requested)


class ManifestCompat(unittest.TestCase):
    def test_v2_manifest_is_migrated(self):
        with Sandbox() as sb:
            p = os.path.join(sb.tmp, "old.json")
            with open(p, "w") as f:
                json.dump({"version": 1, "entries": {
                    "c:\\g\\d3d12core.dll": {"installed_sha1": "abc",
                                             "sdk": "1.721.3-preview", "ts": 5}}}, f)
            m = engine.Manifest(p)
            self.assertEqual(m.files["c:\\g\\d3d12core.dll"]["sha1"], "abc")
            self.assertTrue(m.save())
            with open(p) as f:
                self.assertEqual(json.load(f)["version"], 2)

    def test_corrupt_manifest_is_tolerated(self):
        with Sandbox() as sb:
            p = os.path.join(sb.tmp, "bad.json")
            with open(p, "w") as f:
                f.write("{ not json")
            self.assertEqual(engine.Manifest(p).files, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
