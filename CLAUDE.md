# CLAUDE.md — DX12 Upgrade Tool v3

Orientation file for AI assistants. Read this instead of the ~6,400 lines of
source; open a source file only for the region you need to change.

---

## What this app is

A Windows desktop tool (tkinter) that manages the **DirectX 12 Agility SDK**
runtime bundled inside installed games: safe updates, repair of mismatched
runtimes, cleanup, restore, and an experimental cross-version "force".

Branding is "VERSACE WATERFALL": near-black background, blood red / amber,
Courier New, glitch title, CRT-treated cover art. Keep that identity. The
*layout* was deliberately rebuilt in v3 to be content-first and simple (owner
request) — do not grow the chrome back.

## THE RULE everything is built on

v1/v2 assumed "copy the newest `D3D12Core.dll` into every game" upgrades them.
**It doesn't.** Microsoft's D3D12 redistributable spec, verified on a live
machine with `ID3D12SDKConfiguration::SetSDKVersion`:

- A game's `.exe` exports `D3D12SDKVersion` (UINT) and `D3D12SDKPath` (char*).
- **requested ≤ inbox** (Windows' own `System32\D3D12Core.dll`, 616 on the dev
  box) → Windows uses the inbox runtime. The bundled copy is never opened.
  Swapping it does nothing.
- **requested > inbox** → the bundled `D3D12Core.dll` is loaded and *its*
  exported `D3D12SDKVersion` must equal the request **exactly**, else
  `D3D12CreateDevice` fails with `0x887E0003` (D3D12_ERROR_INVALID_REDIST) and
  the game cannot start.

So the old swap was a no-op for old games and fatal for new ones (that was the
"games won't open on Steam" bug). The only swap the loader accepts is a newer
**build of the same SDK version** (1.618.1 → 1.618.5: both declare 618).
Crossing versions requires changing the exe's declaration too ("force").

Measured table lives in README.txt ("The loader contract, measured"). If you
ever doubt it, re-run that experiment before changing engine behaviour.

## Layout

| File | ~Lines | Role |
|---|---|---|
| `dx12_upgrade_tool.py` | 2,320 | The window (class `App`). UI only. |
| `ui_kit.py` | 280 | Palette, `Scale`, `font()`, buttons, themed dialogs |
| `agility.py` | 760 | PE reader, loader model, verdicts, plain-language text |
| `engine.py` | 620 | Manifest, planning, every write path |
| `sdk_store.py` | 520 | SDK library, NuGet index, HTTP-range zip fetch, validation |
| `updater.py` | 330 | The tool updating itself: check, verified download, swap, relaunch |
| `game_library.py` | 990 | Launcher discovery, icons, PE machine, file version |
| `cover_art.py` | 510 | Covers via GDI+, game/software classification |
| `tests/` | 1,900 | unittest suites + `ui_smoke.py` + `update_harness.py` + `pe_factory.py` |
| `legacy/` | — | The v2 UI, kept for reference only. Not imported, not built. |

**Hard constraint: standard library only.** No `requests`, Pillow, `vdf`.
Single dependency-free `.exe`.

No Tk in `agility` / `engine` / `sdk_store` / `updater` / `game_library` /
`cover_art`.

---

## agility.py — read-only analysis

- `PEFile` — lazy PE parser (PE32 + PE32+). Never raises; `ok=False` instead.
- `read_exe_request(path)` → `ExeRequest(declared, version_offset, sdk_path,
  packed, …)` or None. `declared` outside 1..9999 → treated as unreadable.
  `sdk_path` is validated (short, printable, relative); protected exes keep it
  encrypted on disk, which reads as noise → `None`.
- `dll_export_line(path)` — the DLL's own exported `D3D12SDKVersion` (what the
  loader compares). `build_of(path)` — `"1.618.5"` from the version resource.
- `analyze_install(root)` → `GameAnalysis(sites, anticheat, exes)`. **One**
  `os.walk` per install collects exes, runtime DLLs, `.vw_backup`s and
  anti-cheat markers. A `Site` = one bundled-SDK folder + the exes whose
  `D3D12SDKPath` resolves to it. Unreadable path → `_guess_sdk_dir`.
- `evaluate(site, inbox, versions)` sets `state` / `target` / `flags`:

| state | meaning |
|---|---|
| `broken` | requested > inbox and bundled line ≠ requested (or missing / wrong CPU) |
| `update` | matches; a newer build of the same line is published |
| `tidy` | requested ≤ inbox but bundled copy isn't the game's line (harmless leftover) |
| `forced` | exe re-declared by this tool and runtime matches |
| `unknown` | no exe declares anything and the bundled copy is a preview (≥700) |
| `current` | matches, newest build |
| `windows` | requested ≤ inbox, bundled copy fine or absent |
| `nosdk` | nothing bundled |

- Game state = worst state among *referenced* sites (orphan copies only count
  when nothing references any site).
- `describe(site, inbox)` → (headline, explanation) shown in the inspector.
- `RUNTIME_FILES` = D3D12Core.dll, d3d12SDKLayers.dll,
  D3D12StateObjectCompiler.dll. **Nothing else is ever touched.**
- Version helpers: `line_of("1.618.5") == 618`, `latest_in_line`,
  `latest_of_channel`, `is_preview` (suffix or line ≥ 700), `semver_key`
  (pre-release sorts below its release).

## engine.py — the only code that writes into game folders

**Invariant:** after any operation, the `D3D12Core.dll` a game will load
declares exactly what its executable declares.

- `scan(root)` = analyze + evaluate. `plan_auto(ga)` → repair / update / tidy
  actions (anti-cheat installs: repair only, unless `include_protected`).
  `plan_reset(ga)`. `plan_force(ga, version)` → (actions, {site: blockers}).
- `execute(actions, on_event)` — sequential, emits start/action/download/
  file/result/finish events, saves the manifest.
- `_put()` backup rule: back up the current file **only if** it has the game's
  SDK line, the right CPU type, and is not recorded in the manifest as written
  by this tool. An existing backup that fails the same test is deleted
  ("poisoned" backups from v1/v2 were real — see git history of this file).
- `_replace()` — copy to `<dest>.vw_new`, `os.replace`. Never a torn DLL.
- `_factory(site)` — exact originals when every file has a valid backup, else
  a consistent `latest_in_line(requested)` set and all old backups removed.
- `_force()` — install version V, then write `line_of(V)` over the exe's
  exported UINT (4 bytes at `version_offset`), sidecar `<exe>.vw_patch` with
  `{offset, original, patched}`, mtime preserved. Refused (`force_blockers`)
  for: anti-cheat, packed/DRM exes, no readable declaration, V ≤ inbox,
  conflicting exes. A failed force is rolled back in `_run`.
- `_run()` safety net: every successful action re-scans the site from disk; if
  it would be `broken`, it is put back and reported as failed.
- Running game → skipped (`running_images()`), not attempted.
- Preview builds: `_install` silently enables Windows Developer Mode when
  needed and logs it (owner policy: no banners, no prompts). Fails clearly if
  not elevated.
- `Manifest` v2 at `%LOCALAPPDATA%\VersaceWaterfall\dx12_manifest.json`
  (`files`, `exes`); v1 files are migrated on load.

## sdk_store.py

- Library: `%LOCALAPPDATA%\VersaceWaterfall\sdk\<version>\<arch>\` (x64 /
  arm64 / win32). The v2.5 flat layout is migrated on first touch.
- `ensure(version, arch, progress)` — `RemoteZip` reads the nupkg's central
  directory from the last 64 KB via HTTP Range, then range-fetches only the
  runtime DLLs (~5 MB instead of 35–100 MB). Server ignoring Range (HTTP 200)
  → transparent full-download fallback.
- Admission checks: zip CRC, CPU type, **DLL's exported line == package line**,
  Authenticode (`verify_signature` via WinVerifyTrust; `False` = reject, `None`
  = inconclusive, allowed). Staged in `<arch>.part`, promoted atomically.
- `versions()` never hits the network (memory / `versions.json`);
  `refresh_versions()` does.
- `get=` is injectable — tests serve a fake NuGet.

## updater.py — the tool updating itself (not the games)

Flow: `check(APP_VERSION)` at start-up → amber `↑ UPDATE vX` marker left of
RESCAN → click → dialog → **DOWNLOAD AND RESTART** → `download()` → `swap()` →
`relaunch()` → quit → next start runs `cleanup()`.

- **Never silent** (owner decision, 2026-11-29). The exe is unsigned and runs
  elevated; a SHA-256 from the same GitHub account proves integrity, not
  authorship. So: marker, click, confirm — and no `<Return>` binding on the
  install button.
- **The source is pinned in code** (`REPO`, `ASSET_NAME`, HTTPS, and
  `parse_release` only accepts an asset whose URL is *exactly*
  `…/releases/download/<tag>/<name>`). **Do not add an env var, setting or
  switch that redirects it, not even for testing** — an elevated process reads
  the unelevated user's environment. `test_the_update_source_is_pinned` guards
  this.
- `latest()` asks the API first (notes, size, digest), then falls back to
  where `github.com/<repo>/releases/latest` redirects (`redirect_target`, a
  HEAD that is not followed) and builds the asset URLs from the tag. Reason:
  the API gives an IP **60 anonymous requests an hour**, shared by everyone
  behind a VPN/campus address. Found the hard way — status-polling the API
  during the v3.1.0 release used the dev box's allowance up. So: never poll
  `api.github.com` in a loop; read `github.com` pages for CI status instead.
- `download()` needs a published checksum (API `digest` and/or the `.sha256`
  asset; both present must agree), exact size, `MZ`, then SHA-256. Anything
  else → `UpdateError`, nothing left on disk.
- `swap()`: a running exe can be renamed, not overwritten. `<exe>.vw_update` →
  verified; running copy → `<exe>.vw_old`; new → in place. Second rename
  failing undoes the first. `_replace` retries `PermissionError` (virus
  scanner reading the new exe).
- `relaunch()`: PyInstaller ≥ 6.9 treats a child started from `sys.executable`
  as a worker sharing the parent's `_MEI` folder, which the exiting copy
  deletes. Hence `PYINSTALLER_RESET_ENVIRONMENT=1` + `SetDllDirectoryW(None)`.
- `install_target()` is `(None, why)` when run from source or when the exe's
  folder isn't writable; the dialog then offers the release page only.
- In the window: `_updating` blocks `_execute` (nothing may start between
  swap and exit) and `_start_update` refuses while `running`.
- `get=` is injectable, as in `sdk_store`.
- The first paragraph of `docs/release-notes/<tag>.md` is what the update
  dialog shows (`summary_of`): keep it one plain sentence.
- v3.0.0 has no updater; those users update by hand once.

## Discovery, art, icons (unchanged from v2 — details in the source headers)

- `glib.find_games()` reads launcher manifests (Steam `.acf`, Epic `.item`,
  GOG/Ubisoft registry, EA/Riot/Battle.net roots, Xbox, Uninstall registry
  filtered by `looks_like_game`, orphan library folders).
  Load-bearing exclusions in `looks_like_game`: **do not** add
  `dxcompiler.dll` (Chromium ships it), `amd_ags_x64.dll` (Zoom), or a bare
  `Engine` / `*_data` folder as game markers.
- `glib.pick_from_candidates()` picks the icon exe from the analysis' exe list
  (no second walk). `glib.app_root_for()` groups deep-scan hits.
- `cover_art`: Steam cover from local cache → our cache → CDN → hashed store
  assets; JPEG decoded by **GDI+** (no Pillow), treatment (scanlines, vignette,
  scrim, rounded corners, drained-red `dim` variant) baked into a PNG.
  Classification is by **genre**, not Steam's `type` field (which calls OBS a
  game). Unknown = game.
- All ctypes calls need explicit `argtypes`/`restype` (64-bit handles
  truncate otherwise). Tk only decodes base64 **PNG/GIF**.

---

## The window (`dx12_upgrade_tool.py`)

Workflow goal: **open → already scanned → one button.** No "fetch first", no
modes. Startup runs `scan_library()` and `_refresh_feed()` immediately.

```
top bar      glitch title · WINDOWS DX12 / LATEST SDK read-outs · [UPDATE] · RESCAN · MENU
beam         3px scan line (amber + fast while scanning/running)
filter bar   search · status chips (ALL/NEEDS ACTION/HEALTHY/NO SDK)
             · kind chips (GAMES/SOFTWARE/ALL) · GRID/LIST
body         grid (the ONE scroll surface)  |  inspector (fixed, right)
[log]        drawer, hidden by default (LOG button)
action bar   summary · ALL/NONE · LOG · RESTORE ORIGINALS · the big button
```

- `Entry` = one install (`ga`, `plan`, `selected`, covers…). `entry.plan` is
  what the tool would do under the current mode (`_compute_plan`); it drives
  the tick box, the counts and the big button. `view_state(e)` refines the
  analysis state with `force` / `protected` / `busy`; `VS` maps it to colours.
- **WYSIWYG**: `run_bulk` uses `_selected_plan()` = visible ∧ ticked ∧ has a
  plan. Nothing hidden by a filter or search ever executes.
- Card = one Canvas: cover (or icon fallback), launcher chip, ANTI-CHEAT chip,
  tick box (top-right; click toggles), name over the baked scrim, status strip
  below. Click elsewhere = focus → inspector. Right-click = same actions.
- Inspector with nothing focused = legend ("HOW TO READ THIS").
- Confirmations: one for the bulk button, restore-all, force, and the
  anti-cheat override. Single safe per-game actions run immediately. Failures
  get one dialog; success is a line in the action bar.
- Force mode: Settings toggle (`force_enabled`, `force_target` — default
  `preview`, the owner's standing preference) or per-game FORCE… dialog.
- Steam actions go through `steam://rungameid|validate/<appid>` so the game is
  never launched from this elevated process.
- `[UPDATE]` exists only while a newer version of the tool is known — it is
  not chrome. See the updater section.
- Settings / logs: `%LOCALAPPDATA%\VersaceWaterfall\settings.json`,
  `logs\dx12-YYYYMMDD.log`. Deep/folder-scan finds persist in `extra_roots`.

### Threading

Workers for scan / art / execute / feed. UI updates only via `self._ui(fn)`
(no-op after close). Capture loop values as default args in lambdas. Three
animation loops (`_animate_title`, `_animate_beam`, `_pulse_cards`) re-arm
through `self._loop`, which stops once `_alive` is False.

### Scaling rules (ui_kit.Scale)

- **One ruler**: every size through `Scale.px()`; `font()` returns **negative**
  (pixel) sizes. Positive Tk font sizes are points and get DPI-scaled twice —
  that broke 225%+ displays once. Never use a positive font size.
- **Fit cap**: factor ≤ `min(sh/700, sw/1040, 3.0)`.
- Override order: Settings `scale` > `VW_SCALE` env var > Windows.
- **One scroll surface** (the grid). `bind_all("<MouseWheel>")` routes there;
  Text/Listbox widgets and other toplevels scroll themselves. Never nest
  scrollables — explicit owner complaint.

---

## Repository, docs and releases

- `README.md` is the GitHub front page (badges, screenshots, download link).
  `README.txt` is the plain-text manual bundled into the exe and opened from
  MENU. They overlap on purpose; when behaviour changes, update both.
- **Screenshots never come from a real library.** `docs/screenshots/*.png` are
  generated by `python tools/demo_screenshots.py`, which stages inert stand-in
  installs named after well-known games, fetches real covers by Steam app id,
  and redirects settings / caches / logs to a temp folder. It stages under
  `C:\DemoLibrary` so no user name appears in the path shown on screen.
- `docs/banner.png` (top of README.md) and `docs/social-preview.png` come from
  `tools/make_banner.ps1` (GDI+, app palette + Courier New). The social preview
  is uploaded by hand in the repository's Settings; GitHub has no API for it.
- `.github/workflows/ci.yml`: every push and PR runs the unit tests and
  `tests/ui_smoke.py` on `windows-latest`, then builds the exe, **starts it**
  (waits for its own log to report the SDK feed and the first scan — a
  `--noconsole` exe that crashes at start-up shows only a dialog) and uploads
  it as an artifact. It also freezes and runs `tests/update_harness.py` (see
  the traps below). Pushing a tag `v*` additionally publishes a GitHub Release
  with the exe and a `.sha256`, using `docs/release-notes/<tag>.md` as the
  body when it exists.
- Step output that matters (smoke-test verdict, the exe's start-up check, its
  SHA-256) is raised as **annotations** — the only step output GitHub shows
  on a run page without signing in. The fuller version goes to the run
  summary; summaries and raw logs both need a sign-in.
- **Cutting a release:** bump `APP_VERSION` (dx12_upgrade_tool.py) and
  `TOOL_VERSION` (engine.py) to `X.Y.Z` — CI refuses a tag that doesn't match
  both — update the READMEs, add `docs/release-notes/vX.Y.Z.md`, merge to
  `main`, then `git tag vX.Y.Z && git push origin vX.Y.Z`. No local
  credentials or `gh` needed — CI does the build and the publishing.
- `dist/`, `build/`, `*.spec` and `.claude/settings.local.json` are ignored.

## Owner decisions (do not relitigate)

- Standard library only; single exe; `--uac-admin` manifest (app assumes
  elevation).
- Developer Mode is handled silently when a preview build needs it — no
  banners or buttons in the main window. (Settings shows its state with an
  on/off button; that's the only place.)
- Preview is the preferred channel wherever a channel choice exists.
- Simple workflow over feature surface: advanced things live in MENU /
  Settings / the inspector, never in the main flow.
- The tool's own updates: notify with a marker, install on a click, never
  automatically (chosen over notify-only, 2026-11-29).
- The owner works autonomously-approved: don't stop for confirmation on
  reversible work inside this project.

## Working on this code

```
python -m unittest discover tests     # 114 tests: loader model, engine, store, updater
python tests/ui_smoke.py              # 75 checks driving the real window, sandboxed
python agility.py                     # read-only report on the real library
python cover_art.py                   # live artwork/classification self-test
BUILD.bat                             # one-file exe in dist\
```

- Tests use `tests/pe_factory.py`: inert synthetic PE files (export table +
  version resource, no code) standing in for game exes and runtime DLLs. The
  real Win32 version API reads them, so production code paths are exercised.
- `tests/sandbox.py` stubs Developer Mode and process enumeration — **tests
  must never touch the registry or a real game folder.**
- When changing engine behaviour, add the case to `tests/test_engine.py`
  first; `test_invariant_holds_across_a_mixed_library` is the backstop.

### Traps that have bitten this project

- **Never name an attribute `_w` (or `_name`, `tk`, `master`, `children`) on a
  tkinter subclass.** `_w` is the widget's Tcl path; `ui_kit.Modal` once stored
  its pixel width there and every dialog in the app died on its first child
  widget. `tests/ui_smoke.py` now opens the real dialogs for this reason — keep
  it that way; stubbing `ui.confirm` everywhere hid the bug.
- Cross-thread `after()` only works while `mainloop()` is running. Test
  harnesses must be event-driven (`app.after` chains), not `update()` polling.
- PyInstaller with `--specpath` elsewhere resolves `--add-data` relative to the
  spec folder — use absolute paths.
- **The Settings dialog has a height budget.** The Scale fit cap only promises
  a 700-unit-tall screen, and a modal can't scroll (one scroll surface). v3.0's
  dialog was 564 units of client height; adding the Updates section naively
  made it ~660 and would have pushed SAVE off-screen at 1080p/150%. It is 555
  now. Add a row there, take one away.
- **PowerShell variables are case-insensitive** (`$w` *is* `$W`): bit
  `tools/make_banner.ps1` once.
- A self-updater can only be proven frozen. `tests/update_harness.py` is built
  and run by CI (`--onefile --noconsole --uac-admin`): it swaps itself,
  relaunches, waits for the first copy's `_MEI` folder to vanish, starts Tk and
  cleans up. Run it locally the same way (without `--uac-admin`) after touching
  `swap` / `relaunch` / `cleanup`.

### Things that look like bugs but are not

- Most of a library showing `WINDOWS DX12`: correct. Those games never load
  their bundled copy.
- A game with a bundled runtime but state `windows`: its request ≤ inbox.
- Steam listing fewer games than folders in `steamapps\common`: uninstall
  residue; the `Folder` detector picks up leftovers that still have an exe.
- Path of Exile 2 as `unknown`: it has no `D3D12SDKVersion` export (uses
  `D3D12GetInterface` at run time), so its expectation can't be read.
- Madden's `D3D12SDKPath` reading as noise: encrypted on disk; handled.
- `verify_signature` returning `None` for odd files: inconclusive, not failed.
- Dark cover cards that are not `dim` variants: some box art is just dark.
  `dim` is used only for `nosdk`.
