"""
End-to-end drive of the real window against a sandbox library.

    python tests/ui_smoke.py            (opens the window briefly)

Not part of `unittest discover` because it needs a display. It stages fake
installs, points the app at them and an offline SDK store, then clicks through
every workflow and asserts what ended up on disk. Nothing real is touched:
no launchers are read, no network is used, settings/manifest/logs go to temp.
"""

import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import sandbox                                   # noqa: E402
import agility                                   # noqa: E402
import engine as engine_mod                      # noqa: E402
import game_library as glib                      # noqa: E402
import pe_factory as pf                          # noqa: E402
import ui_kit as ui                              # noqa: E402
import updater                                   # noqa: E402
import dx12_upgrade_tool as T                    # noqa: E402
from agility import BACKUP_EXT, PATCH_EXT        # noqa: E402
from sdk_store import sha1_of                    # noqa: E402

TMP = tempfile.mkdtemp(prefix="vw_ui_")
results, informs = [], []
opened, upd_calls, upd_confirms = [], [], []     # self-update: pages, steps, dialogs


def check(label, cond, detail=""):
    results.append((label, bool(cond)))
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}"
          + (f"   ({detail})" if detail and not cond else ""))


# ── stage the library ────────────────────────────────────────────────────────
def stage(name, **kw):
    return sandbox.stage_game(os.path.join(TMP, "games", name), **kw)


G = {
    "Alpha": stage("Alpha", request=618, core=(618, 1)),              # update
    "Bravo": stage("Bravo", request=618, core=(721, 3)),              # broken
    "Charlie": stage("Charlie", request=611, core=(721, 3)),          # leftovers
    "Delta": stage("Delta", request=611, core=(611, 2)),              # windows
    "Echo": stage("Echo", request=619, sdk_rel=".", core=(619, 6)),   # current
    "Foxtrot": stage("Foxtrot", request=None, core=None),             # no sdk
    "Golf": stage("Golf", request=None, core=(719, 1)),               # unknown
    "Hotel": stage("Hotel", request=618, core=(618, 1)),              # anti-cheat
}
pf.make_core(G["Bravo"]["core"] + BACKUP_EXT, 719, 1)                 # poisoned
os.makedirs(os.path.join(G["Hotel"]["root"], "EasyAntiCheat"))
ORIG = {n: sha1_of(g["core"]) for n, g in G.items() if "core" in g}

# ── isolate the app from the real machine ───────────────────────────────────
store = sandbox.make_store(TMP)
store.refresh_versions = lambda timeout=12: list(sandbox.VERSIONS)
T.sdk_store.SdkStore = lambda: store
T.LOG_DIR = os.path.join(TMP, "logs")


class TempSettings(T.Settings):
    def __init__(self):
        super().__init__(os.path.join(TMP, "settings.json"))


T.Settings = TempSettings
glib.find_games = lambda on_progress=None: [
    glib.Game(n, g["root"], "Steam") for n, g in sorted(G.items())]
engine_mod.developer_mode_enabled = lambda: True
engine_mod.set_developer_mode = lambda on: (_ for _ in ()).throw(
    AssertionError("Developer Mode touched"))
engine_mod.running_images = lambda: (set(), set())
REAL_CONFIRM, REAL_INFORM = ui.confirm, ui.inform     # exercised for real in t8
ui.confirm = lambda *a, **k: True
ui.inform = lambda parent, title, message, **k: informs.append((title, message))

# The tool's own updater: GitHub is never asked, and nothing real is replaced.
FAKE_REL = updater.Release(
    "9.9.9", summary="A newer build, for the smoke test.",
    exe_url=f"{updater.DOWNLOAD_PREFIX}v9.9.9/{updater.ASSET_NAME}",
    exe_size=12_345_678, exe_sha256="0" * 64)
REAL_SWAP = updater.swap
updater.check = lambda current, **k: FAKE_REL
updater.cleanup = lambda exe, **k: False
updater.relaunch = lambda exe: upd_calls.append("relaunch")

app = T.App()
app.engine.manifest = engine_mod.Manifest(os.path.join(TMP, "manifest.json"))
app.engine.inbox = sandbox.INBOX
app.meta.resolve_appid = lambda name: None        # no artwork lookups
app.meta.save = lambda: None
app._open_url = opened.append                     # no browser
app._quit_after_update = lambda: upd_calls.append("quit")


def by_name(n):
    return next(e for e in app.entries.values() if e.name == n)


def state(n):
    return T.view_state(by_name(n))


def wait(pred, then, timeout_s=60, _t=[0]):
    def poll():
        if pred():
            then()
            return
        _t[0] += 100
        if _t[0] > timeout_s * 1000:
            check(f"TIMEOUT before {then.__name__}", False)
            finish()
            return
        app.after(100, poll)
    _t[0] = 0
    app.after(100, poll)


idle = lambda: not app.running and not app.scanning and bool(app.entries)


def t1():
    print("\n== scan + verdicts ==")
    want = {"Alpha": "update", "Bravo": "broken", "Charlie": "tidy",
            "Delta": "windows", "Echo": "current", "Foxtrot": "nosdk",
            "Golf": "unknown", "Hotel": "protected"}
    for n, st in want.items():
        check(f"{n} shows {st}", state(n) == st, state(n))
    check("only actionable games are ticked",
          {e.name for e in app.entries.values() if e.selected}
          == {"Alpha", "Bravo", "Charlie"})
    label = app.go_btn.cget("text")
    check("big button offers repair + upgrade for 3 games",
          "REPAIR" in label and "UPGRADE" in label and "3 GAMES" in label, label)
    check("restore is offered (leftovers exist)", app.restore_btn._on)

    print("\n== inspector renders for every game, both views ==")
    try:
        for e in list(app.entries.values()):
            app._focus(e.key)
            app.update_idletasks()
        app._toggle_view()
        app.update_idletasks()
        check("list rows == visible", len(app.grid_frame.winfo_children()) >= 8)
        app._toggle_view()
        app._focus(None)
        check("inspector + views render without error", True)
    except Exception:
        check("inspector + views render without error", False, traceback.format_exc())

    print("\n== filters / search ==")
    app._set_status("action")
    check("NEEDS ACTION = 4 (3 actionable + 1 verify)", len(app._visible()) == 4,
          str([e.name for e in app._visible()]))
    app._set_status("ok")
    check("HEALTHY = 3", {e.name for e in app._visible()} == {"Delta", "Echo", "Hotel"},
          str([e.name for e in app._visible()]))
    app._set_status("nosdk")
    check("NO SDK = 1", [e.name for e in app._visible()] == ["Foxtrot"])
    app._set_status("all")
    app._search.set("brav")
    app._search_apply()
    check("search narrows", [e.name for e in app._visible()] == ["Bravo"])
    app._search.set("")
    app._search_apply()

    print("\n== bulk run (Charlie unticked: WYSIWYG) ==")
    app._toggle_select(by_name("Charlie").key)
    check("button now says 2 games", "2 GAMES" in app.go_btn.cget("text"),
          app.go_btn.cget("text"))
    app.run_bulk()
    check("run started", app.running)
    wait(idle, t2)


def t2():
    check("Alpha updated to 1.618.5", agility.build_of(G["Alpha"]["core"]) == "1.618.5")
    check("Alpha original kept as backup",
          sha1_of(G["Alpha"]["core"] + BACKUP_EXT) == ORIG["Alpha"])
    check("Bravo repaired to SDK 618",
          agility.dll_export_line(G["Bravo"]["core"]) == 618)
    check("Bravo poisoned backup removed",
          not os.path.exists(G["Bravo"]["core"] + BACKUP_EXT))
    check("Charlie untouched (was unticked)",
          sha1_of(G["Charlie"]["core"]) == ORIG["Charlie"])
    check("Hotel untouched (anti-cheat)", sha1_of(G["Hotel"]["core"]) == ORIG["Hotel"])
    check("Golf untouched (unknown)", sha1_of(G["Golf"]["core"]) == ORIG["Golf"])
    check("cards flipped to up to date",
          state("Alpha") == "current" and state("Bravo") == "current",
          f"{state('Alpha')}/{state('Bravo')}")
    check("summary reports success", "2 done" in app._last_summary, app._last_summary)
    check("no failure dialog", informs == [], str(informs))

    print("\n== single game: clean up leftovers ==")
    app.run_entry(by_name("Charlie").key)
    wait(idle, t3)


def t3():
    check("Charlie now holds SDK 611",
          agility.dll_export_line(G["Charlie"]["core"]) == 611)
    check("Charlie shows Windows DX12", state("Charlie") == "windows", state("Charlie"))

    print("\n== single game: restore original ==")
    app.run_entry_reset(by_name("Alpha").key)
    wait(idle, t4)


def t4():
    check("Alpha back to the exact original", sha1_of(G["Alpha"]["core"]) == ORIG["Alpha"])
    check("Alpha backup consumed",
          not os.path.exists(G["Alpha"]["core"] + BACKUP_EXT))
    check("Alpha offers the update again", state("Alpha") == "update", state("Alpha"))

    print("\n== experimental force mode ==")
    app.settings["force_enabled"] = True
    app.settings["force_target"] = "stable"
    app._replan()
    app._render()
    app._refresh_all()
    check("Delta (unprotected, Windows-served) is now a force candidate",
          state("Delta") == "force", state("Delta"))
    check("Hotel (anti-cheat) is never a force candidate",
          not any(a.kind == "force" for a in by_name("Hotel").plan))
    check("Golf (no declaration) is never a force candidate",
          not any(a.kind == "force" for a in by_name("Golf").plan))
    app.run_entry(by_name("Delta").key)
    wait(idle, t5)


def t5():
    exe = G["Delta"]["exe"]
    check("Delta exe now declares 620",
          agility.read_exe_request(exe).declared == 620)
    check("Delta runtime is 1.620.2", agility.build_of(G["Delta"]["core"]) == "1.620.2")
    check("Delta sidecar written", os.path.exists(exe + PATCH_EXT))
    check("Delta shows FORCED", state("Delta") == "forced", state("Delta"))

    print("\n== restore originals (bulk) with force mode off ==")
    app.settings["force_enabled"] = False
    app._replan()
    app.run_restore_all()
    wait(idle, t6)


def t6():
    exe = G["Delta"]["exe"]
    check("Delta exe declares 611 again",
          agility.read_exe_request(exe).declared == 611)
    check("Delta runtime is the original", sha1_of(G["Delta"]["core"]) == ORIG["Delta"])
    check("Delta sidecar removed", not os.path.exists(exe + PATCH_EXT))
    check("Delta back to Windows DX12", state("Delta") == "windows", state("Delta"))
    check("Bravo stays valid after restore-all",
          agility.dll_export_line(G["Bravo"]["core"]) == 618)

    print("\n== anti-cheat override (per game, explicit) ==")
    app.run_entry(by_name("Hotel").key, include_protected=True)
    wait(idle, t7)


def t7():
    check("Hotel updated after explicit override",
          agility.build_of(G["Hotel"]["core"]) == "1.618.5")

    print("\n== invariant over the whole library ==")
    ok = True
    for e in app.entries.values():
        for s in e.ga.sites:
            if s.requested and s.requested > sandbox.INBOX and not s.forced:
                ok = ok and s.core is not None and s.core.line == s.requested
    check("every game that needs its bundled runtime has an exact match", ok)
    check("no game is left broken",
          all(e.ga.state != "broken" for e in app.entries.values()))
    left = [f for _dp, _dn, fn in os.walk(os.path.join(TMP, "games")) for f in fn
            if f.endswith(engine_mod.NEW_EXT)]
    check("no temp files left in any install", left == [], str(left))
    check("log file written", os.path.isdir(T.LOG_DIR) and os.listdir(T.LOG_DIR))
    t8()


def _walk(w):
    yield w
    for c in w.winfo_children():
        yield from _walk(c)


def _modal():
    return next((w for w in app.winfo_children() if isinstance(w, ui.Modal)), None)


def t8():
    print("\n== menus and dialogs build and behave ==")
    import tkinter as tk
    tk.Menu.tk_popup = lambda self, x, y, entry="": None     # don't block on a popup

    class Ev:
        x_root = y_root = 200
    try:
        for e in list(app.entries.values()):
            app._card_menu(Ev, e.key)
        app._open_menu()
        check("card + main menus build for every game", True)
    except Exception:
        check("card + main menus build for every game", False, traceback.format_exc())

    try:
        app._open_versions()
        app.update()
        tops = [w for w in app.winfo_children()
                if isinstance(w, tk.Toplevel) and not isinstance(w, ui.Modal)]
        lb = next((w for t in tops for w in _walk(t) if isinstance(w, tk.Listbox)), None)
        check("versions dialog lists every published build",
              lb is not None and lb.size() >= len(sandbox.VERSIONS),
              str(lb.size() if lb else None))
        for t in tops:
            t.destroy()
    except Exception:
        check("versions dialog lists every published build", False,
              traceback.format_exc())

    # The real themed dialogs (the workflows above run with them stubbed).
    def press(label):
        def go():
            m = _modal()
            if m is None:
                return
            btn = next((w for w in _walk(m) if isinstance(w, tk.Button)
                        and label in str(w.cget("text"))), None)
            if btn is not None:
                btn.invoke()
            else:
                m.finish(None)
        return go
    try:
        app.after(400, press("GO"))
        yes = REAL_CONFIRM(app, "Test", "A question.", ok="GO", detail="detail")
        app.after(400, press("CANCEL"))
        no = REAL_CONFIRM(app, "Test", "A question.", ok="GO")
        app.after(400, press("OK"))
        REAL_INFORM(app, "Test", "A statement.", detail="detail")
        check("real confirm / inform dialogs answer correctly",
              yes is True and no is False, f"{yes}/{no}")
    except Exception:
        check("real confirm / inform dialogs answer correctly", False,
              traceback.format_exc())

    # Settings is modal: schedule its dismissal, then open it.
    seen = {}

    def close_settings():
        m = _modal()
        seen["settings"] = m is not None
        if m is not None:
            m.finish(None)
    app.after(500, close_settings)
    try:
        app._open_settings()
        check("settings dialog opens and cancels cleanly", seen.get("settings"))
    except Exception:
        check("settings dialog opens and cancels cleanly", False, traceback.format_exc())

    print("\n== per-game FORCE… dialog (real modal, button invoked) ==")

    def press_force():
        m = _modal()
        seen["force"] = m is not None
        if m is None:
            return
        btn = next((w for w in _walk(m) if isinstance(w, tk.Button)
                    and "FORCE IT" in str(w.cget("text"))), None)
        seen["force_btn"] = btn is not None
        if btn is not None:
            btn.invoke()
        elif m.winfo_exists():
            m.finish(None)
    # back to the shipped default, which prefers the preview channel
    app.settings["force_target"] = T.Settings.DEFAULTS["force_target"]
    app.after(500, press_force)
    app._force_dialog(by_name("Echo").key)
    check("force dialog opened with its button", seen.get("force") and seen.get("force_btn"))
    wait(idle, t9)


def t9():
    exe = G["Echo"]["exe"]
    check("Echo forced to the preferred channel (preview 722)",
          agility.read_exe_request(exe).declared == 722,
          str(agility.read_exe_request(exe).declared))
    check("Echo shows FORCED", state("Echo") == "forced", state("Echo"))
    app.run_entry_reset(by_name("Echo").key)
    wait(idle, t10)


def t10():
    check("Echo restored after force",
          agility.read_exe_request(G["Echo"]["exe"]).declared == 619
          and sha1_of(G["Echo"]["core"]) == ORIG["Echo"])

    print("\n== scan a folder: finds an install no launcher lists, remembers it ==")
    extra = os.path.join(TMP, "extra")
    sandbox.stage_game(os.path.join(extra, "India"), request=618, core=(618, 1))
    app._begin_scan("folder", extra, "scanning…")
    wait(idle, t11)


def t11():
    names = {e.name: e for e in app.entries.values()}
    check("folder scan added the install", "India" in names
          and names["India"].launcher == "Scan", str(sorted(names)))
    check("existing entries kept", len(app.entries) == 9, str(len(app.entries)))
    check("it is remembered in settings",
          any(r.endswith("India") for r in app.settings["extra_roots"]),
          str(app.settings["extra_roots"]))
    app.scan_library()
    wait(idle, t12)


def t12():
    names = {e.name: e for e in app.entries.values()}
    check("remembered install survives a library rescan",
          "India" in names and names["India"].launcher == "Folder",
          str(sorted(names)))
    check("its update is offered", T.view_state(names["India"]) == "update")
    t13()


def _buttons(m):
    import tkinter as tk
    return [w for w in _walk(m) if isinstance(w, tk.Button)] if m is not None else []


def _button(m, label):
    return next((b for b in _buttons(m) if label in str(b.cget("text"))), None)


def t13():
    print("\n== the tool updating itself ==")
    label = str(app.update_btn.cget("text"))
    check("a newer version shows as a marker in the top bar",
          app.update_btn.winfo_manager() == "pack" and "9.9.9" in label, label)
    check("nothing was downloaded or replaced on its own", upd_calls == [],
          str(upd_calls))
    seen = {}

    def look():
        m = _modal()
        seen["labels"] = [str(b.cget("text")) for b in _buttons(m)]
        page = _button(m, "RELEASE PAGE")
        if page is not None:
            page.invoke()
        if m is not None:
            m.finish(None)
    app.after(500, look)
    app._update_dialog()                          # run from source: can't self-replace
    labels = seen.get("labels") or []
    check("from source the dialog offers the release page, not an install",
          any("RELEASE PAGE" in t for t in labels)
          and not any("DOWNLOAD" in t for t in labels), str(labels))
    check("the release page link is this project's",
          bool(opened) and opened[-1].startswith(updater.RELEASES_URL), str(opened))

    # Now as the frozen exe would see it, with only the network stubbed out.
    exe = os.path.join(TMP, "DX12_Global_Upgrade_Tool.exe")
    with open(exe, "wb") as f:
        f.write(b"MZ old")
    updater.install_target = lambda: (exe, "")

    def fake_download(rel, dest, get=None, progress=None, timeout=60):
        upd_calls.append("download")
        if progress:
            progress(rel.exe_size // 2, rel.exe_size)
        with open(dest, "wb") as f:
            f.write(b"MZ new")
        return dest
    updater.download = fake_download
    updater.swap = lambda new, old: (upd_calls.append("swap"), REAL_SWAP(new, old))[1]

    def press_install():
        m = _modal()
        btn = _button(m, "DOWNLOAD AND RESTART")
        seen["install"] = btn is not None
        if btn is not None:
            btn.invoke()
        elif m is not None:
            m.finish(None)
    app.after(500, press_install)
    app._update_dialog()
    check("as the exe the dialog offers DOWNLOAD AND RESTART", seen.get("install"))
    wait(lambda: "quit" in upd_calls, lambda: t14(exe))


def t14(exe):
    check("update = download, swap, restart, quit — in that order",
          upd_calls == ["download", "swap", "relaunch", "quit"], str(upd_calls))
    with open(exe, "rb") as f:
        new = f.read()
    with open(exe + updater.OLD_EXT, "rb") as f:
        old = f.read()
    check("the new copy is in place; the old one waits for the next start",
          new == b"MZ new" and old == b"MZ old"
          and not os.path.exists(exe + updater.UPDATE_EXT))

    print("\n== an update that fails verification ==")
    app._updating = False                         # the stubbed quit left us running
    app._paint_update_btn()
    app._refresh_actionbar()
    del upd_calls[:]

    def bad_download(rel, dest, **k):
        upd_calls.append("download")
        raise updater.UpdateError("the download does not match its published "
                                  "SHA-256 and was discarded")
    updater.download = bad_download
    ui.confirm = lambda parent, title, message, **k: (
        upd_confirms.append((title, k.get("detail"))), False)[1]
    offered = app.go_btn._on
    app._start_update(FAKE_REL, exe)
    app._execute(by_name("India").plan)
    check("games can't be changed while the tool replaces itself",
          offered and app._updating and not app.go_btn._on and not app.running,
          f"offered={offered} updating={app._updating} running={app.running}")
    wait(lambda: bool(upd_confirms), lambda: t15(exe))


def t15(exe):
    check("it is refused once, with the reason, and nothing is swapped",
          upd_calls == ["download"] and len(upd_confirms) == 1
          and "SHA-256" in str(upd_confirms[0][1]), f"{upd_calls} {upd_confirms}")
    with open(exe, "rb") as f:
        check("the installed copy is untouched", f.read() == b"MZ new")
    check("the tool carries on working afterwards",
          not app._updating and app.update_btn._on and not app.running)
    finish()


def finish():
    fails = [r for r in results if not r[1]]
    print(f"\nUI SMOKE: {len(results) - len(fails)}/{len(results)} passed"
          + (f"   FAILURES: {[f[0] for f in fails]}" if fails else "   — ALL PASS"))
    app.after(200, app.destroy)


app.after(400, lambda: wait(idle, t1))
app.after(240000, app.destroy)
try:
    app.mainloop()
except Exception:
    traceback.print_exc()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if results and all(r[1] for r in results) else 1)
