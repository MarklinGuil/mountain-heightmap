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
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                             QProgressDialog, QVBoxLayout)

NAME = 'Mountain Heightmap Generator'
LIB = Path(__file__).parent / 'lib'  # bundled NumPy
TITLES = {'tamriel': 'Skyrim', 'dlc2solstheimworld': 'Solstheim', 'dlc01falmervalley': 'Forgotten Vale',
          'dlc01soulcairn': 'Soul Cairn', 'dlc2apocryphaworld': 'Apocrypha', 'vyn': 'Enderal'}
GAMES = ['Skyrim Special Edition', 'Skyrim VR', 'Enderal Special Edition']  # MO2's names
PYTHON = (3, 12)  # the one the bundled NumPy is built for


class Cancelled(Exception):
    pass


class LoadOrder:
    """Loose files of the MO2 load order in the folders the generator reads: a stand-in for its scan()."""
    def __init__(self, organizer, root, worlds, output_mod):
        self.root = root
        self.origins = {}  # real path (lower case) -> mods that provide the file, winner first
        plugins = []
        for name in organizer.pluginList().pluginNames():
            path = organizer.resolvePath(name)
            if path:
                plugins.append((name, Path(path), False))
        self.folders = {'': plugins}
        lod = [f'meshes/terrain/{world}{sub}' for world in worlds for sub in ('', '/objects')]
        for folder in ('lodlite', 'textures/heightmaps', *lod):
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
    started_world = pyqtSignal(str)

    def __init__(self, core, files, worlds, out_dir, dyndolod, preview):
        super().__init__()
        self.args = core, files, worlds, out_dir, dyndolod, preview
        self.lines = []
        self.built = []  # worlds whose heightmap was written
        self.cancelled = False
        self.stop = False

    def _tick(self, done, total):
        if self.stop:
            raise Cancelled
        self.progress.emit(done, total)

    def run(self):
        core, files, worlds, out_dir, dyndolod, preview = self.args
        log = self.lines.append
        log(f'{NAME} {core.VERSION} (MO2 plugin)')
        for n, world in enumerate(worlds, 1):
            self.started_world.emit(f'{world} ({n} of {len(worlds)})' if len(worlds) > 1 else world)
            try:
                # the DynDOLOD folder is only for the worlds that EasyLod has no list of
                refs = core.find_refs(files.root, world, None if core.find_ring(world, files.root) else dyndolod, log)
                if core.build_world(files.root, world, out_dir, False, preview, log, refs=refs, progress=self._tick):
                    self.built.append(world)
            except Cancelled:
                self.cancelled = True
                return
            except Exception as e:  # the other worlds can still be built
                log(f'[{world}] ERROR: {type(e).__name__}: {e}')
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
        return mobase.VersionInfo('1.3.0')

    def requirements(self):
        return [mobase.PluginRequirementFactory.gameDependency(GAMES)]

    def settings(self):
        return [
            mobase.PluginSetting('world', 'Worldspace editor ID, or several separated by ; - for example '
                                          'Tamriel;DLC2SolstheimWorld;Sovngarde', 'Tamriel'),
            mobase.PluginSetting('output_mod', 'Name of the mod the heightmap is written to',
                                 'Mountain Heightmap - Output'),
            mobase.PluginSetting('dyndolod', 'Folder of the DynDOLOD program (not its output), used to leave buildings out of the map '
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

    def _worlds_with_lod(self, core, files, saved):
        """Worldspaces that have terrain LOD, the main one first, spelled like their editor IDs."""
        names = [name for name, _f, d in core.scan(core.ci_dir(files.root, 'meshes', 'terrain') or files.root) if d]
        # folders are often lower case, but Community Shaders compares the names case-sensitively
        ids = {w.lower(): w for w in saved}
        ids.update({name[:-5].lower(): name[:-5] for name, _f, _d in core.scan(files.root / 'lodlite')
                    if name.lower().endswith('.ring')})
        for sub, folder, d in core.scan(files.root / 'textures' / 'terrain'):
            maps = [core.NAME_RE.match(name) for name, _f, _d in core.scan(folder)] if d else []
            ids.update({m.group('w').lower(): m.group('w') for m in maps if m})
        ids[core.default_world.lower()] = core.default_world
        found = [ids.get(n.lower(), n) for n in names
                 if core.lod_files(core.ci_dir(files.root, 'meshes', 'terrain', n), n, '.btr')]
        return sorted(found, key=lambda w: (w != core.default_world, w.lower()))

    def _ask_worlds(self, found, saved):
        """Worldspaces ticked by the user, None to cancel."""
        box = QDialog(self._parent)
        box.setWindowTitle(NAME)
        layout = QVBoxLayout(box)
        layout.addWidget(QLabel('Build the heightmap for these worldspaces (found in your LOD):'))
        listing = QListWidget()
        ticked = {w.lower() for w in saved}
        for w in found:
            item = QListWidgetItem(f'{TITLES[w.lower()]} ({w})' if w.lower() in TITLES else w, listing)
            item.setData(Qt.ItemDataRole.UserRole, w)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if w.lower() in ticked else Qt.CheckState.Unchecked)
        layout.addWidget(listing)
        layout.addWidget(QLabel('Large worldspaces take one to two minutes each.'))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        build = buttons.button(QDialogButtonBox.StandardButton.Ok)
        build.setText('Build')
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        layout.addWidget(buttons)

        def chosen():
            items = [listing.item(n) for n in range(listing.count())]
            return [i.data(Qt.ItemDataRole.UserRole) for i in items if i.checkState() == Qt.CheckState.Checked]

        listing.itemChanged.connect(lambda _item: build.setEnabled(bool(chosen())))
        build.setEnabled(bool(chosen()))
        box.resize(420, 380)
        accepted = box.exec()
        worlds = chosen()
        box.deleteLater()
        return worlds if accepted else None

    def _ask_dyndolod(self, core, worlds):
        """DynDOLOD folder to use, '' to keep buildings in the map, None to cancel."""
        def has_list(path):  # of one of the worlds at least: the log names those without
            return any(core.find_export(path, world, Path(path)) for world in worlds)

        path = str(self._setting('dyndolod') or '')
        if path and has_list(path):
            return path
        box = QMessageBox(QMessageBox.Icon.Question, NAME,
                          f'No EasyLod list was found for {", ".join(worlds)}, and the DynDOLOD folder is not known.\n\n'
                          'The generator needs one of them to leave buildings out of the map.\n\n'
                          'Choose the folder of the DynDOLOD program itself, the one with DynDOLODx64.exe - '
                          'not the DynDOLOD output.', parent=self._parent)
        choose = box.addButton('Choose DynDOLOD folder...', QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton('Continue with buildings', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() == keep:
            return ''
        if box.clickedButton() != choose:
            return None
        while True:
            path = QFileDialog.getExistingDirectory(self._parent, 'Folder with DynDOLODx64.exe (not the output)', path)
            if not path:
                return None
            if has_list(path):
                break
            QMessageBox.warning(self._parent, NAME,
                                f'Edit Scripts\\Export\\LODGen_{core.export_modes[0]}_Export_{worlds[0]}.txt was not found '
                                f'in\n{path}\n\nChoose the folder of the DynDOLOD program, the one with DynDOLODx64.exe, '
                                'not the DynDOLOD output. DynDOLOD writes this file there when it generates object LOD.')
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
        core.set_game(self._organizer.managedGame().gameName())
        worlds = core.parse_worlds(str(self._setting('world') or ''))
        if not worlds or [w.lower() for w in worlds] == ['tamriel']:  # the setting was not changed
            worlds = [core.default_world]
        output_mod = str(self._setting('output_mod') or 'Mountain Heightmap - Output')
        root = Path(self._organizer.managedGame().dataDirectory().absolutePath())
        folders = [Path(d).name for d in self._organizer.listDirectories('meshes/terrain')]
        known = {f.lower() for f in folders}
        files = LoadOrder(self._organizer, root, folders + [w for w in worlds if w.lower() not in known], output_mod)
        core.scan = files.scan
        found = self._worlds_with_lod(core, files, worlds)
        if found:  # without any LOD the build itself explains what is missing
            worlds = self._ask_worlds(found, worlds)
            if worlds is None:
                return
            self._organizer.setPluginSetting(NAME, 'world', ';'.join(worlds))

        dyndolod = None
        unlisted = [w for w in worlds if core.find_ring(w, root) is None
                    and core.lod_files(core.ci_dir(root, 'meshes', 'terrain', w), w, '.btr')]
        if unlisted:
            dyndolod = self._ask_dyndolod(core, unlisted)
            if dyndolod is None:
                return
        # what our map has to override; looked up before the build, while the paths are known
        rivals = {w: {o for f in core.existing_heightmaps(root, w) for o in files.origins.get(str(f).lower(), [])}
                  for w in worlds}

        tmp = Path(tempfile.mkdtemp(prefix='MountainHeightmap_'))
        try:
            worker = self._worker = Worker(core, files, worlds, tmp, dyndolod, bool(self._setting('preview')))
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
            worker.started_world.connect(lambda w: box.setLabelText(f'Building the heightmap from your LOD: {w}'))
            worker.finished.connect(box.accept)
            box.canceled.connect(cancel)
            worker.start()
            box.exec()
            worker.wait()
            box.deleteLater()
            if worker.cancelled:
                return
            log = '\n'.join(worker.lines)
            if not worker.built:
                QMessageBox.critical(self._parent, NAME, log)
                return
            above = set().union(*(rivals[w] for w in worker.built)) - {output_mod}
            self._install(core, tmp, worker.built, output_mod, above, log)
        except OSError as e:
            QMessageBox.critical(self._parent, NAME, f'The heightmap could not be written:\n{e}')
        finally:
            self._worker = None
            shutil.rmtree(tmp, ignore_errors=True)

    def _install(self, core, tmp, worlds, output_mod, rivals, log):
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
        for f in list((target / maps).iterdir()):  # our older maps of these worlds under another name
            m = core.NAME_RE.match(f.name)
            if m and m.group('w').lower() in map(str.lower, worlds) and f.name.lower() not in new:
                f.unlink()
        for f in tmp.glob('*.png'):
            shutil.copyfile(f, target / f.name)
        (target / 'MountainHeightmap.log').write_text(
            log.replace(str(tmp), str(target)) + '\n', encoding='utf-8')

        def finish():
            mods.setActive(output_mod, True)
            text = f'The heightmap for {", ".join(worlds)} is ready in the mod "{output_mod}".'
            above = [r for r in rivals if mods.priority(r) > mods.priority(output_mod)]
            if above:
                text += ('\n\nIt is overwritten by: ' + ', '.join(sorted(above))
                         + f'.\nMove "{output_mod}" below it in the left pane.')
            marks = ('WARNING', 'ERROR', 'buildings stay', 'Skipped.')
            warnings = [line for line in log.splitlines() if any(m in line for m in marks)
                        and ('buildings stay' not in line or line[1:].split(']')[0] in worlds)]
            QMessageBox.information(self._parent, NAME, '\n\n'.join([text] + warnings))
        self._organizer.onNextRefresh(finish, False)
        self._organizer.refresh()


def createPlugin():
    return MountainHeightmapTool()
