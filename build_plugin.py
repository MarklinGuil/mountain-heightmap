"""Build dist/MountainHeightmap-MO2-<version>.zip: the MO2 plugin with NumPy for MO2's Python 3.12.

Unpack the archive into the "plugins" folder of Mod Organizer 2. Needs pip (downloads the NumPy wheel from PyPI)."""
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

NUMPY = '2.5.5'
here = Path(__file__).resolve().parent
core = (here / 'mountain_heightmap.py').read_bytes()
version = re.search(rb"^VERSION = '(.+?)'", core, re.M).group(1).decode()
(here / 'dist').mkdir(exist_ok=True)
out = here / 'dist' / f'MountainHeightmap-MO2-{version}.zip'
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([sys.executable, '-m', 'pip', 'download', f'numpy=={NUMPY}', '--no-deps', '--only-binary=:all:',
                    '--python-version', '3.12', '--platform', 'win_amd64', '-q', '-d', tmp], check=True)
    wheel = next(Path(tmp).glob('numpy-*.whl'))
    with zipfile.ZipFile(wheel) as src, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        root = 'MountainHeightmap/'
        z.write(here / 'mo2_plugin' / '__init__.py', root + '__init__.py')
        z.writestr(root + 'mountain_heightmap.py', core)
        z.write(here / 'LICENSE', root + 'LICENSE')
        for n in src.namelist():  # without NumPy's own tests, type stubs and link libraries
            if '/tests/' not in n and not n.endswith(('.pyi', '.lib', '.a', '.exe', '/')):
                z.writestr(root + 'lib/' + n, src.read(n))
print(out, f'{out.stat().st_size / 1e6:.1f} MB')
