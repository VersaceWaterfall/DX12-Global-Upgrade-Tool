"""The loader model: what a game requests, what is bundled, and the verdict."""

import json
import os
import unittest

from sandbox import INBOX, VERSIONS, X64, ARM64, Sandbox, stage_game
import agility
import pe_factory as pf
from agility import (ST_BROKEN, ST_CURRENT, ST_FORCED, ST_NOSDK, ST_TIDY,
                     ST_UNKNOWN, ST_UPDATE, ST_WINDOWS)


def verdict(root):
    ga = agility.analyze_install(root)
    return agility.evaluate_game(ga, INBOX, VERSIONS)


class VersionStrings(unittest.TestCase):
    def test_line_and_patch(self):
        self.assertEqual(agility.line_of("1.618.5"), 618)
        self.assertEqual(agility.patch_of("1.618.5"), 5)
        self.assertEqual(agility.line_of("1.721.3-preview"), 721)
        self.assertEqual(agility.line_of("1.4.10"), 4)
        self.assertIsNone(agility.line_of("garbage"))

    def test_preview_detection(self):
        self.assertTrue(agility.is_preview("1.721.3-preview"))
        self.assertTrue(agility.is_preview("1.721.3"))      # 7xx is preview
        self.assertFalse(agility.is_preview("1.620.2"))

    def test_latest_in_line_ignores_list_order(self):
        v = list(reversed(VERSIONS))
        self.assertEqual(agility.latest_in_line(v, 618), "1.618.5")
        self.assertEqual(agility.latest_in_line(v, 611), "1.611.2")
        self.assertIsNone(agility.latest_in_line(v, 999))

    def test_channels(self):
        self.assertEqual(agility.latest_of_channel(VERSIONS, "stable"), "1.620.2")
        self.assertEqual(agility.latest_of_channel(VERSIONS, "preview"),
                         "1.722.1-preview")

    def test_prerelease_sorts_below_release(self):
        self.assertLess(agility.semver_key("1.717.0-preview"),
                        agility.semver_key("1.717.0"))
        self.assertLess(agility.semver_key("1.9.0"), agility.semver_key("1.619.5"))

    def test_match_published_adds_suffix(self):
        self.assertEqual(agility.match_published(VERSIONS, "1.721.3"),
                         "1.721.3-preview")
        self.assertEqual(agility.match_published(VERSIONS, "1.618.5"), "1.618.5")


class PEReading(unittest.TestCase):
    def test_exe_request_variants(self):
        with Sandbox() as sb:
            d = sb.tmp
            r = agility.read_exe_request(pf.make_game_exe(os.path.join(d, "a.exe"), 618))
            self.assertEqual((r.declared, r.sdk_path, r.packed),
                             (618, ".\\D3D12\\", False))
            r = agility.read_exe_request(pf.make_game_exe(
                os.path.join(d, "b.exe"), 611, pe64=False, machine=0x14C))
            self.assertEqual((r.declared, r.machine), (611, 0x14C))
            r = agility.read_exe_request(pf.make_game_exe(
                os.path.join(d, "c.exe"), 619, sdk_path=".\\", path_style="inline"))
            self.assertEqual(r.sdk_path, ".\\")

    def test_encrypted_path_reads_as_none_not_noise(self):
        with Sandbox() as sb:
            r = agility.read_exe_request(pf.make_game_exe(
                os.path.join(sb.tmp, "p.exe"), 4, path_style="garbage",
                sections=(".text", ".rdata", ".arch", ".xcode")))
            self.assertEqual(r.declared, 4)
            self.assertIsNone(r.sdk_path)
            self.assertTrue(r.packed)

    def test_implausible_declaration_is_rejected(self):
        with Sandbox() as sb:
            p = pf.make_game_exe(os.path.join(sb.tmp, "x.exe"), 0x5A5A5A5A)
            self.assertIsNone(agility.read_exe_request(p))

    def test_no_export_and_non_pe(self):
        with Sandbox() as sb:
            plain = pf.build_pe(os.path.join(sb.tmp, "plain.exe"))
            self.assertIsNone(agility.read_exe_request(plain))
            junk = os.path.join(sb.tmp, "junk.exe")
            with open(junk, "wb") as f:
                f.write(b"not a pe at all")
            self.assertIsNone(agility.read_exe_request(junk))
            self.assertIsNone(agility.read_exe_request(os.path.join(sb.tmp, "nope.exe")))

    def test_dll_identity(self):
        with Sandbox() as sb:
            core = pf.make_core(os.path.join(sb.tmp, "D3D12Core.dll"), 618, 5)
            self.assertEqual(agility.dll_export_line(core), 618)
            self.assertEqual(agility.build_of(core), "1.618.5")
            lay = pf.make_layers(os.path.join(sb.tmp, "d3d12SDKLayers.dll"), 618, 5)
            f = agility.SdkFile("d3d12SDKLayers.dll", lay)
            self.assertEqual((f.line, f.build), (618, "1.618.5"))

    def test_packer_heuristic(self):
        self.assertFalse(agility.is_packed((".text", ".rdata", ".data", ".pdata",
                                            ".rsrc", ".reloc", "_RDATA")))
        self.assertTrue(agility.is_packed((".text", ".arch", ".reloc")))
        self.assertTrue(agility.is_packed((".udata", ".sdata", ".data1", ".text")))
        self.assertFalse(agility.is_packed((".text", ".sdata", ".rdata")))


class Verdicts(unittest.TestCase):
    def test_matched_and_newest_is_current(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            ga = verdict(g["root"])
            self.assertEqual(ga.state, ST_CURRENT)
            self.assertIsNone(ga.primary.target)

    def test_older_build_of_same_version_is_update(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=618, core=(618, 1))["root"])
            self.assertEqual(ga.state, ST_UPDATE)
            self.assertEqual(ga.primary.target, "1.618.5")

    def test_mismatch_above_inbox_is_broken(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=618, core=(721, 3))["root"])
            self.assertEqual(ga.state, ST_BROKEN)
            self.assertEqual(ga.primary.target, "1.618.5")

    def test_request_equal_to_inbox_is_served_by_windows(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=616, core=(616, 1))["root"])
            self.assertEqual(ga.state, ST_WINDOWS)

    def test_just_above_inbox_must_match(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=617, core=(721, 3))["root"])
            self.assertEqual(ga.state, ST_BROKEN)

    def test_mismatch_below_inbox_is_only_tidy(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=611, core=(721, 3))["root"])
            self.assertEqual(ga.state, ST_TIDY)
            self.assertEqual(ga.primary.target, "1.611.2")

    def test_missing_runtime_above_inbox_is_broken(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=618, core=None)["root"])
            self.assertEqual(ga.state, ST_BROKEN)
            self.assertIn("missing_core", ga.primary.flags)

    def test_missing_runtime_below_inbox_is_fine(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=606, core=None)["root"])
            self.assertEqual(ga.state, ST_WINDOWS)

    def test_no_sdk_at_all(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=None, core=None)["root"])
            self.assertEqual(ga.state, ST_NOSDK)
            self.assertEqual(ga.sites, [])

    def test_runtime_selected_game_with_preview_is_unknown(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=None, core=(719, 1))["root"])
            self.assertEqual(ga.state, ST_UNKNOWN)
            self.assertIn("suspect_preview", ga.primary.flags)

    def test_runtime_selected_game_gets_same_version_update(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=None, core=(618, 1))["root"])
            self.assertEqual(ga.state, ST_UPDATE)
            self.assertIn("assumed", ga.primary.flags)
            self.assertEqual(ga.primary.target, "1.618.5")

    def test_wrong_cpu_type_is_flagged(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=610, core=(610, 5), machine=ARM64,
                                 core_machine=X64)["root"])
            self.assertEqual(ga.state, ST_TIDY)
            self.assertIn("wrong_arch", ga.primary.flags)
            ga = verdict(sb.game("B", request=618, core=(618, 5), machine=ARM64,
                                 core_machine=X64)["root"])
            self.assertEqual(ga.state, ST_BROKEN)

    def test_dll_next_to_exe(self):
        with Sandbox() as sb:
            ga = verdict(sb.game(request=619, sdk_rel=".", core=(619, 6))["root"])
            self.assertEqual(ga.state, ST_CURRENT)
            self.assertEqual(len(ga.sites), 1)

    def test_encrypted_path_is_associated_by_location(self):
        with Sandbox() as sb:
            g = sb.game(request=4, sdk_rel="x64", core=(4, 10),
                        exe_kw={"path_style": "garbage",
                                "sections": (".text", ".rdata", ".xcode")})
            ga = verdict(g["root"])
            self.assertEqual(len(ga.sites), 1)
            self.assertEqual(ga.primary.requested, 4)
            self.assertIsNotNone(ga.primary.core)
            self.assertEqual(ga.state, ST_WINDOWS)

    def test_anticheat_detected(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 1))
            os.makedirs(os.path.join(g["root"], "EasyAntiCheat"))
            ga = verdict(g["root"])
            self.assertTrue(ga.protected)
            self.assertIn("Easy Anti-Cheat", ga.anticheat)

    def test_poisoned_backup_is_flagged(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            pf.make_core(g["core"] + agility.BACKUP_EXT, 719, 1)
            ga = verdict(g["root"])
            self.assertIn("bad_backup", ga.primary.flags)
            self.assertFalse(ga.primary.backup_valid())

    def test_forced_sidecar_recognised(self):
        with Sandbox() as sb:
            g = sb.game(request=620, core=(620, 2))
            req = agility.read_exe_request(g["exe"])
            with open(g["exe"] + agility.PATCH_EXT, "w") as f:
                json.dump({"offset": req.version_offset, "original": 611,
                           "patched": 620}, f)
            ga = verdict(g["root"])
            self.assertEqual(ga.state, ST_FORCED)
            self.assertEqual(ga.primary.requested, 611)
            self.assertEqual(ga.primary.declared, 620)

    def test_stale_sidecar_after_game_update(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            req = agility.read_exe_request(g["exe"])
            with open(g["exe"] + agility.PATCH_EXT, "w") as f:
                json.dump({"offset": req.version_offset, "original": 611,
                           "patched": 620}, f)
            ga = verdict(g["root"])
            self.assertEqual(ga.state, ST_CURRENT)
            self.assertIn("stale_sidecar", ga.primary.flags)
            self.assertFalse(ga.primary.forced)

    def test_orphan_copy_does_not_drive_the_badge(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            pf.make_core(os.path.join(g["root"], "Engine", "Extras",
                                      "D3D12Core.dll"), 721, 3)
            ga = verdict(g["root"])
            self.assertEqual(len(ga.sites), 2)
            self.assertEqual(ga.state, ST_CURRENT)

    def test_two_sites_worst_wins(self):
        with Sandbox() as sb:
            g = sb.game(request=618, core=(618, 5))
            stage_game(os.path.join(g["root"], "tools"), request=618,
                       core=(721, 3), exe_name="Tool.exe")
            ga = verdict(g["root"])
            self.assertEqual(ga.state, ST_BROKEN)

    def test_offline_still_detects_breakage(self):
        with Sandbox() as sb:
            ga = agility.analyze_install(sb.game(request=618, core=(721, 3))["root"])
            agility.evaluate_game(ga, INBOX, [])
            self.assertEqual(ga.state, ST_BROKEN)
            self.assertIsNone(ga.primary.target)

    def test_every_state_has_an_explanation(self):
        with Sandbox() as sb:
            cases = [dict(request=618, core=(618, 5)), dict(request=618, core=(618, 1)),
                     dict(request=618, core=(721, 3)), dict(request=611, core=(721, 3)),
                     dict(request=611, core=(611, 2)), dict(request=None, core=(719, 1)),
                     dict(request=618, core=None)]
            for i, kw in enumerate(cases):
                ga = verdict(sb.game(f"g{i}", **kw)["root"])
                title, text = agility.describe(ga.primary, INBOX)
                self.assertTrue(title and len(text) > 40, kw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
