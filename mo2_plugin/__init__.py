"""
Mod Organizer 2 plugin of the Mountain Heightmap Generator: Tools > Mountain Heightmap.

Runs mountain_heightmap.py inside MO2, so neither Python nor an .exe is needed. MO2's virtual file system
exists only for programs that MO2 starts, not for its plugins: the files of the load order are therefore
looked up through MO2's own API and handed to the generator as real paths.

License: MIT.
"""
import importlib
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

import mobase
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

NAME = 'Mountain Heightmap Generator'
LIB = Path(__file__).parent / 'lib'  # bundled NumPy
VR = 'Skyrim VR'  # MO2's name of the game
PYTHON = (3, 12)  # the one the bundled NumPy is built for


class Cancelled(Exception):
    pass


class LoadOrder:
    """Loose files of the MO2 load order in the folders the generator reads: a stand-in for its scan()."""
    def __init__(self, organizer, root, world, output_mod):
        self.root = root
        self.origins = {}  # real path (lower case) -> mods that provide the file, winner first
        plugins = []
        for name in organizer.pluginList().pluginNames():
            path = organizer.resolvePath(name)
            if path:
                plugins.append((name, Path(path), False))
        self.folders = {'': plugins}
        for folder in ('lodlite', f'meshes/terrain/{world}', f'meshes/terrain/{world}/objects', 'textures/heightmaps'):
            self._add(organizer, folder, output_mod)
        for sub in organizer.listDirectories('textures/terrain'):
            self._add(organizer, f'textures/terrain/{Path(sub).name}', output_mod)

    def _add(self, organizer, folder, output_mod):
        files = []
        for info in organizer.findFileInfos(folder, lambda i: not i.archive):
            origins = list(info.origins)
            if origins == [output_mod]:
                continue  # an old map of ours under a name that Community Shaders no longer uses
            path = Path(info.filePath)
            files.append((path.name, path, False))
            self.origins[str(path).lower()] = origins
        if not files:
            return
        self.folders[folder.lower()] = self.folders.get(folder.lower(), []) + files
        parts = folder.split('/')
        for n in range(len(parts)):  # make the folder reachable from the root
            entries = self.folders.setdefault('/'.join(parts[:n]).lower(), [])
            if not any(d and name.lower() == parts[n].lower() for name, _p, d in entries):
                entries.append((parts[n], self.root.joinpath(*parts[:n + 1]), True))

    def scan(self, folder):
        try:
            return self.folders.get(Path(folder).relative_to(self.root).as_posix().lower().strip('.'), [])
        except ValueError:
            return []


class Worker(QThread):
    progress = pyqtSignal(int, int)

    def __init__(self, core, files, world, out_dir, dyndolod, preview):
        super().__init__()
        self.args = core, files, world, out_dir, dyndolod, preview
        self.lines = []
        self.ok = self.cancelled = False
        self.stop = False

    def _tick(self, done, total):
        if self.stop:
            raise Cancelled
        self.progress.emit(done, total)

    def run(self):
        core, files, world, out_dir, dyndolod, preview = self.args
        log = self.lines.append
        try:
            log(f'{NAME} {core.VERSION} (MO2 plugin)')
            refs = core.find_refs(files.root, world, dyndolod, log)
            self.ok = core.build_world(files.root, world, out_dir, False, preview, log, refs=refs,
                                       progress=self._tick)
        except Cancelled:
            self.cancelled = True
        except Exception:
            log(traceback.format_exc())


class MountainHeightmapTool(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self._organizer = None
        self._parent = None
        self._worker = None

    # ---- description
    def init(self, organizer):
        self._organizer = organizer
        return True

    def name(self):
        return NAME

    def localizedName(self):
        return NAME

    def author(self):
        return 'Marklin'

    def description(self):
        return 'Bakes the mountains of your LOD into the Community Shaders Terrain Shadows heightmap.'

    def version(self):
        return mobase.VersionInfo('1.2.0')

    def requirements(self):
        return [mobase.PluginRequirementFactory.gameDependency(['Skyrim Special Edition', VR])]

    def settings(self):
        return [
            mobase.PluginSetting('world', 'Worldspace editor ID', 'Tamriel'),
            mobase.PluginSetting('output_mod', 'Name of the mod the heightmap is written to',
                                 'Mountain Heightmap - Output'),
            mobase.PluginSetting('dyndolod', 'DynDOLOD folder, used to leave buildings out of the map '
                                             '(not needed with EasyLod)', ''),
            mobase.PluginSetting('preview', 'Also write a grayscale PNG of the heightmap', False),
        ]

    def displayName(self):
        return 'Mountain Heightmap'

    def tooltip(self):
        return self.description()

    def icon(self):
        return QIcon()

    def setParentWidget(self, widget):
        self._parent = widget

    # ---- run
    def _setting(self, key):
        return self._organizer.pluginSetting(NAME, key)

    def _core(self):
        """The generator, with the bundled NumPy; imported on first use, so it costs nothing at MO2 startup."""
        if sys.version_info[:2] != PYTHON:
            raise ImportError(f'This plugin is built for Mod Organizer 2 with Python {PYTHON[0]}.{PYTHON[1]} (MO2 2.5.2), '
                              f'this MO2 has Python {sys.version_info[0]}.{sys.version_info[1]}.')
        if str(LIB) not in sys.path:
            sys.path.append(str(LIB))
        return importlib.import_module('.mountain_heightmap', __package__)

    def _ask_dyndolod(self, core, world):
        """DynDOLOD folder to use, '' to keep buildings in the map, None to cancel."""
        path = str(self._setting('dyndolod') or '')
        if path and core.find_export(path, world, Path(path)):
            return path
        box = QMessageBox(QMessageBox.Icon.Question, NAME,
                          'No EasyLod output is active, and the DynDOLOD folder is not known.\n\n'
                          'The generator needs one of them to leave buildings out of the map.', parent=self._parent)
        choose = box.addButton('Choose DynDOLOD folder...', QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton('Continue with buildings', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() == keep:
            return ''
        if box.clickedButton() != choose:
            return None
        path = QFileDialog.getExistingDirectory(self._parent, 'DynDOLOD folder')
        if not path:
            return None
        if not core.find_export(path, world, Path(path)):
            QMessageBox.warning(self._parent, NAME, f'LODGen_{core.export_modes[0]}_Export_{world}.txt was not found in\n{path}\n\n'
                                                    'Generate object LOD with DynDOLOD first.')
            return None
        self._organizer.setPluginSetting(NAME, 'dyndolod', path)
        return path

    def display(self):
        if self._worker is not None:
            return
        try:
            core = self._core()
        except ImportError as e:
            QMessageBox.critical(self._parent, NAME, str(e))
            return
        world = str(self._setting('world') or 'Tamriel')
        output_mod = str(self._setting('output_mod') or 'Mountain Heightmap - Output')
        root = Path(self._organizer.managedGame().dataDirectory().absolutePath())
        files = LoadOrder(self._organizer, root, world, output_mod)
        core.scan = files.scan
        core.set_vr(self._organizer.managedGame().gameName() == VR)

        dyndolod = None
        if core.find_ring(world, root) is None:
            dyndolod = self._ask_dyndolod(core, world)
            if dyndolod is None:
                return
        # what our map has to override; looked up before the build, while the paths are known
        rivals = {o for f in core.existing_heightmaps(root, world) for o in files.origins.get(str(f).lower(), [])}

        tmp = Path(tempfile.mkdtemp(prefix='MountainHeightmap_'))
        try:
            worker = self._worker = Worker(core, files, world, tmp, dyndolod, bool(self._setting('preview')))
            box = QProgressDialog('Building the heightmap from your LOD...', 'Cancel', 0, 0, self._parent)
            box.setWindowTitle(NAME)
            box.setModal(True)
            box.setMinimumDuration(0)
            box.setAutoReset(False)
            box.setAutoClose(False)

            def tick(done, total):
                box.setMaximum(total)
                box.setValue(done)

            def cancel():
                worker.stop = True
            worker.progress.connect(tick)
            worker.finished.connect(box.accept)
            box.canceled.connect(cancel)
            worker.start()
            box.exec()
            worker.wait()
            box.deleteLater()
            if worker.cancelled:
                return
            log = '\n'.join(worker.lines)
            if not worker.ok:
                QMessageBox.critical(self._parent, NAME, log)
                return
            self._install(core, tmp, world, output_mod, rivals - {output_mod}, log)
        except OSError as e:
            QMessageBox.critical(self._parent, NAME, f'The heightmap could not be written:\n{e}')
        finally:
            self._worker = None
            shutil.rmtree(tmp, ignore_errors=True)

    def _install(self, core, tmp, world, output_mod, rivals, log):
        """Move the result into the output mod (created on the first run) and enable it."""
        mods = self._organizer.modList()
        mod = mods.getMod(output_mod) or self._organizer.createMod(mobase.GuessedString(output_mod))
        if mod is None:
            raise OSError(f'MO2 did not create the mod "{output_mod}".')
        target = Path(mod.absolutePath())
        maps = Path('textures', 'terrain', 'HeightMaps')
        (target / maps).mkdir(parents=True, exist_ok=True)
        new = {f.name.lower() for f in (tmp / maps).iterdir()}
        for f in (tmp / maps).iterdir():
            shutil.copyfile(f, target / maps / f.name)
        for f in list((target / maps).iterdir()):  # our older maps of this world under another name
            m = core.NAME_RE.match(f.name)
            if m and m.group('w').lower() == world.lower() and f.name.lower() not in new:
                f.unlink()
        for f in tmp.glob('*.png'):
            shutil.copyfile(f, target / f.name)
        (target / 'MountainHeightmap.log').write_text(
            log.replace(str(tmp), str(target)) + '\n', encoding='utf-8')

        def finish():
            mods.setActive(output_mod, True)
            text = f'The heightmap for {world} is ready in the mod "{output_mod}".'
            above = [r for r in rivals if mods.priority(r) > mods.priority(output_mod)]
            if above:
                text += ('\n\nIt is overwritten by: ' + ', '.join(sorted(above))
                         + f'.\nMove "{output_mod}" below it in the left pane.')
            warnings = [line for line in log.splitlines() if 'WARNING' in line or 'buildings stay' in line]
            QMessageBox.information(self._parent, NAME, '\n\n'.join([text] + warnings))
        self._organizer.onNextRefresh(finish, False)
        self._organizer.refresh()


def createPlugin():
    return MountainHeightmapTool()
