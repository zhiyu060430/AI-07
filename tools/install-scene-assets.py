"""Install verified CC0 models in the shared artifacts volume; Blender converts them.

Run with scripts/install-scene-assets.ps1. Original sources stay outside Git.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import struct
import sys
import urllib.request
import zipfile

ROOT = Path(os.getenv('AI07_ROOT', '/app'))
ASSETS = ROOT / 'artifacts/scene-assets'
LIBRARY = ASSETS / 'library'
ARCHIVE_URL = 'https://opengameart.org/sites/default/files/ultimate_nature_pack_by_quaternius_1.zip'
ARCHIVE_SHA256 = '92daf8b532f60ac0fb53371144d0f8e9ec2f82a2fa408effdf1a64cb8fbaee09'


def triangle_count(path):
    data=path.read_bytes()
    length=struct.unpack_from('<I',data,12)[0]
    document=json.loads(data[20:20+length])
    accessors=document.get('accessors',[])
    return sum(accessors[p['indices']]['count']//3 if 'indices' in p else accessors[p['attributes']['POSITION']]['count']//3
               for mesh in document.get('meshes',[]) for p in mesh.get('primitives',[]) if p.get('mode',4)==4)


def fetch(url, path, digest, algorithm='md5'):
    from urllib.parse import urlsplit
    host = urlsplit(url)
    if host.scheme != 'https' or host.hostname not in {'opengameart.org', 'dl.polyhaven.org'}:
        raise ValueError('Unsupported model source')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and hashlib.new(algorithm, path.read_bytes()).hexdigest() == digest:
        return
    temporary = path.with_name(path.name + '.part')
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'AI07-scene-assets/1.0 https://github.com/Tindra-Wang/flame'})
            with urllib.request.urlopen(request, timeout=45) as response, temporary.open('wb') as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > 100 * 1024 * 1024:
                        raise ValueError('Model source exceeds 100 MiB')
                    output.write(chunk)
            if hashlib.new(algorithm, temporary.read_bytes()).hexdigest() != digest:
                raise ValueError('Model checksum mismatch')
            temporary.replace(path)
            return
        except (OSError, TimeoutError):
            if attempt == 2:
                raise


def prepare():
    archive = ASSETS / 'downloads/ultimate_nature_pack_by_quaternius.zip'
    fetch(ARCHIVE_URL, archive, ARCHIVE_SHA256, 'sha256')
    sources = ASSETS / 'sources'
    with zipfile.ZipFile(archive) as package:
        for entry in package.infolist():
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or '..' in path.parts or '\\' in entry.filename:
                raise ValueError('Unsafe model archive path')
            # FBX is converted as geometry; never execute downloaded .blend scripts.
            if path.suffix.lower() != '.fbx' and path.name != 'License.txt':
                continue
            if entry.file_size > 30 * 1024 * 1024:
                raise ValueError('Oversized model entry')
            target = sources / 'quaternius' / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(package.read(entry))
    locks = json.loads((ROOT / 'configs/scene-model-sources.json').read_text())
    jobs = []
    for name, data in locks.items():
        target = sources / 'polyhaven' / name
        jobs.append((data['url'], target / (name + '.gltf'), data['md5']))
        for relative, item in data.get('include', {}).items():
            path = PurePosixPath(relative)
            if path.is_absolute() or '..' in path.parts or '\\' in relative:
                raise ValueError('Unsafe model dependency path')
            jobs.append((item['url'], target / path, item['md5']))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda args: fetch(*args), jobs))
    print('Verified source files; converting models with Blender', flush=True)
    subprocess.run(['blender', '--background', '--factory-startup', '--python', str(Path(__file__).resolve()), '--', '--convert'], check=True)


def convert():
    import bpy
    manifest = json.loads((ROOT / 'integrations/firephantom/firephantom/physics/library_manifest.json').read_text())
    nature = [r['id'] for r in manifest['models'] if r['source'] == 'Quaternius Ultimate Nature']
    props = json.loads((ROOT / 'configs/scene-model-sources.json').read_text())
    metadata_path = ASSETS / 'installed-models.json'
    installed = json.loads(metadata_path.read_text()) if metadata_path.is_file() else {}
    LIBRARY.mkdir(parents=True, exist_ok=True)
    for name in nature + list(props):
        source = ASSETS / 'sources' / ('quaternius/' + name + '.fbx' if name in nature else 'polyhaven/' + name + '/' + name + '.gltf')
        target = LIBRARY / (name + '.glb')
        if name in installed and installed[name].get('conversion_version')==2 and target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == installed[name]['sha256'] and triangle_count(target)<=50000:
            continue
        bpy.ops.object.select_all(action='SELECT')
        bpy.ops.object.delete(use_global=False)
        if name in nature:
            bpy.ops.import_scene.fbx(filepath=str(source), use_anim=False)
            # These solid-colour FBX meshes use legacy transparency fields that
            # Blender imports as Alpha=0. They are opaque polygon models.
            for material in bpy.data.materials:
                material.diffuse_color=(*material.diffuse_color[:3],1)
                if material.use_nodes:
                    for node in material.node_tree.nodes:
                        if node.type=='BSDF_PRINCIPLED':
                            alpha=node.inputs.get('Alpha')
                            if alpha:
                                for link in list(alpha.links):material.node_tree.links.remove(link)
                                alpha.default_value=1
        else:
            bpy.ops.import_scene.gltf(filepath=str(source))
        # Bound web-viewer cost and embed images in a single portable GLB.
        meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
        triangles = sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in meshes)
        if triangles > 45000:
            for obj in meshes:
                mod = obj.modifiers.new('Web model budget', 'DECIMATE')
                mod.ratio = 44000 / triangles
        for image in bpy.data.images:
            if image.size[0] > 512 or image.size[1] > 512:
                ratio = 512 / max(image.size)
                image.scale(max(1, int(image.size[0] * ratio)), max(1, int(image.size[1] * ratio)))
        temporary = LIBRARY / (name + '.installing.glb')
        bpy.ops.export_scene.gltf(filepath=str(temporary), export_format='GLB', export_animations=False, export_cameras=False, export_lights=False, export_apply=True)
        if triangle_count(temporary)>50000:
            raise ValueError('Converted model exceeds 50000 triangles: ' + name)
        if temporary.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Converted model exceeds 8 MiB: ' + name)
        # Keep original simplified assets for rollback, without overwriting history.
        if target.is_file() and name not in installed:
            backup = ASSETS / 'original-simplified' / target.name
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not backup.exists():
                backup.write_bytes(target.read_bytes())
        temporary.replace(target)
        installed[name] = {'conversion_version':2,'source': 'Quaternius Ultimate Nature' if name in nature else 'Poly Haven',
                           'license': 'CC0', 'source_url': 'https://quaternius.com/packs/ultimatenature.html' if name in nature else 'https://polyhaven.com/a/' + name,
                           'sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
                           'note': 'FBX/glTF converted to GLB; web mesh/texture budgets applied'}
        pending = metadata_path.with_suffix('.tmp')
        pending.write_text(json.dumps(installed, ensure_ascii=False, indent=2))
        pending.replace(metadata_path)
        print('Installed', name, flush=True)
        bpy.data.orphans_purge(do_recursive=True)
    print('Installed CC0 models:', len(installed), flush=True)


if __name__ == '__main__':
    convert() if '--convert' in sys.argv else prepare()
