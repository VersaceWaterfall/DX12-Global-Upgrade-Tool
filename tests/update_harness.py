"""
Proof that the self-update mechanism works in a real frozen build.

Unit tests cannot rename a *running* one-file exe or start its replacement,
and that is exactly where a self-updater breaks (see the RELAUNCH note in
updater.py). So CI freezes this script the same way as the app and runs it:

    pyinstaller --onefile --noconsole --uac-admin --paths . tests/update_harness.py
    dist\\update_harness.exe      ->  writes update_harness.exe.result.json

First life:   copy myself (the stand-in for a downloaded build), swap it into
              my own place with updater.swap(), start it with
              updater.relaunch(), exit.
Second life:  wait until the first life's unpack folder is gone, then start
              Tk (which is what dies if the old folder is still referenced),
              let updater.cleanup() delete the old copy, and write the result.

It uses the same updater functions the app does and nothing else — no
network, no game folders, no settings.
"""

import json
import os
import shutil
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import updater                                   # noqa: E402

EXE = os.path.abspath(sys.executable)
MARKER = EXE + ".first_life.json"
RESULT = EXE + ".result.json"
HOME = getattr(sys, "_MEIPASS", "")


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def first_life():
    new = EXE + updater.UPDATE_EXT
    shutil.copyfile(EXE, new)
    write(MARKER, {"home": HOME, "pid": os.getpid()})
    old = updater.swap(new, EXE)
    assert os.path.exists(old) and os.path.exists(EXE), "swap left a hole"
    updater.relaunch(EXE)


def second_life():
    with open(MARKER, encoding="utf-8") as f:
        first = json.load(f)
    out = {"ok": False, "first_home": first["home"], "second_home": HOME}
    try:
        # the first life's bootloader deletes its unpack folder as it exits
        deadline = time.time() + 30
        while os.path.isdir(first["home"]) and time.time() < deadline:
            time.sleep(0.25)
        out["first_home_gone"] = not os.path.isdir(first["home"])
        out["own_home"] = bool(HOME) and os.path.normcase(HOME) != os.path.normcase(
            first["home"]) and os.path.isdir(HOME)

        import tkinter as tk                     # needs this copy's own Tcl/Tk files
        root = tk.Tk()
        root.withdraw()
        root.update()
        out["tk"] = str(root.tk.call("info", "patchlevel"))
        root.destroy()

        out["was_updated"] = updater.cleanup(EXE)
        out["leftovers"] = [os.path.basename(p) for p in updater.leftovers(EXE)]
        out["ok"] = bool(out["first_home_gone"] and out["own_home"] and out["tk"]
                         and out["was_updated"] and not out["leftovers"])
    except Exception:
        out["error"] = traceback.format_exc()
    write(RESULT, out)


def main():
    if not getattr(sys, "frozen", False):
        sys.exit("freeze this script first — see the docstring")
    try:
        if os.path.exists(MARKER):
            second_life()
        else:
            first_life()
    except Exception:
        write(RESULT, {"ok": False, "error": traceback.format_exc()})


if __name__ == "__main__":
    main()
