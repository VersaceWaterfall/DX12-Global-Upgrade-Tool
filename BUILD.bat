@echo off
title DirectX 12 Global Upgrade Tool - Builder
color 0C
cd /d "%~dp0"

echo.
echo  +=====================================================+
echo  ^|   DirectX 12 Global Upgrade Tool -- EXE Builder   ^|
echo  ^|   By VERSACE WATERFALL                             ^|
echo  +=====================================================+
echo.
echo  Working folder: %~dp0
echo.

:: ── Check Python ──────────────────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found. Install from https://python.org
    pause & exit /b 1
)

:: ── Check required files ──────────────────────────────────────────────────────
if not exist "%~dp0dx12_upgrade_tool.py" (
    echo  [ERROR] dx12_upgrade_tool.py not found^^!
    dir /b "%~dp0"
    pause & exit /b 1
)

if not exist "%~dp0medusa.ico" (
    echo  [ERROR] medusa.ico not found^^! Place the Medusa icon in this folder.
    pause & exit /b 1
)

:: ── Install PyInstaller ───────────────────────────────────────────────────────
echo  [1/3] Installing PyInstaller...
pip install pyinstaller --quiet
if errorlevel 1 (
    echo  [WARN] pip had issues, continuing...
)

:: ── Build EXE with embedded icon ─────────────────────────────────────────────
echo  [2/3] Building executable...
echo.

pyinstaller --onefile --noconsole ^
    --name "DX12_Global_Upgrade_Tool" ^
    --icon="%~dp0medusa.ico" ^
    --add-data "%~dp0medusa.ico;." ^
    "%~dp0dx12_upgrade_tool.py"

echo.
echo  [3/3] Done^^!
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
