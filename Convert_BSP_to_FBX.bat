@echo off
rem Drag one or more .bsp files (from an extracted .pk3, from the "maps"
rem folder) onto this .bat file. Each .bsp gets converted to a .fbx with
rem all its textures, in a "fbx_export" folder next to the mod folder.

set "BLENDER=C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"
rem Your JKA GameData/base folder. Every .pk3 sitting loose in there
rem (assets, HD texture packs, map mods, ...) gets scanned for textures/
rem models a map uses but doesn't ship itself - except for any single
rem .pk3 that turns out to be broken (the script detects and skips those
rem automatically, with a note in the log).
set "GAMEBASE=F:\starw\Jedi Academy\GameData\base"
rem Set to 0 = lamps/screens/light-beams don't glow on their own. Handy
rem for cinematics where you're lighting the shot yourself in Unreal and
rem don't want everything self-illuminating.
set "GLOW=1"
set "GLOWFLAG="
if "%GLOW%"=="0" set "GLOWFLAG=--no-glow"

if not exist "%BLENDER%" (
    echo Can't find Blender at: %BLENDER%
    echo Fix the BLENDER path in this .bat file.
    pause
    exit /b 1
)

if "%~1"=="" (
    echo Drag one or more .bsp files onto this .bat file.
    pause
    exit /b 1
)

rem No --background: the BSP importer add-on needs a GPU context to
rem load. Blender briefly opens a window and closes itself automatically
rem once the conversion is done.
rem Each file gets its own Blender process: doing everything in one
rem session via a scene reset turned out to crash Blender.
for %%F in (%*) do (
    echo.
    echo === %%~nxF ===
    "%BLENDER%" --python "%~dp0blender_bsp_to_fbx.py" -- --gamebase "%GAMEBASE%" %GLOWFLAG% "%%~F"
    if errorlevel 1 (
        rem A small number of maps crash Blender outright (native bug in
        rem the BSP importer add-on, not in this script) the moment a
        rem second search path - the GAMEBASE fallback - is added. Retry
        rem once using just the mod's own folder; that avoids the crash,
        rem at the cost of possibly missing a few stock-game textures for
        rem this one map.
        echo %%~nxF crashed Blender, retrying without GAMEBASE fallback textures...
        "%BLENDER%" --python "%~dp0blender_bsp_to_fbx.py" -- %GLOWFLAG% "%%~F"
    )
)

echo.
echo Done. Press any key to close this window.
pause >nul
