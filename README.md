<p align="center">
  <img src="FBXBSP.png" width="320" alt="BSP to FBX Converter logo">
</p>

# BSP to FBX Converter

Convert Jedi Academy (`.bsp`) maps into `.fbx` files with their textures and materials embedded, ready to import into Unreal Engine (or any other tool that reads FBX).

It comes in two forms:
- **`BSP2FBX_Converter.exe`** — a standalone GUI, no installation needed.
- **`Convert_BSP_to_FBX.bat`** — drag one or more `.bsp` files onto it for a quick, no-GUI conversion.

Both drive Blender in the background to do the actual work, so Blender needs to be installed (see below) — neither tool reimplements BSP parsing itself.

# BSP to FBX Converter (v2)

Convert Jedi Academy (`.bsp`) maps into `.fbx` files with their textures and materials embedded, ready to import into Unreal Engine (or any other tool that reads FBX).

**v2:** adds an opt-in fix for maps that looked washed-out/white in Blender's own viewer (see "Bake lightmap into diffuse texture" below) — not needed if you only import into Unreal.

It comes in two forms:
- **`BSP2FBX_Converter.exe`** — a standalone GUI, no installation needed.
- **`Convert_BSP_to_FBX.bat`** — drag one or more `.bsp` files onto it for a quick, no-GUI conversion.

Both drive Blender in the background to do the actual work, so Blender needs to be installed (see below) — neither tool reimplements BSP parsing itself.

## What you need installed

1. **[Blender](https://www.blender.org/download/)** (tested on 4.2; other recent versions should work too).
2. **["Import id Tech 3 BSP"](https://github.com/SomaZ/Blender_BSP_Importer) add-on by SomaZ**, installed and enabled for that same Blender version. This add-on does the actual BSP parsing and shader/material reconstruction — this tool is just a wrapper that drives it automatically and fixes up the result for a clean FBX export.
3. *(Optional, recommended)* A Jedi Academy install with your `GameData/base` folder, so maps that rely on the game's own textures (rather than shipping every texture themselves) resolve correctly.

## How to use it

### GUI (`BSP2FBX_Converter.exe`)
1. Point it at your `blender.exe` (auto-detected if it can find one with the add-on installed).
2. Point it at your JKA `GameData/base` folder.
3. Pick a source: either an already-extracted `.bsp` file, or a `.pk3` directly (it'll list the maps inside so you can pick one or more — no manual extracting needed).
4. Optionally pick an export folder (defaults to a `fbx_export` folder next to the map).
5. Click **Convert**.

### Drag-and-drop (`Convert_BSP_to_FBX.bat`)
Open the `.bat` in a text editor first and set:
- `BLENDER=` to your `blender.exe` path.
- `GAMEBASE=` to your JKA `GameData/base` folder.

Then just drag one or more `.bsp` files onto it.

## What it fixes along the way

The raw BSP import on its own doesn't translate cleanly to FBX. This tool automatically:
- Finds textures from your game install for maps that don't ship every texture themselves (skipping any corrupted `.pk3` it finds along the way).
- Re-links diffuse textures so they actually get embedded in the FBX (the importer wires them through nodes the FBX exporter can't see through).
- Makes lit surfaces (lamps, glowing screens, light-beam/dust effects, glass) export with the right glow/transparency instead of coming out as flat white shapes — optional, can be turned off for cinematics where you're lighting the scene yourself.
- Makes cutout foliage (tree leaves, vines) export with their transparency intact.
- Automatically retries a small number of maps that are known to crash Blender when extra game textures are scanned (a bug in the importer add-on, not in this tool).

## Known limitations

- Some materials (alpha-cutout foliage, certain reflective surfaces) may need their **Blend Mode** set to **Masked** or **Translucent** by hand in Unreal's Material Editor after import — FBX's material format doesn't carry that information automatically.
- A small number of maps can still fail outright if the add-on itself crashes in a way the automatic retry doesn't cover.
- Windows only.

## Rebuilding the `.exe` from source

```
pip install pyinstaller pillow
python -m PyInstaller --clean --noconfirm BSP2FBX_Converter.spec
```

The built `.exe` will be in `dist/`.

## Credits
## Video Tutorial

📺 Watch the full setup and conversion guide:

[YouTube Guide](https://www.youtube.com/watch?v=qneAidZQBY0)

- [SomaZ/Blender_BSP_Importer](https://github.com/SomaZ/Blender_BSP_Importer) — does all the actual BSP/shader parsing this tool depends on.
