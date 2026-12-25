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

The easiest way: no Python, nothing to set up. Needs MO2 2.5.2 (its built-in Python 3.12).

1. Close MO2 and unpack `MountainHeightmap-MO2-<version>.zip` into the `plugins` folder of MO2, so that you get `plugins\MountainHeightmap\__init__.py`.
2. Start MO2 and run Tools > Mountain Heightmap.

It creates and enables the mod `Mountain Heightmap - Output`. EasyLod is found by itself; with DynDOLOD the plugin asks for the DynDOLOD folder once. Settings (worldspace, output mod, DynDOLOD folder, preview): MO2 Settings > Plugins > Mountain Heightmap Generator.

If you unpacked a downloaded zip with Windows Explorer and MO2 does not load the plugin, open the Properties of the zip, tick Unblock and unpack it again.

## Skyrim VR

Experimental since 1.2.0: it has not been tested in VR yet, reports are welcome. The heightmap itself is the same for SE, AE and VR.

- You need a shader mod with Terrain Shadows that runs in VR. Community Shaders removed VR support in June 2026; its fork [Open Shaders](https://www.nexusmods.com/skyrimspecialedition/mods/180419) supports VR and reads the same file.
- Generate the LOD with xLODGen + DynDOLOD in `-tes5vr` mode: EasyLod does not support VR. The DynDOLOD list is then `LODGen_TES5VR_Export_Tamriel.txt`.
- The script finds Skyrim VR through the registry only if Skyrim Special Edition is not installed; otherwise pass `--data "<SkyrimVR>\Data"`. The MO2 plugin always uses the game that MO2 manages.

## Use as a Python script

Needs Python 3.9+ and NumPy (`pip install -r requirements.txt`).

```
python mountain_heightmap.py --output "<MO2>\mods\Mountain Heightmap - Output" --dyndolod "<DynDOLOD folder>"
```

With EasyLod leave `--dyndolod` out: its list is found by itself when its output mod is enabled. If you pass `--dyndolod`, the DynDOLOD export is used instead.

In MO2, add it as an executable (Binary: `python.exe`, Arguments: the script path, then the options above), run it from MO2, then enable the output mod below Community Shaders in the left pane.

| Option | Meaning |
|---|---|
| `--data DIR` | Skyrim Data folder (default: from the registry) |
| `--output DIR` | where `textures\terrain\HeightMaps\...` is written (default: `Output` next to the script) |
| `--dyndolod PATH` | DynDOLOD folder or its `LODGen_SSE_Export_<World>.txt`, to leave buildings out (default: EasyLod's own list if its output is enabled, otherwise searched next to the script) |
| `--keep-buildings` | bake buildings too |
| `--world NAME` | worldspace editor ID, repeatable (default: `Tamriel`) |
| `--all-objects` | bake every object LOD shape |
| `--erode N` | shrink baked objects by N texels (default 0; shortens mountain shadows) |
| `--preview` | also write a grayscale PNG |
| `--no-pause` | do not wait for Enter at the end |

## Build the MO2 plugin

`python build_plugin.py` writes `dist\MountainHeightmap-MO2-<version>.zip`: `mo2_plugin\__init__.py`, `mountain_heightmap.py` and the official NumPy wheel for Python 3.12 from PyPI (without its tests).

## How Community Shaders reads the heightmap

From `src/Features/TerrainShadows.cpp` and `ShadowUpdate.cs.hlsl`: the file is `textures\terrain\HeightMaps\<World>.Terrain.HeightMap.<x0>.<y0>.<x1>.<y1>.<zmin/8>.<zmax/8>.dds`, cells of 4096 units with inclusive bounds, 32 texels per cell (128 units each), row 0 = north; a texel value of 0..1 maps to -262136..+262136 game units; only mip 0 is used.

## License

MIT, see [LICENSE](LICENSE). Author: Marklin (Marklin00 on Nexus Mods).
