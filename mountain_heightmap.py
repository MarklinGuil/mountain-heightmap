"""
Mountain Heightmap Generator for Community Shaders Terrain Shadows.

Skyrim casts sun shadows only from objects in the loaded 5x5 cell grid, so the shadow of a distant
mountain appears piece by piece as you approach and shrinks as you walk away. Community Shaders
Terrain Shadows works at any distance, but it reads a heightmap of the bare landscape: Skyrim's
mountains are objects placed on top of the landscape, so they are not in it.

This tool builds a heightmap with the mountains baked in:
  * landscape   - from your terrain LOD   (meshes\\terrain\\<world>\\<world>.4.X.Y.btr, xLODGen or EasyLod)
  * mountains   - from your object LOD    (meshes\\terrain\\<world>\\objects\\<world>.4.X.Y.bto, DynDOLOD or EasyLod)
and writes it under the same file name as the heightmap Community Shaders ships, so it replaces
it when your output mod has the higher priority.

Only LOAD-ORDER LOOSE FILES are read (BSA archives are not). Run it through Mod Organizer 2 so it
sees your whole load order. Rerun it whenever you regenerate xLODGen, DynDOLOD or EasyLod.

How Community Shaders reads the heightmap (src/Features/TerrainShadows.cpp, ShadowUpdate.cs.hlsl):
  name  <World>.Terrain.HeightMap.<x0>.<y0>.<x1>.<y1>.<zmin/8>.<zmax/8>.dds, cells of 4096 units,
        bounds inclusive, 32 texels per cell (128 units per texel), row 0 = north;
  value 0..1 = height -32767*8 .. +32767*8 game units; only mip 0 is used.
The map CS ships is BC4-compressed, which leaves height steps of ~2056 units (~29 m); this tool
writes uncompressed R16_UNORM.

License: MIT.
"""
import argparse
import os
import re
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np

VERSION = '1.3.0'
ERODE = 1  # texels; see shrink()
SLACK = 200.0  # units; see shrink(). Must stay below the 256 units that CS lowers its shadows by (SelfShadowBias)
CELL = 4096.0
STEP = 128.0
ZFULL = 32767 * 8.0
OBJ_WORDS = ('landscape\\mountains', 'landscape\\rocks', 'landscape\\cliffs', 'mountain', 'cliff', 'rock')
NAME_RE = re.compile(r'^(?P<w>.+?)\.Terrain\.HeightMap\.(-?\d+)\.(-?\d+)\.(-?\d+)\.(-?\d+)\.(-?\d+)\.(-?\d+)\.dds$', re.I)


# ---------------------------------------------------------------- NIF (.btr/.bto, Skyrim SE)
def _str(d, i):
    n = struct.unpack_from('<I', d, i)[0]
    return d[i + 4:i + 4 + n].decode('latin1'), i + 4 + n


def read_nif_shapes(path):
    """Shapes of a LOD NIF: world-space vertices, triangles, shape name, diffuse texture path."""
    d = Path(path).read_bytes()
    i = d.index(b'\n') + 1
    _ver, _endian, _uver, nblocks = struct.unpack_from('<IBII', d, i); i += 13
    bsver = struct.unpack_from('<I', d, i)[0]; i += 4
    for _ in range(3):
        i += 1 + d[i]
    nt = struct.unpack_from('<H', d, i)[0]; i += 2
    types = []
    for _ in range(nt):
        s, i = _str(d, i); types.append(s)
    bt = struct.unpack_from(f'<{nblocks}H', d, i); i += 2 * nblocks
    bs = struct.unpack_from(f'<{nblocks}I', d, i); i += 4 * nblocks
    ns, _ = struct.unpack_from('<II', d, i); i += 8
    strs = []
    for _ in range(ns):
        s, i = _str(d, i); strs.append(s)
    ng = struct.unpack_from('<I', d, i)[0]; i += 4 + 4 * ng
    starts = []
    for k in range(nblocks):
        starts.append(i); i += bs[k]

    blocks = {}
    for k in range(nblocks):
        t = types[bt[k]]; p = starts[k]
        b = {'type': t}
        if t in ('NiNode', 'BSMultiBoundNode', 'BSSubIndexTriShape', 'BSTriShape'):
            name = struct.unpack_from('<i', d, p)[0]; p += 4
            b['name'] = strs[name] if 0 <= name < len(strs) else ''
            nex = struct.unpack_from('<I', d, p)[0]; p += 4 + 4 * nex
            p += 8  # controller, flags
            b['T'] = np.array(struct.unpack_from('<3f', d, p)); p += 12
            b['R'] = np.array(struct.unpack_from('<9f', d, p)).reshape(3, 3); p += 36
            b['S'] = struct.unpack_from('<f', d, p)[0]; p += 4
            p += 4  # collision
            if t in ('NiNode', 'BSMultiBoundNode'):
                nc = struct.unpack_from('<I', d, p)[0]; p += 4
                b['children'] = struct.unpack_from(f'<{nc}i', d, p)
            else:
                p += 16  # bounding sphere
                _skin, shader, _alpha = struct.unpack_from('<3i', d, p); p += 12
                desc = struct.unpack_from('<Q', d, p)[0]; p += 8
                ntri, nvert = struct.unpack_from('<HH', d, p); p += 4
                dsize = struct.unpack_from('<I', d, p)[0]; p += 4
                vsize = (desc & 0xF) * 4
                full = bool((desc >> 44) & 0x400) or bsver < 130  # SE always stores float positions
                b['shader'] = shader
                if dsize and nvert:
                    raw = np.frombuffer(d, dtype=np.uint8, count=nvert * vsize, offset=p).reshape(nvert, vsize)
                    if full:
                        v = raw[:, :12].copy().view('<f4').reshape(nvert, 3).astype(np.float64)
                    else:
                        v = raw[:, :6].copy().view('<f2').reshape(nvert, 3).astype(np.float64)
                    p += nvert * vsize
                    b['verts'] = v
                    b['tris'] = np.frombuffer(d, dtype='<u2', count=ntri * 3, offset=p).reshape(ntri, 3).astype(np.int64)
        elif t == 'BSLightingShaderProperty':
            p += 4  # shader type
            p += 4  # name
            nex = struct.unpack_from('<I', d, p)[0]; p += 4 + 4 * nex
            p += 4 + 8 + 16  # controller, flags, uv offset/scale
            b['texset'] = struct.unpack_from('<i', d, p)[0]
        elif t == 'BSShaderTextureSet':
            n = struct.unpack_from('<I', d, p)[0]; p += 4
            tex = []
            for _ in range(n):
                s, p = _str(d, p); tex.append(s)
            b['tex'] = tex
        blocks[k] = b

    shapes = []

    def walk(k, M, T):
        b = blocks.get(k)
        if not b or 'T' not in b:
            return
        R = M @ (b['R'] * b['S'])
        Tn = M @ b['T'] + T
        if 'children' in b:
            for c in b['children']:
                if c >= 0:
                    walk(c, R, Tn)
        elif 'verts' in b:
            sp = blocks.get(b['shader'], {})
            ts = blocks.get(sp.get('texset', -1), {})
            shapes.append({'name': b['name'], 'verts': b['verts'] @ R.T + Tn, 'tris': b['tris'],
                           'tex': (ts.get('tex') or [''])[0]})

    walk(0, np.eye(3), np.zeros(3))
    return shapes


# ---------------------------------------------------------------- raster
class Grid:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.w = (x1 - x0 + 1) * 32
        self.h = (y1 - y0 + 1) * 32
        self.X0 = x0 * CELL
        self.Ytop = (y1 + 1) * CELL

    def raster_max(self, verts, tris, H, sample=64.0):
        """Highest triangle point in each texel (triangles sampled every `sample` units)."""
        if not len(tris):
            return
        P = verts[tris]
        e = np.maximum.reduce([np.linalg.norm(P[:, 0] - P[:, 1], axis=1),
                               np.linalg.norm(P[:, 1] - P[:, 2], axis=1),
                               np.linalg.norm(P[:, 2] - P[:, 0], axis=1)])
        k = np.clip(np.ceil(e / sample), 1, 400).astype(np.int64)
        flat = H.reshape(-1)
        for kk in np.unique(k):
            sel = P[k == kk]
            ii, jj = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1), indexing='ij')
            m = (ii + jj) <= kk
            a = (ii[m] / kk)[None, :, None]; b = (jj[m] / kk)[None, :, None]
            pts = (a * sel[:, None, 0] + b * sel[:, None, 1] + (1 - a - b) * sel[:, None, 2]).reshape(-1, 3)
            for chunk in range(0, len(pts), 5_000_000):
                q = pts[chunk:chunk + 5_000_000]
                c = np.rint((q[:, 0] - self.X0) / STEP).astype(np.int64)
                r = np.rint((self.Ytop - q[:, 1]) / STEP - 1).astype(np.int64)
                ok = (c >= 0) & (c < self.w) & (r >= 0) & (r < self.h)
                np.maximum.at(flat, r[ok] * self.w + c[ok], q[ok, 2])


def erode(a, rad):
    """Minimum over a (2*rad+1)^2 square (outside the array counts as -inf): shrinks objects by rad texels,
    so walls and cliffs that face the sun are not shadowed by their own baked height."""
    if rad <= 0:
        return a
    out = a.copy()
    for axis in (0, 1):
        src = out.copy()
        for s in range(1, rad + 1):
            for sh in (s, -s):
                r = np.roll(src, sh, axis=axis)
                if axis == 0:
                    if sh > 0: r[:sh] = -np.inf
                    else: r[sh:] = -np.inf
                else:
                    if sh > 0: r[:, :sh] = -np.inf
                    else: r[:, sh:] = -np.inf
                np.minimum(out, r, out=out)
    return out


def shrink(obj, land, rad):
    """Landscape with the objects on it, their steep sides pulled in by rad texels.

    A texel holds one height, the highest: at a cliff that is its top, so Community Shaders would put the whole
    face below it in shadow even with the sun shining on it. CS forgives 256 units (SelfShadowBias), so up to
    SLACK of the height taken away is given back: that keeps ridges, and the shadows they cast far away, higher."""
    full = np.maximum(land, obj)
    if rad <= 0:
        return full
    low = np.maximum(land, erode(obj, rad))
    return np.maximum(low, np.minimum(full, low + SLACK))


def write_dds_r16(path, a):
    h, w = a.shape
    hdr = struct.pack('<4sIIIIIII44x', b'DDS ', 124, 0x1 | 0x2 | 0x4 | 0x8 | 0x1000 | 0x20000, h, w, w * 2, 0, 1)
    pf = struct.pack('<II4s5I', 32, 0x4, b'DX10', 0, 0, 0, 0, 0)
    caps = struct.pack('<5I', 0x1000, 0, 0, 0, 0)
    dx10 = struct.pack('<5I', 56, 3, 0, 1, 0)  # DXGI_FORMAT_R16_UNORM, TEXTURE2D
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hdr + pf + caps + dx10 + a.astype('<u2').tobytes())


def write_png_gray(path, a8):
    h, w = a8.shape
    raw = b''.join(b'\x00' + a8[r].tobytes() for r in range(h))

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


# ---------------------------------------------------------------- data lookup
VR, ENDERAL = 'Skyrim VR', 'Enderal Special Edition'  # as MO2 names the games
export_modes = ('SSE',)  # game modes in the names of DynDOLOD's export files, preferred one first
default_world = 'Tamriel'


def set_game(name):
    """DynDOLOD names its files after its game mode: SSE, TES5VR or EnderalSE. Enderal's main world is Vyn."""
    global export_modes, default_world
    export_modes = {VR: ('TES5VR', 'SSE'), ENDERAL: ('EnderalSE', 'SSE')}.get(name, ('SSE',))
    default_world = 'Vyn' if name == ENDERAL else 'Tamriel'


def parse_worlds(text):
    """Worldspace names from a list separated by ; or , - without repeats."""
    worlds = {}
    for w in re.split('[;,]', text):
        if w.strip():
            worlds.setdefault(w.strip().lower(), w.strip())
    return list(worlds.values())


def find_data_dir(arg):
    if arg:
        p = Path(arg)
        return p / 'Data' if (p / 'Data').is_dir() and not (p / 'meshes').is_dir() else p
    if sys.platform == 'win32':
        try:
            import winreg
            for root, key in ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Bethesda Softworks\Skyrim Special Edition'),
                              (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Bethesda Softworks\Skyrim Special Edition'),
                              (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Bethesda Softworks\Skyrim VR'),
                              (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Bethesda Softworks\Skyrim VR')):
                try:
                    with winreg.OpenKey(root, key) as k:
                        p = Path(winreg.QueryValueEx(k, 'installed path')[0]) / 'Data'
                        if p.is_dir():
                            return p
                except OSError:
                    pass
        except ImportError:
            pass
    for p in (Path.cwd() / 'Data', Path.cwd()):
        if (p / 'Skyrim.esm').is_file():
            return p
    sys.exit('Skyrim Data folder not found. Pass it with --data "<Skyrim Special Edition>\\Data".')


def scan(folder):
    """(name, path, is_dir) of a folder's entries, or [] if it cannot be listed.

    Only directory listing is used, never os.stat: Python 3.12+ on Windows 11 checks paths with
    GetFileInformationByName, which the MO2 virtual file system (usvfs) does not hook, so folders
    that exist only inside MO2 look missing to Path.is_dir(). DirEntry.is_dir() uses the attributes
    from the listing itself."""
    try:
        with os.scandir(folder) as it:
            return [(e.name, Path(folder) / e.name, e.is_dir()) for e in it]
    except OSError:
        return []


def ci_dir(base, *parts):
    """Case-insensitive sub-folder lookup (works through the MO2 virtual file system)."""
    p = base
    for part in parts:
        hit = next((path for name, path, d in scan(p) if d and name.lower() == part.lower()), None)
        if hit is None:
            return None
        p = hit
    return p


def lod_files(folder, world, ext):
    if folder is None:
        return []
    pre = (world + '.4.').lower()
    out = []
    for name, f, d in scan(folder):
        n = name.lower()
        if not d and n.startswith(pre) and n.endswith(ext):
            try:
                cx, cy = map(int, name.split('.')[2:4])
            except ValueError:
                continue
            out.append((cx, cy, f))
    return sorted(out)


def existing_heightmaps(data, world):
    """All <world>.Terrain.HeightMap.*.dds that Community Shaders would load (both folders it scans)."""
    found = []

    def take(folder):
        for name, f, d in scan(folder):
            m = NAME_RE.match(name)
            if not d and m and m.group('w').lower() == world.lower():
                found.append(f)
    terrain = ci_dir(data, 'textures', 'terrain')
    if terrain is not None:
        for _name, sub, d in scan(terrain):
            if d:
                take(sub)
    hm = ci_dir(data, 'textures', 'heightmaps')
    if hm is not None:
        take(hm)
    return found


# ---------------------------------------------------------------- buildings (DynDOLOD export or EasyLod ring list)
NATURAL_DIRS = {'rocks', 'mountains', 'ice', 'snowdrifts', 'dirtcliffs', 'tundra', 'volcanic', 'landscape',
                'cliffs', 'glaciers', 'trees', 'plants', 'roads', 'lodgen'}
NATURAL_WORDS = ('rock', 'mountain', 'cliff', 'glacier', 'iceberg', 'icefloe', 'boulder', 'volcanic')


def is_natural(mesh):
    m = mesh.lower().replace('/', '\\')
    parts = m.split('\\')
    return any(p in NATURAL_DIRS for p in parts[:-1]) or any(w in parts[-1] for w in NATURAL_WORDS)


def is_tree(mesh):
    return not {'trees', 'plants'}.isdisjoint(mesh.lower().replace('/', '\\').split('\\')[:-1])


class Refs:
    """Positions of all LOD objects from DynDOLOD's LODGen_<mode>_Export_<World>.txt, natural or man-made."""
    def __init__(self, path):
        xs, ys, nat, tree = [], [], [], []
        for line in open(path, encoding='latin1'):
            p = line.rstrip('\n').split('\t')
            if len(p) < 14 or '=' in p[0]:
                continue
            try:
                x, y = float(p[2]), float(p[3])
            except ValueError:
                continue
            mesh = p[13] or p[12]
            xs.append(x); ys.append(y); nat.append(is_natural(mesh)); tree.append(is_tree(mesh))
        self.xy = np.column_stack([xs, ys]) if xs else np.zeros((0, 2))
        self.natural = np.array(nat, dtype=bool)
        self.tree = np.array(tree, dtype=bool)
        self.path = path

    @classmethod
    def from_ring(cls, path, data):
        """The same from EasyLod's (lodlite) list of large references, lodlite\\<World>.ring. It names the base
        object of each reference, not its mesh, so the meshes are read from the plugins."""
        rows, need = [], {}
        with open(path, encoding='utf-8', errors='replace') as f:
            head = f.readline().split()
            if head != ['lodlite', 'ring', '1']:
                raise ValueError(f'unknown format of {path}: {" ".join(head)[:40]!r}')
            for line in f:
                p = line.rstrip('\n').split('\t')
                if len(p) < 7:
                    continue
                try:
                    plugin, fid = p[2].lower(), int(p[3], 16)
                    x, y = map(float, p[6].split()[:2])
                except ValueError:
                    continue
                rows.append((x, y, plugin, fid))
                need.setdefault(plugin, set()).add(fid)
        files = {name.lower(): f for name, f, d in scan(data) if not d}
        mesh = {}
        for plugin, ids in need.items():
            if plugin in files:
                for fid, m in read_models(files[plugin], ids).items():
                    mesh[plugin, fid] = m
        # effects (blowing snow, waterfalls) and markers are on the list too, often right on a mountain: they
        # are neither mountain nor building, and must not make a piece of the mountain look man-made
        rows = [(x, y, mesh[pl, fid]) for x, y, pl, fid in rows if (pl, fid) in mesh
                and not {'effects', 'markers'} & set(mesh[pl, fid].lower().replace('/', '\\').split('\\')[:-1])]
        self = cls.__new__(cls)
        self.xy = np.array([r[:2] for r in rows], dtype=float).reshape(-1, 2)
        self.natural = np.array([is_natural(r[2]) for r in rows], dtype=bool)
        self.tree = np.array([is_tree(r[2]) for r in rows], dtype=bool)
        self.path = path
        self.unresolved = sum(map(len, need.values())) - len(mesh)
        return self

    def near(self, x0, y0, x1, y1):
        m = (self.xy[:, 0] >= x0) & (self.xy[:, 0] <= x1) & (self.xy[:, 1] >= y0) & (self.xy[:, 1] <= y1)
        return self.xy[m], self.natural[m], self.tree[m]


def read_models(path, ids):
    """{local form ID: MODL mesh path} for the wanted records that a plugin (.esm/.esp/.esl) itself defines."""
    found = {}
    skip = {b'CELL', b'WRLD', b'DIAL', b'QUST', b'NAVI', b'INFO'}  # large groups without base objects
    with open(path, 'rb') as f:
        head = f.read(24)
        if head[:4] != b'TES4':
            return found
        own = sum(t == b'MAST' for t, _ in subrecords(f.read(struct.unpack_from('<I', head, 4)[0])))
        while len(found) < len(ids):
            head = f.read(24)
            if len(head) < 24 or head[:4] != b'GRUP':
                break
            size = struct.unpack_from('<I', head, 4)[0] - 24
            if head[8:12] in skip:
                f.seek(size, 1)
                continue
            g = f.read(size)
            i = 0
            while i + 24 <= len(g):
                n, flags, form = struct.unpack_from('<III', g, i + 4)
                if g[i:i + 4] == b'GRUP':
                    i += 24  # nested group: go through its records
                    continue
                if form >> 24 >= own and form & 0xFFFFFF in ids:
                    rec = g[i + 24:i + 24 + n]
                    if flags & 0x40000:
                        rec = zlib.decompress(rec[4:])
                    m = next((v for t, v in subrecords(rec) if t == b'MODL'), None)
                    if m:
                        found[form & 0xFFFFFF] = m.split(b'\0')[0].decode('latin1')
                i += 24 + n
    return found


def subrecords(rec):
    """(type, value) of each field of a plugin record."""
    i, big = 0, None
    while i + 6 <= len(rec):
        t, n = rec[i:i + 4], struct.unpack_from('<H', rec, i + 4)[0]
        i += 6
        if t == b'XXXX':  # real size of the next field
            big = struct.unpack_from('<I', rec, i)[0]
        elif big is not None:
            n, big = big, None
        if t != b'XXXX':
            yield t, rec[i:i + n]
        i += n


def find_ring(world, data):
    """EasyLod's list of large references for this world, if its output is in the load order."""
    folder = ci_dir(data, 'lodlite')
    name = f'{world}.ring'.lower()
    return next((f for n, f, d in scan(folder) if not d and n.lower() == name), None) if folder else None


def find_export(arg, world, data):
    """DynDOLOD export file: a file, a DynDOLOD folder, or searched next to the game / this program."""
    names = [f'LODGen_{mode}_Export_{world}.txt' for mode in export_modes]
    cands = []
    if arg:
        p = Path(arg)
        if p.is_file() and p.name.lower().startswith('lodgen_') and p.name.lower() not in map(str.lower, names):
            p = p.parent  # the list of another world: look for ours beside it
        cands.append(p)
        for name in names:
            cands += [p / name, p / 'Export' / name, p / 'Edit Scripts' / 'Export' / name]
    else:
        here = Path(__file__).resolve().parent
        bases = [b for b in {here.parent, here.parent.parent, data.parent.parent, Path('C:/Modding')} if b.is_dir()]
        for name in names:
            for base in bases:
                cands += list(base.glob('*/Edit Scripts/Export/' + name))
    for c in cands:
        if c.is_file():
            return c
    return None


def components(tris, nv):
    """Connected pieces of a merged LOD shape: one label per triangle."""
    lab = np.arange(nv)
    flat = tris.reshape(-1)
    while True:
        m = lab[tris].min(1)
        new = lab.copy()
        np.minimum.at(new, flat, np.repeat(m, 3))
        new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    return np.unique(lab[tris[:, 0]], return_inverse=True)[1]


def drop_buildings(verts, tris, refs):
    """Triangles of the pieces whose nearest LOD object is man-made, or a tree right there, are removed.
    Returns the rest and the number of removed pieces of buildings and of trees."""
    tl = components(tris, len(verts))
    n = tl.max() + 1
    cnt = np.bincount(tl, minlength=n)
    cen = np.column_stack([np.bincount(tl, verts[tris[:, 0], k], minlength=n) / np.maximum(cnt, 1) for k in (0, 1)])
    lo = np.full((n, 2), np.inf); hi = np.full((n, 2), -np.inf)
    for k in range(3):
        np.minimum.at(lo, tl, verts[tris[:, k], :2]); np.maximum.at(hi, tl, verts[tris[:, k], :2])
    rxy, rnat, rtree = refs.near(lo[:, 0].min() - 2048, lo[:, 1].min() - 2048, hi[:, 0].max() + 2048, hi[:, 1].max() + 2048)
    if not len(rxy):
        return tris, 0, 0
    built = np.zeros(n, dtype=bool)
    trees = np.zeros(n, dtype=bool)
    for a in range(0, n, 256):
        c = cen[a:a + 256]
        d = np.hypot(c[:, None, 0] - rxy[None, :, 0], c[:, None, 1] - rxy[None, :, 1])
        j = d.argmin(1)
        rad = np.hypot(*(hi[a:a + 256] - lo[a:a + 256]).T) / 2
        dist = d[np.arange(len(j)), j]
        built[a:a + 256] = (~rnat[j]) & (dist <= rad + 512)
        trees[a:a + 256] = rtree[j] & (dist <= 300) & (rad <= 1000)  # not a mountain that a tree stands on
    keep = ~(built | trees)[tl]
    return tris[keep], int(built.sum()), int(trees.sum())


# ---------------------------------------------------------------- build
def find_refs(data, world, dyndolod, log):
    """Refs that tell buildings from mountains, or None if neither EasyLod nor DynDOLOD left a list."""
    # EasyLod's list wins over an export that was only found by searching: that one can be left
    # over from an older DynDOLOD run
    ring = None if dyndolod else find_ring(world, data)
    if ring:
        try:
            refs = Refs.from_ring(ring, data)
        except (ValueError, OSError, struct.error, zlib.error) as e:
            log(f'[{world}] WARNING: the EasyLod list cannot be read ({e}): buildings stay in the map.')
            return None
        log(f'[{world}] EasyLod list: {ring} ({len(refs.xy)} LOD objects, '
            f'{int((~refs.natural).sum())} of them buildings)')
        if refs.unresolved:
            log(f'[{world}] WARNING: no mesh found for {refs.unresolved} base objects of the EasyLod list.')
        return refs if len(refs.xy) else None
    exp = find_export(dyndolod, world, data)
    if exp:
        refs = Refs(exp)
        log(f'[{world}] DynDOLOD export: {exp} ({len(refs.xy)} LOD objects)')
        return refs
    log(f'[{world}] DynDOLOD export LODGen_{export_modes[0]}_Export_{world}.txt and EasyLod list {world}.ring not found: '
        f'buildings stay in the map (pass --dyndolod "<DynDOLOD folder>" to leave them out).')
    return None


def build_world(data, world, out_dir, all_objects, preview, log, erode_px=ERODE, refs=None, progress=None):
    """progress(done, total), if given, is called after each LOD file; an exception from it stops the build."""
    t0 = time.time()
    tdir = ci_dir(data, 'meshes', 'terrain', world)
    btr = lod_files(tdir, world, '.btr')
    bto = lod_files(ci_dir(tdir, 'objects') if tdir else None, world, '.bto')
    if not btr:
        log(f'[{world}] No loose terrain LOD ({world}.4.*.btr) found in {data}. Generate terrain LOD with xLODGen or EasyLod, '
            f'check that its output mod is enabled in the current MO2 profile and that this program runs from MO2 '
            f'(or use the prebuilt Vanilla file). Skipped.')
        return False
    if not bto:
        log(f'[{world}] WARNING: no loose object LOD ({world}.4.*.bto). Generate object LOD with DynDOLOD or EasyLod and '
            f'check that its output mod is enabled in the current MO2 profile; without it there are no mountains to bake.')

    maps = existing_heightmaps(data, world)
    target = None
    for f in maps:
        if f.parent.name.lower() == 'heightmaps' and f.parent.parent.name.lower() == 'terrain':
            target = f  # the one Community Shaders ships: textures\terrain\HeightMaps
    if target is None and maps:
        target = maps[0]
    others = [f for f in maps if target is not None and f.name.lower() != target.name.lower()]
    if others:
        log(f'[{world}] WARNING: Community Shaders will also load ' + ', '.join(str(f) for f in others)
            + ' - CS picks one of the files for this world in no fixed order. Disable or hide the other files.')

    if target is not None:
        m = NAME_RE.match(target.name)
        x0, y0, x1, y1, zlo, zhi = map(int, m.groups()[1:])
        name = target.name
    else:
        xs = [c[0] for c in btr]; ys = [c[1] for c in btr]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs) + 3, max(ys) + 3
        zlo = zhi = None
        name = None
        log(f'[{world}] No Community Shaders heightmap found for this world: bounds taken from the terrain LOD.')

    g = Grid(x0, y0, x1, y1)
    land = np.full((g.h, g.w), -np.inf)
    done = 0
    for cx, cy, f in btr:
        for s in read_nif_shapes(f):
            if s['name'].lower() != 'land':
                continue  # flat water planes have no name
            v = s['verts'].copy()
            v[:, 0] += cx * CELL; v[:, 1] += cy * CELL  # .btr vertices are relative to the block corner
            g.raster_max(v, s['tris'], land)
        done += 1
        if progress:
            progress(done, len(btr) + len(bto))
    valid = np.isfinite(land)
    if not valid.any():
        log(f'[{world}] Terrain LOD does not cover the heightmap bounds. Skipped.')
        return False

    obj = np.full((g.h, g.w), -np.inf)
    used = skipped = buildings = trees = large = 0
    for _cx, _cy, f in bto:
        for s in read_nif_shapes(f):
            tex = s['tex'].lower()
            landscape_tex = any(wd in tex for wd in OBJ_WORDS)
            large_ref = 'largeref' in s['name'].lower()
            large += large_ref
            if '\\trees\\' in tex and not all_objects:
                skipped += 1  # EasyLod marks large 3D trees and logs as large references
            elif all_objects or large_ref or landscape_tex:
                tris = s['tris']
                if refs is not None and not landscape_tex and not all_objects:
                    tris, nb, nt = drop_buildings(s['verts'], tris, refs)
                    buildings += nb
                    trees += nt
                g.raster_max(s['verts'], tris, obj); used += 1
            else:
                skipped += 1
        done += 1
        if progress:
            progress(done, len(btr) + len(bto))

    if bto and not large and not all_objects:
        log(f'[{world}] WARNING: the object LOD marks no large references, so only objects with mountain, rock or cliff '
            f'textures are baked: some mountains or glaciers may be missing.')

    floor = float(land[valid].min())
    base = np.where(valid, land, floor)
    out = shrink(obj, base, erode_px)
    raised = out > base

    if name is None:
        zlo = int(np.floor(out.min() / 8)); zhi = int(np.ceil(out.max() / 8))
        name = f'{world}.Terrain.HeightMap.{x0}.{y0}.{x1}.{y1}.{zlo}.{zhi}.dds'
    raw = np.rint((np.clip(out, -ZFULL, ZFULL) + ZFULL) / (2 * ZFULL) * 65535).astype(np.uint16)
    dst = out_dir / 'textures' / 'terrain' / 'HeightMaps' / name
    write_dds_r16(dst, raw)

    rise = (out - base)[raised]
    log(f'[{world}] terrain LOD files: {len(btr)}, object LOD files: {len(bto)} '
        f'(shapes used {used}, skipped {skipped})')
    if refs is not None:
        log(f'[{world}] left out: {buildings} pieces of buildings, {trees} of trees (by {refs.path.name})')
    if raised.any():
        log(f'[{world}] mountains raise {raised.mean() * 100:.1f}% of the map: median {np.median(rise):.0f}, '
            f'95th percentile {np.percentile(rise, 95):.0f}, max {rise.max():.0f} units')
    above = int((out > zhi * 8).sum())
    if above:
        log(f'[{world}] {above} texels are above the file\'s height range ({zhi * 8}); CS clamps them there.')
    log(f'[{world}] written {dst}  ({g.w}x{g.h}, {time.time() - t0:.0f} s)')

    if preview:
        lo, hi = np.percentile(out, 1), np.percentile(out, 99.9)
        a8 = (np.clip((out - lo) / max(hi - lo, 1), 0, 1) * 255).astype(np.uint8)
        pv = out_dir / f'{world}_preview.png'
        write_png_gray(pv, a8)
        log(f'[{world}] preview {pv}')
    return True


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(
        prog='MountainHeightmap',
        description=f'Mountain Heightmap Generator {VERSION} for Community Shaders Terrain Shadows. '
                    'Run it from Mod Organizer 2 so it sees your load order.')
    ap.add_argument('--data', help='Skyrim Data folder (default: found through the registry)')
    ap.add_argument('--output', help='output folder: point it at an empty MO2 mod folder '
                                     '(default: "Output" next to this program)')
    ap.add_argument('--world', action='append',
                    help='worldspace editor ID, or several: "Tamriel;DLC2SolstheimWorld"; can be repeated '
                         '(default: Tamriel, in Enderal SE: Vyn)')
    ap.add_argument('--all-objects', action='store_true',
                    help='bake every object LOD shape, not only large references and mountain/rock/cliff meshes')
    ap.add_argument('--dyndolod', help='DynDOLOD folder or its LODGen_SSE_Export_<World>.txt (LODGen_TES5VR_... in Skyrim VR, LODGen_EnderalSE_... in Enderal), used to leave '
                                       'buildings (towers, walls, forts) out of the map (default: EasyLod\'s own list '
                                       'if its output is enabled, otherwise searched)')
    ap.add_argument('--keep-buildings', action='store_true', help='bake buildings too')
    ap.add_argument('--erode', type=int, default=ERODE,
                    help=f'pull the steep sides of baked objects in by N texels of 128 units, so sunlit cliffs do not shadow themselves '
                         f'(default {ERODE})')
    ap.add_argument('--preview', action='store_true', help='also write a grayscale PNG of the result')
    ap.add_argument('--no-pause', action='store_true', help='do not wait for Enter at the end')
    args = ap.parse_args()

    data = find_data_dir(args.data)
    beside = {name.lower() for name, _f, _d in scan(data.parent)}
    set_game(VR if 'skyrimvr.exe' in beside else ENDERAL if 'enderal launcher.exe' in beside else '')
    out_dir = Path(args.output) if args.output else here / 'Output'
    worlds = parse_worlds(';'.join(args.world or [])) or [default_world]
    lines = []

    def log(s):
        print(s, flush=True)
        lines.append(s)

    log(f'Mountain Heightmap Generator {VERSION}')
    log(f'Data:   {data}')
    log(f'Output: {out_dir}')
    ok = False
    for w in worlds:
        try:
            refs = None if args.keep_buildings else find_refs(data, w, args.dyndolod, log)
            ok = build_world(data, w, out_dir, args.all_objects, args.preview, log, args.erode, refs) or ok
        except Exception as e:  # keep the window readable instead of a bare traceback
            log(f'[{w}] ERROR: {type(e).__name__}: {e}')
    if ok:
        log('Done. Install the output as a mod with a HIGHER priority than Community Shaders '
            '(below it in the MO2 left pane) and restart the game.')
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / 'MountainHeightmap.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        except OSError:
            pass
    if not args.no_pause and sys.stdin and sys.stdin.isatty():
        try:
            input('Press Enter to close...')
        except EOFError:
            pass
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
