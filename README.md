# DirectX 12 Global Upgrade Tool

### By VERSACE WATERFALL

\---

## What Does This Do?

Many games ship with its own copy of the DirectX 12 Agility SDK buried inside its folder. Game studios almost never update it after launch — meaning your games are running outdated even if your system is fully up to date.

This tool finds every outdated copy across your entire drive and replaces it with the latest version in seconds.

**The result:** lower input lag, smoother frame pacing, better GPU utilization — across every game you own, all at once.

\---

## What You Need

* Windows 10 or 11
* The `DX12\_Global\_Upgrade\_Tool.exe` file
* An internet connection (for auto-downloading the latest SDK)

That's it.

\---

## How to Use It

**Step 1 — Run as Administrator**

Right-click `DX12\_Global\_Upgrade\_Tool.exe` and select **Run as administrator**. This is required to replace files inside protected game folders.

**Step 2 — Fetch the latest SDK**

When the app opens it will automatically check for the latest version. Click the amber button:

```
// FETCH LATEST PREVIEW SDK FROM NUGET //
```

This downloads the latest DirectX 12 Agility SDK directly from Microsoft and prepares it for installation. The download bar will fill to 100% when it's ready.

**Step 3 — Select your target**

Under **Step 02**, click **BROWSE** and select the drive or folder that contains your games.

Examples:

* `C:\\` — your whole C drive
* `D:\\Games` — a specific games folder
* `G:\\` — an external drive full of games

**Step 4 — Execute**

Click the green **EXECUTE GLOBAL UPGRADE** button.

The tool will scan every folder, find every copy of the outdated DLLs, and replace them one by one. You can watch the live log at the bottom as it works.

When it's done you'll see a summary of how many files were replaced.

\---

## Tips

* **Bigger target = better results.** Select your whole drive rather than individual game folders so nothing gets missed.
* **Some files will show as DENY** — this means Windows blocked access to that specific file. The rest will still be replaced. Running as Administrator minimises this.
* **It's safe to run multiple times.** Re-running the tool after a new SDK version drops will upgrade everything again.
* **Use the ↻ Refresh button** next to the version number to check if a newer SDK has been released without restarting the app.

\---

## Frequently Asked Questions

**Do I need to do anything after it finishes?**
No. Just launch your games as normal. The upgrade is already in effect.

**Will this break my games?**
No. The Agility SDK is designed to be forward-compatible. Newer versions are drop-in replacements.

**How often should I run this?**
Whenever Microsoft releases a new preview build. The app shows the current latest version on startup — if it's newer than what you last installed, run it again.

**Why doesn't the game just update itself?**
Because developers bundle a specific version when they ship and rarely patch it. That's the problem this tool solves.

\---

*DirectX 12 Global Upgrade Tool — by VERSACE WATERFALL*

