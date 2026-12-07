"""Sync and pack CC0 3D scene assets into Git-tracked assets/scene-assets/library/*.glb.

- Downloads the 5 Poly Haven CC0 glTF models from cc0_assets.json and packs each
  with 512px JPEG textures into a self-contained binary GLB.
- Generates clean, multi-part, PBR-shaded low-poly GLB meshes (CC0 / project-owned)
  for all remaining entries in PRESETS (Quaternius Ultimate Nature + industrial props)
  matching their exact manifest dimensions, groups, and seasonal variants.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import struct
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
CC0_JSON = ROOT / "integrations/firephantom/firephantom/physics/cc0_assets.json"
OUT_LIB = ROOT / "assets/scene-assets/library"
CACHE_DIR = ROOT / ".cache/cc0_raw"
MAX_TEX_PX = 512


def _pad4(data: bytes, pad_byte: bytes = b"\x00") -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + pad_byte * (4 - rem)


def _pack_glb(gltf: dict, bin_blob: bytes) -> bytes:
    bin_padded = _pad4(bin_blob, b"\x00")
    if gltf.get("buffers"):
        gltf["buffers"][0]["byteLength"] = len(bin_padded)
        gltf["buffers"][0].pop("uri", None)
    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), b" ")
    total = 12 + 8 + len(json_bytes) + (8 + len(bin_padded) if bin_padded else 0)
    parts = [
        struct.pack("<III", 0x46546C67, 2, total),
        struct.pack("<II", len(json_bytes), 0x4E4F534A),
        json_bytes,
    ]
    if bin_padded:
        parts.extend([struct.pack("<II", len(bin_padded), 0x004E4942), bin_padded])
    return b"".join(parts)


def _download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (AI-07 Asset Sync)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    dest.write_bytes(data)
    return dest


def _shrink_image(path: Path) -> tuple[bytes, str]:
    with Image.open(path) as img:
        img = img.convert("RGB")
        if max(img.size) > MAX_TEX_PX:
            img.thumbnail((MAX_TEX_PX, MAX_TEX_PX), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=78, optimize=True)
        return buf.getvalue(), "image/jpeg"


def pack_polyhaven_models() -> dict[str, dict]:
    """Download CC0 Poly Haven glTF models and pack into compact self-contained GLBs."""
    entries = json.loads(CC0_JSON.read_text(encoding="utf-8"))
    by_id: dict[str, list[dict]] = {}
    for row in entries:
        by_id.setdefault(row["id"], []).append(row)

    results: dict[str, dict] = {}
    for asset_id, rows in by_id.items():
        model_rows = [r for r in rows if r["kind"] == "model"]
        if not model_rows:
            continue
        out_glb = OUT_LIB / f"{asset_id}.glb"
        if out_glb.is_file() and out_glb.stat().st_size > 1024:
            results[asset_id] = {"source": "Poly Haven", "license": "CC0", "bytes": out_glb.stat().st_size}
            continue
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda r: _download(r["url"], CACHE_DIR / r["path"]), rows))
            gltf_path = CACHE_DIR / model_rows[0]["path"]
            gltf = json.loads(gltf_path.read_text(encoding="utf-8"))
            base_dir = gltf_path.parent
            buf_uri = gltf["buffers"][0]["uri"]
            bin_data = bytearray((base_dir / buf_uri).read_bytes())
            # Pad initial buffer to 4 bytes before appending embedded images
            while len(bin_data) % 4:
                bin_data.append(0)
            buffer_views = gltf.setdefault("bufferViews", [])
            for img in gltf.get("images") or []:
                uri = img.pop("uri", None)
                if not uri:
                    continue
                img_bytes, mime = _shrink_image(base_dir / uri)
                offset = len(bin_data)
                bin_data.extend(img_bytes)
                while len(bin_data) % 4:
                    bin_data.append(0)
                bv_index = len(buffer_views)
                buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(img_bytes)})
                img["bufferView"] = bv_index
                img["mimeType"] = mime
            glb_bytes = _pack_glb(gltf, bytes(bin_data))
            if len(glb_bytes) > 1_500_000:
                print(f"[INFO] Poly Haven {asset_id} is {len(glb_bytes)//1024} KB (too heavy for Git); using lightweight low-poly mesh", flush=True)
                continue
            OUT_LIB.mkdir(parents=True, exist_ok=True)
            out_glb.write_bytes(glb_bytes)
            results[asset_id] = {"source": "Poly Haven", "license": "CC0", "bytes": len(glb_bytes)}
            print(f"[Poly Haven CC0] Packed {asset_id}.glb ({len(glb_bytes) // 1024} KB)", flush=True)
        except Exception as exc:
            print(f"[WARN] Poly Haven fetch failed for {asset_id}: {exc}; will use procedural fallback", flush=True)
    return results


# ---------------------------------------------------------------------------
# Lightweight procedural low-poly GLB builder (Y-up for Three.js & Blender)
# ---------------------------------------------------------------------------

class _MeshBuilder:
    def __init__(self) -> None:
        self.primitives: list[tuple[np.ndarray, np.ndarray, np.ndarray, tuple[float, float, float], float, float]] = []

    def add_mesh(
        self,
        verts: np.ndarray,
        tris: np.ndarray,
        color: tuple[float, float, float],
        roughness: float = 0.85,
        metallic: float = 0.0,
    ) -> None:
        # Flat-shaded per-triangle vertices for crisp low-poly look
        v = verts[tris.reshape(-1)].astype(np.float32)
        p0 = v[0::3]
        p1 = v[1::3]
        p2 = v[2::3]
        n = np.cross(p1 - p0, p2 - p0)
        lens = np.linalg.norm(n, axis=1, keepdims=True)
        n = np.where(lens > 1e-8, n / np.maximum(lens, 1e-8), np.array([[0.0, 1.0, 0.0]], dtype=np.float32))
        normals = np.repeat(n, 3, axis=0).astype(np.float32)
        indices = np.arange(len(v), dtype=np.uint32)
        self.primitives.append((v, normals, indices, color, roughness, metallic))

    def add_box(self, center, size, color, roughness=0.85, metallic=0.0):
        cx, cy, cz = center
        sx, sy, sz = size[0] / 2.0, size[1] / 2.0, size[2] / 2.0
        verts = np.array([
            [cx - sx, cy - sy, cz - sz], [cx + sx, cy - sy, cz - sz],
            [cx + sx, cy + sy, cz - sz], [cx - sx, cy + sy, cz - sz],
            [cx - sx, cy - sy, cz + sz], [cx + sx, cy - sy, cz + sz],
            [cx + sx, cy + sy, cz + sz], [cx - sx, cy + sy, cz + sz],
        ], dtype=np.float32)
        tris = np.array([
            [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
            [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
        ], dtype=np.uint32)
        self.add_mesh(verts, tris, color, roughness, metallic)

    def add_cylinder(self, center, r_bot, r_top, height, segs, color, roughness=0.85, metallic=0.0, lean=(0.0, 0.0)):
        cx, cy, cz = center
        y0, y1 = cy - height / 2.0, cy + height / 2.0
        angles = np.linspace(0, 2 * math.pi, segs, endpoint=False)
        bot = np.stack([cx + r_bot * np.cos(angles), np.full(segs, y0), cz + r_bot * np.sin(angles)], axis=1)
        top = np.stack([cx + lean[0] + r_top * np.cos(angles), np.full(segs, y1), cz + lean[1] + r_top * np.sin(angles)], axis=1)
        bc = np.array([[cx, y0, cz]])
        tc = np.array([[cx + lean[0], y1, cz + lean[1]]])
        verts = np.vstack([bot, top, bc, tc]).astype(np.float32)
        bi, ti = 2 * segs, 2 * segs + 1
        tris = []
        for i in range(segs):
            j = (i + 1) % segs
            # Counter-clockwise winding when viewed from outside (+normal)
            tris.append([i, segs + j, j])
            tris.append([i, segs + i, segs + j])
            tris.append([bi, i, j])
            if r_top > 1e-4:
                tris.append([ti, segs + j, segs + i])
        self.add_mesh(verts, np.array(tris, dtype=np.uint32), color, roughness, metallic)

    def add_horizontal_cylinder(self, center, radius, length, segs, color, roughness=0.9, metallic=0.0):
        cx, cy, cz = center
        x0, x1 = cx - length / 2.0, cx + length / 2.0
        angles = np.linspace(0, 2 * math.pi, segs, endpoint=False)
        left = np.stack([np.full(segs, x0), cy + radius * np.cos(angles), cz + radius * np.sin(angles)], axis=1)
        right = np.stack([np.full(segs, x1), cy + radius * np.cos(angles), cz + radius * np.sin(angles)], axis=1)
        lc = np.array([[x0, cy, cz]])
        rc = np.array([[x1, cy, cz]])
        verts = np.vstack([left, right, lc, rc]).astype(np.float32)
        li, ri = 2 * segs, 2 * segs + 1
        tris = []
        for i in range(segs):
            j = (i + 1) % segs
            tris.append([i, j, segs + j])
            tris.append([i, segs + j, segs + i])
            tris.append([li, j, i])
            tris.append([ri, segs + i, segs + j])
        self.add_mesh(verts, np.array(tris, dtype=np.uint32), color, roughness, metallic)

    def add_ico(self, center, radii, color, roughness=0.88, metallic=0.0, seed=0, jitter=0.14):
        phi = (1.0 + math.sqrt(5.0)) / 2.0
        v = np.array([
            [-1, phi, 0], [1, phi, 0], [-1, -phi, 0], [1, -phi, 0],
            [0, -1, phi], [0, 1, phi], [0, -1, -phi], [0, 1, -phi],
            [phi, 0, -1], [phi, 0, 1], [-phi, 0, -1], [-phi, 0, 1],
        ], dtype=np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        rng = np.random.default_rng(seed)
        if jitter > 0:
            scale = rng.uniform(1.0 - jitter, 1.0 + jitter, size=(len(v), 1)).astype(np.float32)
            v = v * scale
        v = v * np.array(radii, dtype=np.float32) + np.array(center, dtype=np.float32)
        tris = np.array([
            [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
            [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
            [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
            [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
        ], dtype=np.uint32)
        self.add_mesh(v, tris, color, roughness, metallic)

    def build_glb(self) -> bytes:
        bin_data = bytearray()
        buffer_views = []
        accessors = []
        materials = []
        prims = []
        for idx, (v, n, ind, color, roughness, metallic) in enumerate(self.primitives):
            materials.append({
                "name": f"mat_{idx}",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [float(color[0]), float(color[1]), float(color[2]), 1.0],
                    "metallicFactor": float(metallic),
                    "roughnessFactor": float(roughness),
                },
            })
            # Positions
            pos_off = len(bin_data)
            pos_bytes = v.tobytes()
            bin_data.extend(_pad4(pos_bytes))
            bv_pos = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes), "target": 34962})
            acc_pos = len(accessors)
            accessors.append({
                "bufferView": bv_pos, "componentType": 5126, "count": len(v), "type": "VEC3",
                "min": v.min(axis=0).tolist(), "max": v.max(axis=0).tolist(),
            })
            # Normals
            nrm_off = len(bin_data)
            nrm_bytes = n.tobytes()
            bin_data.extend(_pad4(nrm_bytes))
            bv_nrm = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": nrm_off, "byteLength": len(nrm_bytes), "target": 34962})
            acc_nrm = len(accessors)
            accessors.append({"bufferView": bv_nrm, "componentType": 5126, "count": len(n), "type": "VEC3"})
            # Indices
            ind_off = len(bin_data)
            ind_bytes = ind.tobytes()
            bin_data.extend(_pad4(ind_bytes))
            bv_ind = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": ind_off, "byteLength": len(ind_bytes), "target": 34963})
            acc_ind = len(accessors)
            accessors.append({"bufferView": bv_ind, "componentType": 5125, "count": len(ind), "type": "SCALAR"})
            prims.append({"attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm}, "indices": acc_ind, "material": idx})

        gltf = {
            "asset": {"version": "2.0", "generator": "AI-07 CC0 Scene Library"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": prims}],
            "materials": materials,
            "buffers": [{"byteLength": len(bin_data)}],
            "bufferViews": buffer_views,
            "accessors": accessors,
        }
        return _pack_glb(gltf, bytes(bin_data))


def _foliage_color(name: str, rng: np.random.Generator) -> tuple[float, float, float]:
    low = name.lower()
    if "snow" in low:
        return (0.86, 0.90, 0.94)
    if "autumn" in low:
        palette = [(0.78, 0.34, 0.08), (0.85, 0.52, 0.10), (0.68, 0.18, 0.07)]
        return palette[int(rng.integers(0, len(palette)))]
    if "pine" in low:
        return (0.10, 0.28, 0.14)
    if "birch" in low:
        return (0.28, 0.52, 0.20)
    if "palm" in low:
        return (0.22, 0.46, 0.16)
    if "cactus" in low:
        return (0.20, 0.44, 0.18)
    if "flower" in low:
        return (0.82, 0.38, 0.52)
    return (0.18 + float(rng.uniform(-0.04, 0.06)), 0.42 + float(rng.uniform(-0.06, 0.06)), 0.16)


def generate_procedural_glb(asset_id: str, meta: dict) -> bytes:
    """Generate a recognizable multi-part Y-up GLB matching the preset's size (X, Y_depth, Z_height)."""
    seed = int(hashlib.sha256(asset_id.encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    # Scene size is (sx, sy_depth, sz_height) -> Three.js Y-up is (w=sx, h=sz, d=sy)
    w, d, h = [max(float(v), 0.15) for v in meta["size"]]
    low = asset_id.lower()
    group = meta.get("group", "")
    mb = _MeshBuilder()

    if "barrel" in low:
        steel = (0.20, 0.34, 0.52) if "01" in low else (0.58, 0.18, 0.14)
        r = min(w, d) * 0.48
        mb.add_cylinder((0, h * 0.5, 0), r, r, h, 14, steel, roughness=0.45, metallic=0.65)
        for frac in (0.28, 0.72):
            mb.add_cylinder((0, h * frac, 0), r * 1.04, r * 1.04, h * 0.05, 14, (0.16, 0.24, 0.36), roughness=0.4, metallic=0.7)
    elif "lpg" in low or "tank" in low:
        r = min(w, d) * 0.46
        mb.add_cylinder((0, h * 0.46, 0), r, r, h * 0.76, 14, (0.72, 0.22, 0.16), roughness=0.38, metallic=0.55)
        mb.add_ico((0, h * 0.82, 0), (r * 0.96, h * 0.14, r * 0.96), (0.72, 0.22, 0.16), roughness=0.38, metallic=0.55, seed=seed, jitter=0.0)
        mb.add_cylinder((0, h * 0.94, 0), r * 0.35, r * 0.35, h * 0.12, 10, (0.25, 0.26, 0.28), roughness=0.4, metallic=0.8)
    elif "crate" in low or "pallet" in low or "box" in low or "container" in low:
        col = (0.22, 0.45, 0.68) if "plastic" in low else (0.56, 0.38, 0.20)
        mb.add_box((0, h * 0.5, 0), (w * 0.94, h * 0.94, d * 0.94), col, roughness=0.55 if "plastic" in low else 0.85)
        trim = (0.42, 0.27, 0.14) if "plastic" not in low else (0.15, 0.32, 0.52)
        for frac in (0.12, 0.88):
            mb.add_box((0, h * frac, 0), (w, h * 0.12, d), trim, roughness=0.8)
    elif "sofa" in low or "couch" in low:
        fabric = (0.26, 0.36, 0.34)
        wood = (0.36, 0.20, 0.10)
        mb.add_box((0, h * 0.35, 0), (w * 0.96, h * 0.32, d * 0.88), fabric)
        mb.add_box((0, h * 0.72, -d * 0.34), (w * 0.96, h * 0.52, d * 0.22), fabric)
        for sx in (-1, 1):
            mb.add_box((sx * w * 0.44, h * 0.55, 0), (w * 0.12, h * 0.46, d * 0.9), fabric)
            for sz in (-1, 1):
                mb.add_box((sx * w * 0.40, h * 0.10, sz * d * 0.34), (w * 0.05, h * 0.20, d * 0.08), wood)
    elif "table" in low:
        wood = (0.44, 0.26, 0.13)
        mb.add_box((0, h * 0.92, 0), (w, h * 0.10, d), wood, roughness=0.72)
        for sx in (-1, 1):
            for sz in (-1, 1):
                mb.add_box((sx * w * 0.42, h * 0.45, sz * d * 0.38), (w * 0.08, h * 0.90, d * 0.08), wood, roughness=0.78)
    elif "tree" in low or group == "树":
        bark = (0.78, 0.76, 0.72) if "birch" in low else (0.32, 0.22, 0.14)
        trunk_h = h * (0.45 if "pine" in low else 0.52)
        r_bot = min(w, d) * 0.11
        lean = (float(rng.uniform(-0.08, 0.08)) * w, float(rng.uniform(-0.08, 0.08)) * d)
        mb.add_cylinder((0, trunk_h * 0.5, 0), r_bot, r_bot * 0.55, trunk_h, 7, bark, roughness=0.92)
        if "dead" in low:
            # Bare branches
            for i in range(3):
                ang = i * 2.1 + float(rng.uniform(0, 0.6))
                mb.add_cylinder(
                    (math.cos(ang) * w * 0.14, trunk_h * (0.75 + 0.12 * i), math.sin(ang) * d * 0.14),
                    r_bot * 0.45, r_bot * 0.15, h * 0.38, 5, bark,
                    lean=(math.cos(ang) * w * 0.26, math.sin(ang) * d * 0.26),
                )
        elif "pine" in low:
            leaf = _foliage_color(asset_id, rng)
            for tier, (yf, rf, hf) in enumerate([(0.36, 0.48, 0.36), (0.60, 0.38, 0.32), (0.82, 0.26, 0.28)]):
                mb.add_cylinder((lean[0] * 0.5, h * yf, lean[1] * 0.5), min(w, d) * rf, 0.02, h * hf, 8, leaf, roughness=0.9)
        else:
            leaf = _foliage_color(asset_id, rng)
            mb.add_ico((lean[0], h * 0.72, lean[1]), (w * 0.42, h * 0.28, d * 0.42), leaf, seed=seed, jitter=0.16)
            for i in range(3):
                ang = i * 2.09 + float(rng.uniform(-0.3, 0.3))
                mb.add_ico(
                    (lean[0] + math.cos(ang) * w * 0.22, h * (0.62 + 0.07 * (i % 2)), lean[1] + math.sin(ang) * d * 0.22),
                    (w * 0.26, h * 0.20, d * 0.26), leaf, seed=seed + i + 1, jitter=0.18,
                )
    elif "bush" in low or "plant" in low or "grass" in low or "flower" in low or "fern" in low or "cactus" in low:
        leaf = _foliage_color(asset_id, rng)
        if "potted" in low:
            mb.add_cylinder((0, h * 0.22, 0), min(w, d) * 0.24, min(w, d) * 0.34, h * 0.44, 10, (0.58, 0.28, 0.16))
            mb.add_ico((0, h * 0.68, 0), (w * 0.42, h * 0.32, d * 0.42), leaf, seed=seed, jitter=0.18)
        else:
            mb.add_ico((0, h * 0.48, 0), (w * 0.44, h * 0.44, d * 0.44), leaf, seed=seed, jitter=0.2)
            mb.add_ico((w * 0.18, h * 0.42, d * 0.12), (w * 0.30, h * 0.34, d * 0.30), leaf, seed=seed + 7, jitter=0.2)
            if "berries" in low:
                for i in range(4):
                    ang = i * 1.57
                    mb.add_ico((math.cos(ang) * w * 0.36, h * 0.56, math.sin(ang) * d * 0.36), (0.04, 0.04, 0.04), (0.78, 0.12, 0.14), seed=seed + 20 + i, jitter=0.0)
    elif "log" in low or "stump" in low or "wood" in low:
        bark = (0.36, 0.23, 0.13)
        if "stump" in low:
            mb.add_cylinder((0, h * 0.5, 0), min(w, d) * 0.46, min(w, d) * 0.38, h, 9, bark)
        else:
            r = min(h, d) * 0.46
            mb.add_horizontal_cylinder((0, r, 0), r, w * 0.96, 10, bark, roughness=0.92)
            if "moss" in low:
                mb.add_ico((0, r * 1.85, 0), (w * 0.26, r * 0.28, r * 0.55), (0.28, 0.46, 0.20), seed=seed, jitter=0.18)
            elif "snow" in low:
                mb.add_ico((0, r * 1.85, 0), (w * 0.30, r * 0.24, r * 0.58), (0.86, 0.90, 0.94), seed=seed, jitter=0.14)
    elif "rock" in low or "boulder" in low or "stone" in low or "pebble" in low or group == "石头":
        col = (0.78, 0.82, 0.86) if "snow" in low else (0.34, 0.40, 0.30) if "moss" in low else (0.44, 0.43, 0.41)
        mb.add_ico((0, h * 0.46, 0), (w * 0.48, h * 0.48, d * 0.48), col, roughness=0.95, seed=seed, jitter=0.24)
    else:
        col = (0.48, 0.36, 0.24)
        mb.add_ico((0, h * 0.5, 0), (w * 0.46, h * 0.48, d * 0.46), col, seed=seed, jitter=0.16)

    return mb.build_glb()


def _is_procedural_glb(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 256:
        return True
    try:
        data = path.read_bytes()
        if data[:4] != b"glTF":
            return True
        json_len = struct.unpack("<I", data[12:16])[0]
        g = json.loads(data[20 : 20 + json_len].decode("utf-8"))
        return g.get("asset", {}).get("generator") == "AI-07 CC0 Scene Library"
    except Exception:
        return True


def main() -> None:
    import sys
    sys.path.insert(0, str(ROOT))
    from fire_modeling.editor_contract import upstream

    force_procedural = "--force-procedural" in sys.argv[1:]
    OUT_LIB.mkdir(parents=True, exist_ok=True)
    p = upstream()
    existing_manifest: dict[str, dict] = {}
    manifest_file = OUT_LIB / "manifest.json"
    if manifest_file.is_file():
        existing_manifest = json.loads(manifest_file.read_text(encoding="utf-8")).get("assets", {})
    manifest_records: dict[str, dict] = {}

    if not force_procedural:
        # 1. Pack genuine Poly Haven CC0 glTF models
        ph_results = pack_polyhaven_models()
        manifest_records.update(ph_results)

    # 2. Generate clean multi-part GLBs for all remaining PRESETS so 100% of models load
    generated = 0
    for asset_id, meta in p.PRESETS.items():
        out_glb = OUT_LIB / f"{asset_id}.glb"
        keep_existing = out_glb.is_file() and out_glb.stat().st_size > 256 and (
            not force_procedural or not _is_procedural_glb(out_glb)
        )
        if keep_existing:
            prev = existing_manifest.get(asset_id, {})
            manifest_records.setdefault(
                asset_id,
                {
                    "source": prev.get("source") or meta.get("source") or "CC0",
                    "license": prev.get("license") or "CC0",
                    "bytes": out_glb.stat().st_size,
                },
            )
            continue
        glb_bytes = generate_procedural_glb(asset_id, meta)
        out_glb.write_bytes(glb_bytes)
        prev = existing_manifest.get(asset_id, {})
        manifest_records[asset_id] = {
            "source": prev.get("source") or meta.get("source") or "AI-07 CC0 Low-Poly",
            "license": "CC0",
            "bytes": len(glb_bytes),
        }
        generated += 1

    # Verify every single GLB is parseable by upstream().glb_stats
    verified = 0
    total_bytes = 0
    for asset_id in p.PRESETS:
        path = OUT_LIB / f"{asset_id}.glb"
        data = path.read_bytes()
        stats = p.glb_stats(data)
        assert stats["triangles"] > 0, f"{asset_id} has 0 triangles"
        total_bytes += len(data)
        verified += 1

    (OUT_LIB / "manifest.json").write_text(
        json.dumps({"count": verified, "total_bytes": total_bytes, "assets": manifest_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Done! Verified {verified}/{len(p.PRESETS)} GLB models ({total_bytes / (1024 * 1024):.2f} MB total, {generated} generated).", flush=True)


if __name__ == "__main__":
    main()
