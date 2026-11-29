<p align="center">
  <img src="docs/banner.png" alt="DX12 Upgrade Tool, by VERSACE WATERFALL" width="100%">
</p>

<p align="center">
  <b>See which DirectX 12 runtime every game on your PC really loads —<br>
  then update, repair or restore it with one button.</b>
</p>

<p align="center">
  <a href="https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/releases/latest"><img src="https://img.shields.io/github/v/release/VersaceWaterfall/DX12-Global-Upgrade-Tool?style=flat-square&label=release&color=EE0000&labelColor=0C0610" alt="Latest release"></a>
  <a href="https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/VersaceWaterfall/DX12-Global-Upgrade-Tool/ci.yml?branch=main&style=flat-square&label=tests%20%2B%20build&labelColor=0C0610" alt="Tests and build"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-EE0000?style=flat-square&labelColor=0C0610" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/dependencies-none-EE0000?style=flat-square&labelColor=0C0610" alt="No dependencies">
  <a href="https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/releases"><img src="https://img.shields.io/github/downloads/VersaceWaterfall/DX12-Global-Upgrade-Tool/total?style=flat-square&color=EE0000&labelColor=0C0610" alt="Downloads"></a>
</p>

<p align="center">
  <a href="https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/releases/latest/download/DX12_Global_Upgrade_Tool.exe"><img src="https://img.shields.io/badge/DOWNLOAD%20FOR%20WINDOWS-EE0000?style=for-the-badge" alt="Download DX12_Global_Upgrade_Tool.exe" height="42"></a>
  <br>
  <sub><a href="https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/releases/latest">Release notes and checksum</a> · Windows 10 / 11 · one file, nothing to install</sub>
</p>

<p align="center">
  <img src="docs/screenshots/hero.png" alt="DX12 Upgrade Tool showing a game library with a status on every card" width="100%">
</p>

<p align="center"><sub>Screenshots use a staged demo library. The states shown are illustrative and say nothing about the real games.</sub></p>

---

## What it does

Many DirectX 12 games ship their own copy of Microsoft's DirectX runtime (the
*Agility SDK*) inside the game folder. This tool reads every game you have
installed, works out which runtime each one will really load, and:

- **Updates** a game to the newest build Microsoft has published for the SDK
  version that game uses.
- **Repairs** a game whose runtime doesn't match what it asks for. Those games
  cannot start DirectX 12 at all.
- **Cleans up** leftover runtime files that aren't doing anything.
- **Restores** the developer's original files whenever you like.

Open it and it has already scanned. Press the big button.

## The rule most "DLL swap" guides get wrong

Dropping the newest `D3D12Core.dll` into a game folder does **not** upgrade the
game. This is what Windows actually does, per Microsoft's
[D3D12 redistributable spec](https://microsoft.github.io/DirectX-Specs/d3d/D3D12Redistributable.html)
and confirmed against the real loader:

1. Each game's `.exe` declares the SDK version it was built for, for example **618**.
2. Windows has its own DirectX 12 built in. At the time of writing that is **616**.
3. If the game asks for **616 or older**, Windows uses its own runtime and never
   opens the copy in the game folder.
4. If the game asks for something **newer**, Windows loads the copy in the game
   folder, and only if its version matches the request **exactly**. Otherwise
   DirectX 12 refuses to start with error `0x887E0003`.

| The game asks for | What swapping in "the newest DLL" does |
|---|---|
| The same as, or older than, Windows' version | Nothing. Windows ignores the file. |
| Newer than Windows' version | Breaks it. The game can no longer start. |

So this tool makes the one swap Windows accepts as-is: a newer **build** of the
**same SDK version**, such as 1.618.1 → 1.618.5. Those are Microsoft's servicing
releases.

## Quick start

1. **Download** `DX12_Global_Upgrade_Tool.exe` from the
   [latest release](https://github.com/VersaceWaterfall/DX12-Global-Upgrade-Tool/releases/latest)
   and double-click it. It asks for administrator rights because it writes into
   game folders.
2. **Look at the wall.** It reads Steam, Epic, GOG, Ubisoft, EA, Battle.net,
   Riot and Xbox, and puts a status on every game.
3. **Press the big button.** Everything safe is already ticked. It tells you
   what it will do and asks once.

Click any game to see, in plain language, what it asks for, what is in its
folder, what Windows has, and what the tool intends to do.

> **Windows SmartScreen** may warn that the app is unrecognised, because the exe
> is not code-signed. Each release is built from the tagged source by GitHub
> Actions and ships with a SHA-256 checksum you can compare.

## Reading the wall

| Status | Meaning |
|---|---|
| 🟥 **REPAIR NEEDED** | The runtime in the game folder doesn't match what the game asks for. It can't start DirectX 12 until repaired. |
| 🟧 **UPDATE → 1.618.5** | Microsoft has a newer build of the SDK version this game uses. Safe drop-in. |
| 🟧 **LEFTOVER FILES** | Windows runs this game on its own runtime; the copy in the folder is a harmless leftover. |
| 🟩 **UP TO DATE** | Exact match, newest build. |
| 🟦 **WINDOWS DX12** | Runs on Windows' built-in runtime. Windows Update keeps it current. |
| ⬜ **VERIFY IN LAUNCHER** | The game picks its runtime while running, so it can't be judged from disk. |
| 🛡️ **PROTECTED** | Anti-cheat detected. Left alone on purpose. |
| ⬛ **NO DX12 SDK** | Doesn't bundle a runtime at all. |

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/overview.png" alt="The legend panel explaining each status"></td>
    <td width="50%"><img src="docs/screenshots/list.png" alt="The compact list view with one game selected"></td>
  </tr>
  <tr>
    <td align="center"><sub>Nothing selected: the panel explains every status.</sub></td>
    <td align="center"><sub>List view, with one game's details.</sub></td>
  </tr>
</table>

## Undo

**RESTORE ORIGINALS** returns games to the developer's files. The tool keeps
each original as a `.vw_backup` beside the file it replaced, but only if that
file really was an original, and it only ever restores a backup Windows would
accept.

## Staying up to date

When it starts, the tool asks GitHub whether a newer version is out. If there
is one, an **UPDATE** marker appears next to MENU. There is no pop-up, and
nothing is downloaded until you click it.

**DOWNLOAD AND RESTART** then fetches the new exe from this repository's
releases, checks it against the SHA-256 published with the release, swaps it in
for the copy you are running and reopens the tool. Your settings, SDK library
and backups are not touched. A download that fails the check is discarded, and
the copy you have carries on working.

It never installs anything by itself, and Settings has a switch that turns the
start-up check off.

> Version 3.0.0 has no update check. If that is what you have, download the
> newest version once by hand; from then on the tool tells you.

## Safety

- **One invariant.** After any operation, the runtime a game will load declares
  exactly the SDK version its executable declares. Every change is re-read from
  disk afterwards, and a result that fails the check is undone automatically.
- **Verified downloads.** Builds come straight from Microsoft's NuGet package.
  Each file is checked four ways before it is used: zip CRC, CPU type, its own
  declared SDK version, and its Authenticode signature.
- **Small downloads.** Only the DLLs a game needs are fetched, using HTTP range
  requests: about 5 MB instead of a 35–100 MB package.
- **Anti-cheat is respected.** Games with Easy Anti-Cheat, BattlEye and similar
  are only ever repaired, never updated, unless you override it for that one game.
- **Atomic writes.** Files are written to a temporary name and moved into
  place, so an interruption can't leave a half-written DLL.
- **Running games are skipped**, not half-modified.

## Experimental: force mode

Safe mode can never move a game to a *different* SDK version, because Windows
would reject it. Force mode can. It installs the runtime you choose **and
re-declares the SDK version inside the game's executable to match**, so the
game really does run on a newer DirectX 12 than it shipped with.

It is off by default:

- It changes four bytes of the game's `.exe`. The change is recorded and is
  undone by Restore, or by your launcher's "verify files".
- It is refused for games with anti-cheat and for executables protected by
  DRM or anti-tamper, because those would stop launching.
- Forcing a *preview* build needs Windows Developer Mode. The tool switches it
  on when required and says so in the log.

## FAQ

<details>
<summary><b>A game stopped launching after I swapped DLLs by hand, or with an old version of this tool.</b></summary>

Open the tool. The game will be marked **REPAIR NEEDED**; press the button and a
matching runtime is put back. If it says **VERIFY IN LAUNCHER** instead, use
your launcher's "verify integrity of game files".
</details>

<details>
<summary><b>Most of my games say WINDOWS DX12. Is the tool doing nothing for them?</b></summary>

Correct. Windows already runs those games on its own, newer runtime, and
nothing in the game folder is used. There is nothing to upgrade unless you
force it.
</details>

<details>
<summary><b>Will this break my games?</b></summary>

Safe mode cannot create a version mismatch: every change is checked against
the same rule Windows applies, before and after writing, and the original is
kept. Force mode is labelled experimental for a reason.
</details>

<details>
<summary><b>Does it need the internet?</b></summary>

Only to download a build it doesn't have yet, and to look for a newer version
of the tool. Detection, repair from backups, and anything already in the local
library work offline.
</details>

<details>
<summary><b>Does the tool update itself?</b></summary>

It tells you when a newer version is out, and installs it if you click. It
never does so on its own: the exe is not code-signed, so a checksum can prove
the download arrived as published here but not more than that. See
<a href="#staying-up-to-date">Staying up to date</a>.
</details>

<details>
<summary><b>Why does it need administrator rights?</b></summary>

Game folders under <code>Program Files</code> and most launcher libraries
can't be written to without them.
</details>

## For developers

Pure Python standard library with a tkinter interface. No third-party packages.

| File | Role |
|---|---|
| `dx12_upgrade_tool.py` | The window |
| `ui_kit.py` | Theme, DPI scaling, buttons, dialogs |
| `agility.py` | PE parsing and the loader model: request, bundled runtime, verdict |
| `engine.py` | Planning and every write, under the invariant above |
| `sdk_store.py` | SDK library: NuGet index, HTTP-range zip fetch, validation |
| `updater.py` | The tool's own update: check, verified download, swap, restart |
| `game_library.py` | Launcher discovery and icons |
| `cover_art.py` | Cover art and game/software classification |
| `tests/` | Unit tests and an end-to-end drive of the real window |

```
python dx12_upgrade_tool.py            run from source
python -m unittest discover tests      114 unit tests, no network, no real games
python tests/ui_smoke.py               drives the real window in a sandbox
python agility.py                      read-only report on your own library
BUILD.bat                              one-file exe in dist\
```

<details>
<summary><b>The loader contract, measured</b></summary>

Using <code>ID3D12SDKConfiguration::SetSDKVersion</code>, the API that
configures the loader exactly as a game's exports would, on a machine whose
built-in runtime is 616:

| Declared | DLL in path | `D3D12CreateDevice` | Runtime loaded |
|---|---|---|---|
| 618 | 1.618.x | `S_OK` | bundled |
| 619 | 1.619.x | `S_OK` | bundled |
| 722 | 1.722.1-preview, Developer Mode on | `S_OK` | bundled |
| **618** | **1.721.3-preview** | **`0x887E0003`** | **none** |
| 619 | 1.618.x | `0x887E0003` | none |
| 617 | 1.721.3-preview | `0x887E0003` | none |
| 616 | 1.721.3-preview | `S_OK` | built-in |
| 611 | 1.721.3-preview | `S_OK` | built-in |

`D3D12Core.dll` exports its own `D3D12SDKVersion`, and that is the number
compared. The tool reads it, and the executable's, straight from the PE export
tables.
</details>

A longer plain-text manual ships inside the exe as [`README.txt`](README.txt).
[`CLAUDE.md`](CLAUDE.md) is the architecture guide.

---

<p align="center">
  <sub>
    By <b>VERSACE WATERFALL</b>. Not affiliated with Microsoft, Valve or any game publisher.<br>
    Game names and cover art in the screenshots belong to their owners and appear only as demo data.
  </sub>
</p>
