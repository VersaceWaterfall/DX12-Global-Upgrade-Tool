# DX12 Upgrade Tool v3

### By VERSACE WATERFALL

---

## The Short Version

Many DirectX 12 games ship their own copy of Microsoft's DirectX runtime (the
"Agility SDK") in the game folder. This tool reads every game you have
installed, works out exactly which runtime each one will really load, and:

- **updates** games to the newest build Microsoft has published for the SDK
  version that game uses,
- **repairs** games whose runtime doesn't match what they ask for (those games
  cannot start DirectX 12 at all),
- **cleans up** leftover files, and
- **restores** the developer's originals any time you like.

Open it. It has already scanned. Press the big button.

---

## Read This First — What Changed in v3, and Why

Versions 1 and 2 of this tool worked on a simple idea: copy the newest
`D3D12Core.dll` into every game. **That idea was wrong**, and v3 exists because
of it.

Here is the rule Windows actually follows (it is in Microsoft's D3D12
redistributable spec, and it was verified against the real Windows loader):

1. Every game's `.exe` declares the SDK version it was built for — say, **618**.
2. Windows has its own DirectX 12 built in — at the time of writing, **616**.
3. If the game asks for **616 or older**, Windows uses *its own* runtime and
   **never even opens** the copy in the game folder.
4. If the game asks for something **newer**, Windows loads the copy in the game
   folder — but only if that copy's version matches the game's request
   **exactly**. Anything else and DirectX 12 refuses to start
   (error `0x887E0003`).

So the old "upgrade" did one of two things to every game:

| The game asks for | What the old swap did |
|---|---|
| Same as or older than Windows' version | **Nothing.** Windows ignored the file. |
| Newer than Windows' version | **Broke it.** The game could no longer start. |

That is why older games seemed fine and newer releases stopped launching. If
that happened to you: open v3, and those games show **REPAIR NEEDED**. One
click puts a matching runtime back.

What v3 does instead is the one swap Windows accepts as-is: a newer **build**
of the **same SDK version** (for example 1.618.1 → 1.618.5 — both are
"SDK 618"). Those are Microsoft's servicing releases: real fixes, zero risk of
a version mismatch.

---

## How to Use It

**1. Double-click the exe.** It asks Windows for administrator rights (it
needs them to write into game folders), reads your launchers — Steam, Epic,
GOG, Ubisoft, EA, Battle.net, Riot, Xbox — and judges every game. This takes a
second or two. There is nothing to fetch first and nothing to configure.

**2. Look at the wall.** Every game is a card with a coloured strip:

| Strip | Meaning |
|---|---|
| **REPAIR NEEDED** (red) | The runtime in the game folder doesn't match what the game asks for. It can't start DirectX 12 until repaired. |
| **UPDATE → 1.618.5** (amber) | Microsoft has a newer build of the SDK version this game uses. Safe drop-in. |
| **LEFTOVER FILES** (amber) | Windows runs this game on its own runtime; the copy in the folder is a harmless leftover from an older version of this tool. |
| **UP TO DATE** (green) | Exact match, newest build. |
| **WINDOWS DX12 · 616** (blue) | Runs on Windows' built-in runtime. Windows Update keeps it current; nothing for this tool to do. |
| **VERIFY IN LAUNCHER** (white) | The game picks its runtime while running, so it can't be judged from disk. Verify its files in its launcher. |
| **PROTECTED** (steel) | Anti-cheat detected. Left alone on purpose. |
| **NO DX12 SDK** (dim) | Doesn't bundle a runtime at all. |

**3. Press the big button.** Everything that can safely be improved is already
ticked. The button says what it will do — `REPAIR & UPGRADE · 5 GAMES` — and
asks once before doing it. Untick a card's corner box to leave that game out.
What you see ticked is exactly what runs; nothing hidden by a filter is ever
included.

**4. That's it.** Cards flip to green as they finish.

### Looking closer

Click any game. The panel on the right explains, in plain language, what that
game asks for, what's in its folder, what Windows has, and what the tool
intends to do — plus buttons for just that game: update, repair, restore, open
its folder, launch it, or verify it in Steam. Right-click a card for the same
actions.

### Undo

**RESTORE ORIGINALS** returns games to the developer's files. Per game, it's
**RESTORE ORIGINAL** in the right-hand panel. The tool keeps each original as a
`.vw_backup` next to the file it replaced — but only if that file really was an
original, and it only ever restores a backup Windows would accept.

### The rest of the menu

- **Rescan library** (F5) — read the launchers again.
- **Scan a folder… / Deep scan all drives…** — find installs no launcher knows
  about. Anything found is remembered for next time.
- **SDK versions & library…** — every build Microsoft has published, which ones
  you already have, download or import more.
- **Settings…** — experimental force mode, display scale, the update check,
  Developer Mode.
- **Check for updates** — ask now whether a newer version of this tool is out.
- **LOG** (bottom bar) — everything the tool did, also saved to a file.

### Keeping the tool itself up to date

When it starts, the tool asks GitHub whether a newer version has been
published. If there is one, an **UPDATE** marker appears next to MENU — no
pop-up, and nothing is downloaded. Click it and you get the choice:

- **DOWNLOAD AND RESTART** fetches the new exe from this project's GitHub
  releases, checks it against the SHA-256 published with the release, puts it
  in place of the copy you are running and reopens the tool. Your settings,
  SDK library and backups are not touched. If the download fails the check it
  is discarded, and the copy you have carries on working.
- **RELEASE PAGE** opens the download page so you can do it by hand.

It never installs anything by itself. The start-up check is one small request
to GitHub, and Settings has a switch to turn it off.

(Version 3.0.0 has no update check. If that is what you have, download the
newest version once by hand; from then on the tool will tell you.)

---

## Experimental: Force Mode

The safe mode can never move a game to a *different* SDK version, because
Windows would reject it. Force mode can — by doing the one extra thing that
makes it legitimate: it installs the runtime you choose **and re-declares the
SDK version inside the game's executable to match**. The game then genuinely
runs on a newer DirectX 12 than it shipped with. This is the only way that can
work, and it is what versions 1 and 2 claimed to do but never did.

It is off by default, and it is experimental:

- It modifies the game's `.exe` (four bytes; recorded, and undone by Restore or
  by Steam's "verify files").
- It is **refused** for games with anti-cheat, and for executables protected by
  DRM / anti-tamper, because those would stop launching.
- Forcing a *preview* build needs Windows Developer Mode; the tool switches it
  on when it needs to and says so in the log.

Turn it on for everything in **Settings**, or use **FORCE…** on a single game.
If a forced game misbehaves: Restore, and it is exactly as it was.

---

## FAQ

**I used an older version and a game won't start.**
Open v3. It will be marked REPAIR NEEDED; press the button. If the card says
VERIFY IN LAUNCHER instead, use *Verify integrity of game files* in Steam — the
panel has a button for it.

**Most of my games say WINDOWS DX12. Is the tool doing nothing for them?**
Correct, and that's the honest answer: Windows already runs those games on its
own, newer runtime. Nothing in the game folder is used, so there is nothing to
upgrade — unless you force it.

**Will this break my games?**
Safe mode cannot create a version mismatch: every change is checked against
the same rule Windows applies, before and after writing. Each file is replaced
atomically, the original is kept, and if a result ever failed the check it is
rolled back automatically. Force mode is a different matter and is labelled
experimental for a reason.

**What are "leftover files"?**
Runtime files an older version of this tool put in a game that Windows serves
itself. They do nothing, good or bad. Cleaning them puts a correct build back.

**Why is a game "protected"?**
It ships an anti-cheat (Easy Anti-Cheat, BattlEye, EA anticheat, …). Those
verify game files, and a changed file — even a correct one — can get the launch
blocked. The tool only touches such a game to repair it, or if you explicitly
override it for that one game.

**Does it need the internet?**
Only to download a build it doesn't have yet (about 5 MB) and to look for a
newer version of the tool. Detection, repair from backups, and anything
already in your library work offline.

**Does the tool update itself?**
It tells you when a newer version is out, and installs it if you click — never
on its own. See "Keeping the tool itself up to date" above.

**Developer Mode is on and I didn't turn it on.**
Version 2.3+ of this tool enabled it automatically. Only preview SDK builds
need it. If you don't force preview builds, switch it off in Settings.

---

## For Technical Users

### Layout

Pure Python standard library, tkinter UI, single-file exe via PyInstaller. No
`requests`, no Pillow.

| File | Role |
|---|---|
| `dx12_upgrade_tool.py` | the window |
| `ui_kit.py` | theme, DPI scaling, buttons, dialogs |
| `agility.py` | PE parsing + the loader model: request, bundled runtime, verdict |
| `engine.py` | planning and every write, under one invariant |
| `sdk_store.py` | SDK library: NuGet index, HTTP-range zip fetch, validation |
| `updater.py` | the tool's own update: check, verified download, swap, restart |
| `game_library.py` | launcher discovery, icons |
| `cover_art.py` | cover art (GDI+), game/software classification |
| `tests/` | 114 unit tests + an end-to-end UI drive, all against synthetic PE files |

### The loader contract, measured

Using `ID3D12SDKConfiguration::SetSDKVersion` — the API that configures the
loader exactly as a game's exports would — against real builds, on a machine
whose inbox runtime is 616:

| Declared | DLL in path | `D3D12CreateDevice` | Runtime loaded |
|---|---|---|---|
| 618 | 1.618.x | `S_OK` | bundled |
| 619 | 1.619.x | `S_OK` | bundled |
| 722 | 1.722.1-preview (Dev Mode on) | `S_OK` | bundled |
| **618** | **1.721.3-preview** | **`0x887E0003`** | **none** |
| 619 | 1.618.x | `0x887E0003` | none |
| 617 | 1.721.3-preview | `0x887E0003` | none |
| 616 | 1.721.3-preview | `S_OK` | inbox |
| 611 | 1.721.3-preview | `S_OK` | inbox |

`D3D12Core.dll` exports its own `D3D12SDKVersion`; that is the number compared.
The tool reads it, and the executable's, straight from the PE export tables.

### The invariant

After any operation, the `D3D12Core.dll` a game will load declares exactly the
SDK version its executable declares. Every write path enforces it, every
successful change is re-scanned from disk, and a result that fails is undone.

### Fetching

A NuGet package is a 35–100 MB zip with three architectures, headers and PDBs.
The tool reads the zip's central directory from the last 64 KB via an HTTP
Range request, then range-fetches only the runtime DLLs it needs — about 5 MB,
94% less. Each file is CRC-checked, its exported SDK version is compared with
the package's, its CPU type with the requested one, and its Authenticode
signature verified (`WinVerifyTrust`) before it is admitted to the library at
`%LOCALAPPDATA%\VersaceWaterfall\sdk\<version>\<arch>\`.

x64, ARM64 and x86 runtimes are handled separately; a game's ARM64 folder gets
an ARM64 build.

### Backups and the manifest

A `.vw_backup` is made only of a file that has the right SDK version and CPU
type and was not written by this tool (the manifest at
`%LOCALAPPDATA%\VersaceWaterfall\dx12_manifest.json` records SHA-1s of what was).
A backup is restored only if the loader would accept it; otherwise it is a
stale leftover and is deleted. Writes go to a temp file and are moved into
place, so a crash can't leave a torn DLL.

### Protection detection

Anti-cheat by marker files and folders; DRM / anti-tamper by executable section
names that compilers don't produce. Protected executables often keep their
`D3D12SDKPath` string encrypted on disk — the tool recognises unreadable paths
and locates the bundled runtime by position instead.

### Display scaling

Everything, fonts included, is sized in pixels through one scale factor (Tk
point sizes get DPI-scaled twice, which is what broke 225%+ displays). The
factor follows Windows, is capped by what the screen can hold, and can be
overridden in Settings or with the `VW_SCALE` environment variable. One
scrolling surface: the game grid.

### Self-update

`updater.py` reads `releases/latest` from the GitHub API. That API allows a
network address only 60 anonymous requests an hour — shared by everyone behind
a VPN or campus connection — so when it will not answer, the tool reads the
same thing from where github.com's own "latest release" link redirects.

The source is pinned in code — one repository, one asset name, HTTPS, and an
asset address that must be exactly that repository's. Nothing in the
environment, the settings file or the command line can redirect it.

The exe is downloaded beside the running one and must match the SHA-256 GitHub
publishes for it (the API's digest and the `.sha256` file the release workflow
attaches; when both exist they must agree). That proves the file arrived as
published. It does not prove who published it — the exe is not code-signed —
which is why an update is always a click and never automatic.

Windows won't overwrite a running exe but will rename one. So the running copy
becomes `<exe>.vw_old`, the new one is renamed into place and started as an
independent process, and the next start deletes the old copy. If the second
rename fails, the first is undone.

### Build

```
BUILD.bat
```

or

```
pyinstaller --onefile --noconsole --uac-admin --name "DX12_Global_Upgrade_Tool" --icon=medusa.ico --add-data "medusa.ico;." --add-data "README.txt;." dx12_upgrade_tool.py
```

### Tests

```
python -m unittest discover tests      (114 tests, no network, no real games)
python tests/ui_smoke.py               (drives the real window in a sandbox)
python agility.py                      (read-only report on your real library)
```

---

*DX12 Upgrade Tool v3 — by VERSACE WATERFALL*

*Your games deserved the truth. Now they have it.*
