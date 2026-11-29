@echo off
title DX12 Upgrade Tool - Builder
color 0C
cd /d "%~dp0"

echo.
echo  +=====================================================+
echo  ^|   DX12 Upgrade Tool -- EXE Builder                 ^|
echo  ^|   By VERSACE WATERFALL                             ^|
echo  +=====================================================+
echo.
echo  Working folder: %~dp0
echo.

:: -- Check Python -------------------------------------------------------------
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found. Install from https://python.org
    pause & exit /b 1
)

:: -- Check required files -----------------------------------------------------
for %%F in (dx12_upgrade_tool.py ui_kit.py agility.py engine.py sdk_store.py updater.py game_library.py cover_art.py medusa.ico README.txt) do (
    if not exist "%~dp0%%F" (
        echo  [ERROR] %%F not found^^!
        pause & exit /b 1
    )
)

:: -- Run the test-suite first: never ship a build that fails it ---------------
echo  [1/4] Running tests...
python -m unittest discover -s "%~dp0tests" -q
if errorlevel 1 (
    echo  [ERROR] Tests failed. Build aborted.
    pause & exit /b 1
)

:: -- Install PyInstaller ------------------------------------------------------
echo  [2/4] Installing PyInstaller...
pip install pyinstaller --quiet
if errorlevel 1 (
    echo  [WARN] pip had issues, continuing...
)

:: -- Build EXE (single file, no console, requests admin via UAC manifest) -----
echo  [3/4] Building executable...
echo.

pyinstaller --noconfirm --onefile --noconsole --uac-admin ^
    --name "DX12_Global_Upgrade_Tool" ^
    --icon="%~dp0medusa.ico" ^
    --add-data "%~dp0medusa.ico;." ^
    --add-data "%~dp0README.txt;." ^
    "%~dp0dx12_upgrade_tool.py"

echo.
echo  [4/4] Done^^!
echo.
if exist "%~dp0dist\DX12_Global_Upgrade_Tool.exe" (
    echo  +--------------------------------------------------------+
    echo  ^|  SUCCESS^^!  EXE is ready:                              ^|
    echo  ^|  dist\DX12_Global_Upgrade_Tool.exe                     ^|
    echo  +--------------------------------------------------------+
) else (
    echo  [ERROR] Build failed. Check output above.
)
echo.
pause
