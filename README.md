# Mountain Heightmap Generator

Generator for [Mountain Heightmap for Terrain Shadows](https://www.nexusmods.com/skyrimspecialedition/mods/204729), a Skyrim Special Edition mod for [Community Shaders](https://www.nexusmods.com/skyrimspecialedition/mods/86492).

Skyrim draws sun shadows only for objects in the loaded cell grid, and its mountains are objects, not landscape. So the shadows of distant mountains are missing, then appear piece by piece as you approach. Community Shaders' Terrain Shadows works at any distance, but its heightmap holds only the bare landscape (and the shipped one is BC4-compressed, in height steps of ~29 m).

This tool builds a Tamriel heightmap with the mountains baked in, from your own load order:

- landscape: terrain LOD from xLODGen or [EasyLod](https://www.nexusmods.com/skyrimspecialedition/mods/203500) (`meshes\terrain\tamriel\tamriel.4.*.btr`, water planes skipped)
- mountains, cliffs, large rocks, glaciers: object LOD from DynDOLOD or EasyLod (`meshes\terrain\tamriel\objects\tamriel.4.*.bto`)
- buildings (towers, walls, forts, cities) are left out, recognized from DynDOLOD's export list (`DynDOLOD\Edit Scripts\Export\LODGen_SSE_Export_Tamriel.txt`) or EasyLod's list of large references (`lodlite\Tamriel.ring`, with the meshes looked up in your plugins), so their sunlit walls do not shadow themselves

The output is written as uncompressed R16_UNORM under the exact file name of the heightmap Community Shaders ships, so it replaces it when the output mod has a higher priority.

Only loose files are read, no BSA archives. Run it through Mod Organizer 2 so it sees your load order (since 1.0.1 folders are found by directory listing only: with Python 3.12+ on Windows 11, `os.stat` uses `GetFileInformationByName`, which MO2's virtual file system does not hook). Rerun it after every new xLODGen, DynDOLOD or EasyLod generation. EasyLod updates its LOD by itself when you start the game, but it does not update this heightmap: rerun the generator after you add or remove mods that change mountains or landscape.

## Mod Organizer 2 plugin

The easiest way: no Python, no exe, nothing to set up. Needs MO2 2.5.2 (its built-in Python 3.12).

1. Close MO2 and unpack `MountainHeightmap-MO2-<version>.zip` into the `plugins` folder of MO2, so that you get `plugins\MountainHeightmap\__init__.py`.
2. Start MO2 and run Tools > Mountain Heightmap.

It creates and enables the mod `Mountain Heightmap - Output`. EasyLod is found by itself; with DynDOLOD the plugin asks for the DynDOLOD folder once. Settings (worldspace, output mod, DynDOLOD folder, preview): MO2 Settings > Plugins > Mountain Heightmap Generator.

If you unpacked a downloaded zip with Windows Explorer and MO2 does not load the plugin, open the Properties of the zip, tick Unblock and unpack it again.

## Use as a program

Needs Python 3.9+ and NumPy (`pip install -r requirements.txt`), or the prebuilt `MountainHeightmap.exe` from the Nexus page. The prebuilt exe is still version 1.0.1 and works with xLODGen + DynDOLOD only: for EasyLod use the MO2 plugin or the Python script.

```
python mountain_heightmap.py --output "<MO2>\mods\Mountain Heightmap - Output" --dyndolod "<DynDOLOD folder>"
```

With EasyLod leave `--dyndolod` out: its list is found by itself when its output mod is enabled. If you pass `--dyndolod`, the DynDOLOD export is used instead.

In MO2, add it as an executable (Binary: `python.exe` or `MountainHeightmap.exe`, Arguments: the script path if needed, then the options above), run it from MO2, then enable the output mod below Community Shaders in the left pane.

| Option | Meaning |
|---|---|
| `--data DIR` | Skyrim Data folder (default: from the registry) |
| `--output DIR` | where `textures\terrain\HeightMaps\...` is written (default: `Output` next to the program) |
| `--dyndolod PATH` | DynDOLOD folder or its `LODGen_SSE_Export_<World>.txt`, to leave buildings out (default: EasyLod's own list if its output is enabled, otherwise searched next to the program) |
| `--keep-buildings` | bake buildings too |
| `--world NAME` | worldspace editor ID, repeatable (default: `Tamriel`) |
| `--all-objects` | bake every object LOD shape |
| `--erode N` | shrink baked objects by N texels (default 0; shortens mountain shadows) |
| `--preview` | also write a grayscale PNG |
| `--no-pause` | do not wait for Enter at the end |

## Build the MO2 plugin

`python build_plugin.py` writes `dist\MountainHeightmap-MO2-<version>.zip`: `mo2_plugin\__init__.py`, `mountain_heightmap.py` and the official NumPy wheel for Python 3.12 from PyPI (without its tests).

## Build the exe

The Nexus release is a PyInstaller one-folder build of this script:

```
python -m venv venv
venv\Scripts\python -m pip install numpy pyinstaller
venv\Scripts\python -m PyInstaller --noconfirm --clean --onedir --console --name MountainHeightmap mountain_heightmap.py
```

The program is in `dist\MountainHeightmap\` (`MountainHeightmap.exe` plus its `_internal` folder). Release 1.0.1 was built with Python 3.15, NumPy 2.5.5 and PyInstaller 6.22.3.

## How Community Shaders reads the heightmap

From `src/Features/TerrainShadows.cpp` and `ShadowUpdate.cs.hlsl`: the file is `textures\terrain\HeightMaps\<World>.Terrain.HeightMap.<x0>.<y0>.<x1>.<y1>.<zmin/8>.<zmax/8>.dds`, cells of 4096 units with inclusive bounds, 32 texels per cell (128 units each), row 0 = north; a texel value of 0..1 maps to -262136..+262136 game units; only mip 0 is used.

## License

MIT, see [LICENSE](LICENSE). Author: Marklin (Marklin00 on Nexus Mods).
