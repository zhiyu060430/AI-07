"""Blender-side FDS-guided Mantaflow photorealistic renderer.

FDS computes pure physics (3D temperature/soot/HRRPUV + HRR curve -> fds_features.json).
Blender builds a photorealistic PBR + glTF + Mantaflow scene driven by those FDS
physical features, sharing fluid bake caches across viewpoints/timestamps for the
same (FDS case, weather), and exporting RGB + flame mask + smoke mask + depth.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import sys


WARMUP_FRAMES = 12
SIM_FRAMES = 16


def _textured_material(
    bpy, name: str, color: tuple[float, float, float], texture_path: str, surfaces: list
):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.78
    tint = nodes.new("ShaderNodeHueSaturation")
    tint.inputs["Color"].default_value = (*color, 1.0)
    if texture_path and Path(texture_path).is_file():
        img = bpy.data.images.load(texture_path)
        tex = nodes.new("ShaderNodeTexImage")
        tex.image = img
        links.new(tex.outputs["Color"], tint.inputs["Color"])
    links.new(tint.outputs["Color"], shader.inputs["Base Color"])
    roughness = shader.inputs["Roughness"]
    surfaces.append({"tint": tint, "roughness": roughness, "dry": float(roughness.default_value)})
    return mat


def _apply_weather_surface(weather: str, surfaces: list, snow_objects: list):
    wet = weather == "rain"
    for item in surfaces:
        item["tint"].inputs["Value"].default_value = 0.55 if wet else 1.0
        item["roughness"].default_value = 0.14 if wet else item["dry"]
    for obj in snow_objects:
        obj.hide_render = weather != "snow"


def _gas_material(bpy, smoke_color: tuple[float, float, float]):
    """Photorealistic 1100K-2800K blackbody flame + charcoal smoke volume shader."""
    mat = bpy.data.materials.new(name="FDS_Mantaflow_Gas")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    volume = nodes.new("ShaderNodeVolumePrincipled")
    volume.inputs["Density"].default_value = 3.6
    volume.inputs["Density Attribute"].default_value = "density"
    volume.inputs["Color"].default_value = (*smoke_color, 1.0)
    volume.inputs["Absorption Color"].default_value = (0.13, 0.12, 0.12, 1.0)
    volume.inputs["Anisotropy"].default_value = 0.28
    volume.inputs["Blackbody Tint"].default_value = (1.0, 0.76, 0.48, 1.0)
    volume.inputs["Temperature Attribute"].default_value = ""

    flame = nodes.new("ShaderNodeAttribute")
    flame.attribute_name = "flame"
    tmap = nodes.new("ShaderNodeMapRange")
    tmap.interpolation_type = "SMOOTHSTEP"
    tmap.clamp = True
    tmap.inputs["From Min"].default_value = 0.08
    tmap.inputs["From Max"].default_value = 0.95
    tmap.inputs["To Min"].default_value = 1100.0
    tmap.inputs["To Max"].default_value = 2850.0
    links.new(flame.outputs["Fac"], tmap.inputs["Value"])
    links.new(tmap.outputs["Result"], volume.inputs["Temperature"])

    shaped = nodes.new("ShaderNodeMath")
    shaped.operation = "POWER"
    shaped.inputs[1].default_value = 1.75
    links.new(flame.outputs["Fac"], shaped.inputs[0])
    gain = nodes.new("ShaderNodeMath")
    gain.operation = "MULTIPLY"
    gain.inputs[1].default_value = 8.5
    links.new(shaped.outputs["Value"], gain.inputs[0])
    links.new(gain.outputs["Value"], volume.inputs["Blackbody Intensity"])
    links.new(volume.outputs["Volume"], output.inputs["Volume"])
    return mat


def _ceiling_smoke_material(bpy, density: float):
    """Turbulent upper-room smoke layer driven by FDS smoke_layer_height & extinction."""
    mat = bpy.data.materials.new(name="FDS_Ceiling_Smoke_Layer")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    vol = nodes.new("ShaderNodeVolumePrincipled")
    vol.inputs["Color"].default_value = (0.16, 0.16, 0.17, 1.0)
    vol.inputs["Absorption Color"].default_value = (0.12, 0.12, 0.13, 1.0)
    vol.inputs["Anisotropy"].default_value = 0.2

    texcoord = nodes.new("ShaderNodeTexCoord")
    sep = nodes.new("ShaderNodeSeparateXYZ")
    links.new(texcoord.outputs["Generated"], sep.inputs["Vector"])
    grad = nodes.new("ShaderNodeMapRange")
    grad.interpolation_type = "SMOOTHSTEP"
    grad.clamp = True
    grad.inputs["From Min"].default_value = 0.0
    grad.inputs["From Max"].default_value = 0.35
    grad.inputs["To Min"].default_value = 0.0
    grad.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Z"], grad.inputs["Value"])

    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 3.2
    noise.inputs["Detail"].default_value = 5.0
    noise.inputs["Roughness"].default_value = 0.65
    links.new(texcoord.outputs["Object"], noise.inputs["Vector"])
    nrange = nodes.new("ShaderNodeMapRange")
    nrange.clamp = True
    nrange.inputs["From Min"].default_value = 0.25
    nrange.inputs["From Max"].default_value = 0.78
    nrange.inputs["To Min"].default_value = 0.35
    nrange.inputs["To Max"].default_value = 1.35
    links.new(noise.outputs["Fac"], nrange.inputs["Value"])

    m1 = nodes.new("ShaderNodeMath")
    m1.operation = "MULTIPLY"
    links.new(grad.outputs["Result"], m1.inputs[0])
    links.new(nrange.outputs["Result"], m1.inputs[1])
    m2 = nodes.new("ShaderNodeMath")
    m2.operation = "MULTIPLY"
    m2.inputs[1].default_value = float(density)
    links.new(m1.outputs[0], m2.inputs[0])
    links.new(m2.outputs[0], vol.inputs["Density"])
    links.new(vol.outputs["Volume"], output.inputs["Volume"])
    return mat


def _add_fluid_collider(obj):
    mod = obj.modifiers.new("fluid_collider", "FLUID")
    mod.fluid_type = "EFFECTOR"
    mod.effector_settings.effector_type = "COLLISION"
    mod.effector_settings.surface_distance = 0.0


def _match_emitter_to_fuels(
    emitter: dict, fuel_objects: list[dict], margin: float = 0.08
) -> list[dict]:
    """Match an FDS active fire zone to combustible scene objects whose volume overlaps the fire core."""
    if not fuel_objects:
        return []
    bounds = emitter.get("bounds_m")
    if not bounds or len(bounds) != 6:
        return []
    bx0, bx1, by0, by1, bz0, bz1 = [float(v) for v in bounds]
    loc = emitter.get("location") or [(bx0 + bx1) / 2, (by0 + by1) / 2, bz0]
    # Focus vertical matching on the lower combustion core so upper plume tails do not
    # ignite uninvolved objects sitting above a burning fuel unless their lower bulk overlaps.
    core_z_max = min(bz1, max(bz0 + 0.55, float(loc[2]) + 0.65))
    matched = []
    for fuel in fuel_objects:
        lo = fuel["lo"]
        hi = fuel["hi"]
        ix = max(0.0, min(bx1 + margin, hi[0]) - max(bx0 - margin, lo[0]))
        iy = max(0.0, min(by1 + margin, hi[1]) - max(by0 - margin, lo[1]))
        iz = max(0.0, min(core_z_max, hi[2]) - max(bz0, lo[2]))
        inter_vol = ix * iy * iz
        if inter_vol <= 0.0:
            continue
        fuel_vol = max(
            1e-6,
            (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2]),
        )
        overlap_ratio = inter_vol / fuel_vol
        if overlap_ratio >= 0.15 or (overlap_ratio >= 0.08 and inter_vol >= 0.04):
            matched.append((overlap_ratio, inter_vol, fuel))
    matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in matched]


def _create_surface_emitter_object(bpy, scene, name: str, fuels: list[dict]):
    """Build a hidden world-space mesh combining the matched combustible objects' geometry."""
    import bmesh

    bpy.context.view_layer.update()
    bm = bmesh.new()
    for fuel in fuels:
        for src in fuel.get("meshes") or []:
            if src.type != "MESH" or src.data is None:
                continue
            mesh_copy = src.data.copy()
            try:
                mesh_copy.transform(src.matrix_world)
                bm.from_mesh(mesh_copy)
            finally:
                bpy.data.meshes.remove(mesh_copy)
    if len(bm.verts) == 0:
        bm.free()
        return None
    flow_mesh = bpy.data.meshes.new(name)
    bm.to_mesh(flow_mesh)
    bm.free()
    flow_obj = bpy.data.objects.new(name, flow_mesh)
    scene.collection.objects.link(flow_obj)
    flow_obj.hide_render = True
    return flow_obj


def _ember_particles(bpy, scene, emitters: list[dict], warmup: int, total_frames: int):
    """Hot embers and ash rising from active FDS fire zones, tagged with ember AOV."""
    if not emitters:
        return []
    import bmesh

    templates = {}
    for kind, radius, color, emission in (
        ("ember", 0.012, (1.0, 0.35, 0.05), 16.0),
        ("ash", 0.016, (0.26, 0.25, 0.24), 0.5),
    ):
        mesh = bpy.data.meshes.new(f"speck_{kind}")
        bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=1, radius=radius)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(f"speck_{kind}", mesh)
        scene.collection.objects.link(obj)
        obj.location = (0.0, 0.0, -1000.0)
        mat = bpy.data.materials.new(f"mat_{kind}")
        mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        ec = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
        if ec is not None:
            ec.default_value = (*color, 1.0)
        es = bsdf.inputs.get("Emission Strength")
        if es is not None:
            es.default_value = emission
        val = nodes.new("ShaderNodeValue")
        val.outputs[0].default_value = 1.0
        aov = nodes.new("ShaderNodeOutputAOV")
        aov.name = "ember"
        aov.aov_name = "ember"
        links.new(val.outputs["Value"], aov.inputs["Value"])
        obj.data.materials.append(mat)
        templates[kind] = obj

    created = []
    for idx, em in enumerate(emitters[:3]):
        loc = em["location"]
        fp = em.get("footprint_xy") or [0.28, 0.28]
        bpy.ops.mesh.primitive_cube_add(
            location=(loc[0], loc[1], loc[2] + 0.12),
            scale=(max(0.12, float(fp[0]) * 0.4), max(0.12, float(fp[1]) * 0.4), 0.06),
        )
        host = bpy.context.active_object
        host.name = f"fds_embers_{idx}"
        host.show_instancer_for_render = False
        host.show_instancer_for_viewport = False
        host.visible_shadow = False
        for kind, count, rise, grav in (("ember", 36, 2.2, 0.28), ("ash", 28, 1.1, 0.85)):
            bpy.context.view_layer.objects.active = host
            bpy.ops.object.particle_system_add()
            ps = host.particle_systems[-1].settings
            ps.frame_start = warmup
            ps.frame_end = total_frames
            ps.lifetime = max(6, total_frames - warmup)
            ps.count = count
            ps.emit_from = "VOLUME"
            ps.object_align_factor = (0.0, 0.0, rise)
            ps.factor_random = 0.65
            ps.drag_factor = 0.18
            ps.brownian_factor = 0.4
            ps.effector_weights.gravity = grav
            ps.effector_weights.wind = 1.1
            ps.render_type = "OBJECT"
            ps.instance_object = templates[kind]
            ps.particle_size = 0.7
            ps.size_random = 0.45
        created.append(host)
    return created


def _precipitation_particles(
    bpy,
    scene,
    weather: str,
    domain: tuple[float, float, float],
    wind_xy: list[float],
    total_frames: int,
):
    if weather not in {"rain", "snow"}:
        return None
    import bmesh

    lx, ly, lz = domain
    mesh = bpy.data.meshes.new(f"drop_{weather}")
    bm = bmesh.new()
    if weather == "rain":
        bmesh.ops.create_cone(
            bm, cap_ends=True, segments=4, radius1=0.004, radius2=0.004, depth=0.26
        )
    else:
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.009)
    bm.to_mesh(mesh)
    bm.free()
    drop = bpy.data.objects.new(f"drop_{weather}", mesh)
    scene.collection.objects.link(drop)
    drop.location = (0.0, 0.0, -1000.0)
    mat = bpy.data.materials.new(f"mat_{weather}")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (
        (0.72, 0.78, 0.86, 1.0) if weather == "rain" else (0.93, 0.94, 0.96, 1.0)
    )
    bsdf.inputs["Alpha"].default_value = 0.45 if weather == "rain" else 1.0
    # Fade drops near camera (<1.5m) so none blot out the lens.
    cam_data = nodes.new("ShaderNodeCameraData")
    near = nodes.new("ShaderNodeMapRange")
    near.clamp = True
    near.inputs["From Min"].default_value = 1.0
    near.inputs["From Max"].default_value = 2.0
    links.new(cam_data.outputs["View Distance"], near.inputs["Value"])
    clear = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(near.outputs["Result"], mix.inputs["Fac"])
    links.new(clear.outputs["BSDF"], mix.inputs[1])
    links.new(bsdf.outputs["BSDF"], mix.inputs[2])
    links.new(mix.outputs["Shader"], nodes.get("Material Output").inputs["Surface"])
    drop.data.materials.append(mat)

    bpy.ops.mesh.primitive_cube_add(
        location=(lx / 2, ly / 2, lz / 2), scale=(lx / 2, ly / 2, lz / 2)
    )
    emitter = bpy.context.active_object
    emitter.name = f"precip_{weather}"
    emitter.show_instancer_for_render = False
    emitter.show_instancer_for_viewport = False
    emitter.visible_shadow = False
    bpy.ops.object.particle_system_add()
    ps = emitter.particle_systems[-1].settings
    ps.frame_start = 1
    ps.frame_end = total_frames
    ps.lifetime = max(4, WARMUP_FRAMES)
    ps.count = int(min(18000, max(600, lx * ly * lz * (14 if weather == "rain" else 10))))
    ps.emit_from = "VOLUME"
    ps.object_align_factor = (
        float(wind_xy[0]) * 0.25,
        float(wind_xy[1]) * 0.25,
        -6.5 if weather == "rain" else -1.2,
    )
    ps.factor_random = 0.15
    ps.drag_factor = 0.2 if weather == "rain" else 0.05
    ps.brownian_factor = 0.0 if weather == "rain" else 0.35
    ps.effector_weights.gravity = 1.0 if weather == "rain" else 0.16
    ps.render_type = "OBJECT"
    ps.instance_object = drop
    ps.particle_size = 1.0
    ps.size_random = 0.35
    return emitter


def _compute_gas_domain_bounds(emitters: list[dict], domain: tuple[float, float, float]):
    lx, ly, lz = domain
    if not emitters:
        return (lx / 2, ly / 2, lz / 2), (lx * 0.6, ly * 0.6, lz * 0.85)
    xs = [e["location"][0] for e in emitters]
    ys = [e["location"][1] for e in emitters]
    pad = 1.6
    x0 = max(0.05, min(xs) - pad)
    x1 = min(lx - 0.05, max(xs) + pad)
    y0 = max(0.05, min(ys) - pad)
    y1 = min(ly - 0.05, max(ys) + pad)
    z0 = 0.05
    z1 = max(z0 + 1.2, lz - 0.05)
    return ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), (
        max(1.2, x1 - x0),
        max(1.2, y1 - y0),
        z1 - z0,
    )


def main(job_path: str):
    import bpy
    from mathutils import Vector

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from fire_modeling.blender_adapter import configure_cycles
    from fire_modeling.fds_features import map_fds_to_mantaflow
    from fire_modeling.realistic_testpad import (
        apply_experimental_pad_ground,
        apply_sunny_daylight_world,
        build_bonfire_inner_emitter,
        build_realistic_bonfire_pit,
        enhance_untextured_props,
        fit_ground_to_camera,
        is_experimental_pad,
        uses_sunny_daylight,
    )
    from fire_modeling.synthesis_contracts import BASELINE, RenderProfile
    from fire_modeling.volume import load_frame_features

    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    if bpy.app.version < (3, 6, 0):
        raise RuntimeError("Use Blender 3.6 or newer")
    profile = RenderProfile.parse(job.get("profile") or BASELINE).to_dict()
    c = job["config"]
    out = Path(job["output"])
    out.mkdir(parents=True, exist_ok=True)

    volume_path = Path(job["volume"])
    frame_feature, case_features = load_frame_features(volume_path, c)
    mapping = map_fds_to_mantaflow(frame_feature, case_features, c, weather=job["weather"])
    # Use a case-level representative frame for Mantaflow domain/emitters so all timestamps
    # of the same (FDS case, weather) share one fluid bake cache instead of re-baking every frame.
    bake_frame = frame_feature
    if case_features and case_features.get("frames"):
        bake_frame = max(
            case_features["frames"],
            key=lambda f: (float(f.get("hrr_kw", 0.0)), int(f.get("active_fire_count", 0))),
        )
    bake_mapping = map_fds_to_mantaflow(bake_frame, case_features, c, weather=job["weather"])

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    compute_info = configure_cycles(bpy, scene)
    scene.cycles.samples = max(32, int(c.get("render_samples", 48)))
    scene.cycles.seed = int(job["seed"])
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 1
    scene.cycles.transmission_bounces = 1
    scene.cycles.volume_bounces = 2
    scene.render.resolution_x = int(c["width"])
    scene.render.resolution_y = int(c["height"])
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.fps = 12
    try:
        scene.view_settings.view_transform = "Filmic"
        scene.view_settings.look = "Medium High Contrast"
    except TypeError:
        scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = float(profile.get("exposure", 0.5))

    # World lighting modulated by scene type, weather, and FDS smoke dimming.
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get("Background")
    indoor = c.get("scene_type") == "indoor"
    dimming = float(mapping["ambient_dimming_factor"])
    sky_presets = {
        (True, "clear"): ((0.06, 0.07, 0.08), 0.14),
        (True, "fog"): ((0.08, 0.09, 0.10), 0.12),
        (True, "rain"): ((0.05, 0.06, 0.07), 0.11),
        (True, "snow"): ((0.07, 0.08, 0.09), 0.14),
        (False, "clear"): ((0.38, 0.52, 0.72), 0.36),
        (False, "fog"): ((0.42, 0.45, 0.48), 0.28),
        (False, "rain"): ((0.26, 0.29, 0.33), 0.22),
        (False, "snow"): ((0.58, 0.61, 0.66), 0.32),
    }
    sky_color, sky_strength = sky_presets.get((indoor, job["weather"]), ((0.2, 0.24, 0.3), 0.25))
    background.inputs["Color"].default_value = (*sky_color, 1.0)
    background.inputs["Strength"].default_value = sky_strength * dimming

    surfaces = []
    textures = {}
    editor = c.get("editor_scene")
    resolved = None
    custom_lights = []
    solids = []
    fuel_objects = []
    snow_objects = []
    lx, ly, lz = [float(v) for v in c["room_size_m"]]
    x, y = [float(v) for v in c["fire_center_m"]]

    if editor:
        from fire_modeling.editor_contract import resolved_scene, upstream

        editor, spec = resolved_scene(editor)
        p = upstream()
        resolved = p.layout_preview(
            editor["scenario"],
            editor["placements"],
            editor["origin_fuel"],
            origin=editor["origin"],
            cameras=editor["cameras"],
            gas_domain_override=editor["gas_domain"],
            viewpoints=editor["viewpoints"],
            lights=editor["lights"],
            simulation=editor["simulation"],
            structures=editor["structures"],
            domain=editor["domain"],
            frame_count=1,
        )
        layout = p.prepare(
            spec, editor["placements"], editor["origin_fuel"], resolved["gas_domain"]
        )
        textures = layout.get("textures") or {}

    wall_mat = _textured_material(
        bpy, "FDS_Wall_PBR", (0.20, 0.19, 0.18), textures.get("obstacle") or "", surfaces
    )
    tank_mat = _textured_material(
        bpy, "FDS_Tank_PBR", (0.34, 0.36, 0.38), textures.get("tank") or "", surfaces
    )
    floor_mat = _textured_material(
        bpy, "FDS_Floor_PBR", (0.14, 0.15, 0.16), textures.get("floor") or "", surfaces
    )

    def make_box(name: str, loc, dims, mat, collider=True):
        bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
        obj = bpy.context.object
        obj.name = name
        obj.dimensions = dims
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        obj.data.materials.append(mat)
        if collider:
            _add_fluid_collider(obj)
        return obj

    experimental_pad = is_experimental_pad(c, profile)
    sunny_daylight = uses_sunny_daylight(c, profile)

    camera_distance = float(profile.get("camera_distance_scale", 1.0))
    ground_scale = 1.0 if camera_distance == 1.0 else 4.0 * camera_distance
    ground_material = profile.get("ground_surface")
    if ground_material and not profile.get("camera_focal_mm"):
        ground_scale = max(8.0, ground_scale)
    if experimental_pad:
        ground_scale = max(8.0, ground_scale)
    floor = make_box(
        "floor",
        (lx / 2, ly / 2, -0.06),
        (ground_scale * lx, ground_scale * ly, 0.1),
        floor_mat,
        True,
    )
    if experimental_pad:
        apply_experimental_pad_ground(
            bpy,
            floor,
            (x, y),
            tuple(float(v) for v in c.get("fire_size_m", [0.8, 0.8])),
            weather=job["weather"],
        )
        build_realistic_bonfire_pit(
            bpy,
            scene,
            (x, y),
            tuple(float(v) for v in c.get("fire_size_m", [0.8, 0.8])),
            positive=bool(job["positive"]),
            seed=int(job["seed"]),
        )
    elif ground_material:
        terrain = floor_mat.copy()
        terrain.name = ground_material
        tn = terrain.node_tree.nodes
        tl = terrain.node_tree.links
        variation = tn.new("ShaderNodeTexNoise")
        variation.inputs["Scale"].default_value = (
            6.0 if ground_material == "weathered_pavement" else 8.0
        )
        variation.inputs["Detail"].default_value = 6.0
        colors = tn.new("ShaderNodeValToRGB")
        ramp = colors.color_ramp
        palette = (
            [
                (0.04, 0.038, 0.036, 1),
                (0.11, 0.105, 0.098, 1),
                (0.17, 0.16, 0.15, 1),
                (0.26, 0.25, 0.23, 1),
            ]
            if ground_material == "weathered_pavement"
            else [
                (0.04, 0.056, 0.02, 1),
                (0.10, 0.125, 0.045, 1),
                (0.16, 0.17, 0.08, 1),
                (0.24, 0.18, 0.095, 1),
            ]
        )
        ramp.elements[0].position = 0.18
        ramp.elements[0].color = palette[0]
        ramp.elements[1].position = 0.82
        ramp.elements[1].color = palette[3]
        ramp.elements.new(0.48).color = palette[1]
        ramp.elements.new(0.66).color = palette[2]
        tl.new(variation.outputs["Fac"], colors.inputs["Fac"])
        tl.new(colors.outputs["Color"], tn.get("Principled BSDF").inputs["Base Color"])
        floor.data.materials[0] = terrain

    if editor and resolved is not None:
        for box in spec.obstacles:
            if box.role == "ignition":
                continue
            a = box.xb
            solids.append((box.name, [a[0], a[2], a[4]], [a[1], a[3], a[5]]))
            mat = tank_mat if str(box.name).startswith("tank") else wall_mat
            make_box(
                box.name,
                ((a[0] + a[1]) / 2, (a[2] + a[3]) / 2, (a[4] + a[5]) / 2),
                (a[1] - a[0], a[3] - a[2], a[5] - a[4]),
                mat,
                True,
            )
            if job["weather"] == "snow" and a[5] < lz - 0.05:
                snow_mat = bpy.data.materials.get("snow_cap") or bpy.data.materials.new("snow_cap")
                snow_mat.use_nodes = True
                snow_mat.node_tree.nodes.get("Principled BSDF").inputs[
                    "Base Color"
                ].default_value = (0.88, 0.90, 0.94, 1.0)
                cap = make_box(
                    f"snow_{box.name}",
                    ((a[0] + a[1]) / 2, (a[2] + a[3]) / 2, a[5] + 0.015),
                    (a[1] - a[0], a[3] - a[2], 0.03),
                    snow_mat,
                    False,
                )
                snow_objects.append(cap)
        packages = p.normalize_placements(spec, editor["placements"], editor["origin_fuel"])
        for index, item in enumerate(packages):
            fuel_lo = [item["center"][k] - item["size"][k] / 2 for k in range(3)]
            fuel_hi = [item["center"][k] + item["size"][k] / 2 for k in range(3)]
            solids.append((f"object_{index}", fuel_lo, fuel_hi))
            path = Path(item["asset_path"]) if item["asset_path"] else None
            fuel_meshes = []
            if path and path.is_file():
                before = set(bpy.data.objects)
                bpy.ops.import_scene.gltf(filepath=str(path))
                objects = set(bpy.data.objects) - before
                meshes = [o for o in objects if o.type == "MESH"]
                if meshes:
                    points = [
                        o.matrix_world @ Vector(corner) for o in meshes for corner in o.bound_box
                    ]
                    lo = Vector(tuple(min(v[k] for v in points) for k in range(3)))
                    hi = Vector(tuple(max(v[k] for v in points) for k in range(3)))
                    group = bpy.data.objects.new(f"model_{index}", None)
                    scene.collection.objects.link(group)
                    for obj in objects:
                        if obj.parent not in objects:
                            obj.parent = group
                    group.scale = tuple(
                        item["size"][k] / max(hi[k] - lo[k], 1e-6) for k in range(3)
                    )
                    for obj in objects:
                        if obj.parent == group:
                            obj.location -= (lo + hi) / 2
                    group.location = item["center"]
                    group.rotation_euler[2] = item["yaw"]
                    fuel_meshes = meshes
            else:
                obj = make_box(f"fuel_box_{index}", item["center"], item["size"], wall_mat, False)
                obj.rotation_euler[2] = item["yaw"]
                fuel_meshes = [obj]
            if fuel_meshes:
                fuel_objects.append(
                    {
                        "index": index,
                        "name": str(item.get("name") or f"object_{index}"),
                        "lo": fuel_lo,
                        "hi": fuel_hi,
                        "center": [float(v) for v in item["center"]],
                        "size": [float(v) for v in item["size"]],
                        "meshes": fuel_meshes,
                    }
                )
        custom_lights = resolved["lights"]
    elif indoor:
        make_box("left_wall", (-0.06, ly / 2, lz / 2), (0.1, ly, lz), wall_mat, True)
        make_box("back_wall", (lx / 2, ly + 0.06, lz / 2), (lx, 0.1, lz), wall_mat, True)

    _apply_weather_surface(job["weather"], surfaces, snow_objects)
    if experimental_pad and fuel_objects:
        enhance_untextured_props(bpy, fuel_objects)

    # Mantaflow gas domain + FDS-driven spatio-temporal emitters + wind field (case-level bake).
    all_case_frames = (case_features or {}).get("frames") or [frame_feature]
    has_timeline = len(all_case_frames) > 1
    warmup = 2 if has_timeline else WARMUP_FRAMES
    sim_frames = max(24, min(64, len(all_case_frames) * 2)) if has_timeline else SIM_FRAMES
    total_frames = warmup + sim_frames
    emitters_spec = (
        (bake_mapping.get("case_emitters") or bake_mapping["emitters"]) if job["positive"] else []
    )
    dom_loc, dom_dims = _compute_gas_domain_bounds(emitters_spec, (lx, ly, lz))
    domain = make_box("gas_domain", dom_loc, dom_dims, wall_mat, False)
    domain.data.materials.clear()
    dm = domain.modifiers.new("gas", "FLUID")
    dm.fluid_type = "DOMAIN"
    bpy.context.view_layer.update()
    settings = dm.domain_settings
    settings.domain_type = "GAS"
    resolution = int(profile.get("mantaflow_resolution", 96))
    settings.resolution_max = resolution
    settings.use_adaptive_domain = True
    settings.adapt_threshold = 0.002
    settings.use_noise = True
    settings.noise_scale = 2
    settings.noise_strength = 1.15 if experimental_pad else 0.85
    settings.vorticity = 0.85 if experimental_pad else 0.5
    settings.flame_vorticity = 1.95 if experimental_pad else 1.25
    settings.alpha = -0.001
    settings.beta = 3.3 if experimental_pad else 2.8
    settings.burning_rate = 0.52 if experimental_pad else 0.45
    settings.flame_ignition = 1.2
    settings.flame_max_temp = 3.2
    settings.flame_smoke = float(bake_mapping["flame_smoke"])
    smoke_rgb = (0.52, 0.54, 0.56) if job["weather"] == "rain" else (0.18, 0.18, 0.20)
    settings.flame_smoke_color = smoke_rgb
    settings.use_adaptive_timesteps = False
    settings.timesteps_min = 1
    settings.timesteps_max = 1
    settings.cache_type = "ALL"
    settings.cache_data_format = "UNI"
    settings.cache_frame_start = 1
    settings.cache_frame_end = total_frames

    gas_mat = _gas_material(bpy, smoke_rgb)
    domain.data.materials.append(gas_mat)
    domain.visible_diffuse = True
    domain.visible_glossy = True
    domain.visible_transmission = False
    domain.visible_volume_scatter = True
    domain.visible_shadow = False

    first_fire_frame = warmup
    default_keyframes = mapping["timeline_keyframes"]
    burning_fuel_indices: set[int] = set()
    emitter_modes: list[dict] = []
    ember_emitters: list[dict] = []
    for idx, em in enumerate(emitters_spec):
        matched_fuels = _match_emitter_to_fuels(em, fuel_objects)
        flow_obj = None
        is_surface_emitter = False
        if matched_fuels:
            flow_obj = _create_surface_emitter_object(
                bpy, scene, f"fds_surface_inflow_{idx}", matched_fuels
            )
            if flow_obj is not None:
                is_surface_emitter = True
                for fuel in matched_fuels:
                    burning_fuel_indices.add(fuel["index"])
                top_z = max(float(f["hi"][2]) for f in matched_fuels)
                cx = sum(float(f["center"][0]) for f in matched_fuels) / len(matched_fuels)
                cy = sum(float(f["center"][1]) for f in matched_fuels) / len(matched_fuels)
                sx_e = max(float(f["hi"][0]) for f in matched_fuels) - min(
                    float(f["lo"][0]) for f in matched_fuels
                )
                sy_e = max(float(f["hi"][1]) for f in matched_fuels) - min(
                    float(f["lo"][1]) for f in matched_fuels
                )
                ember_emitters.append(
                    {
                        **em,
                        "location": [cx, cy, max(0.05, top_z - 0.05)],
                        "footprint_xy": [max(0.16, sx_e), max(0.16, sy_e)],
                    }
                )
                emitter_modes.append(
                    {
                        "index": idx,
                        "mode": "fuel_surface",
                        "fuels": [f["name"] for f in matched_fuels],
                    }
                )
        if flow_obj is None and experimental_pad and idx == 0:
            flow_obj = build_bonfire_inner_emitter(
                bpy,
                scene,
                (x, y),
                tuple(float(v) for v in c.get("fire_size_m", [0.8, 0.8])),
                name=f"fds_bonfire_core_{idx}",
                seed=int(job["seed"]),
            )
            ember_emitters.append(em)
            emitter_modes.append({"index": idx, "mode": "bonfire_inner_core", "fuels": ["woodpile"]})
        if flow_obj is None:
            fp = em.get("footprint_xy") or [
                float(em["radius_m"]) * 2.0,
                float(em["radius_m"]) * 2.0,
            ]
            fw_e = max(0.16, float(fp[0]))
            fd_e = max(0.16, float(fp[1]))
            fh_e = max(0.05, float(em.get("emitter_height_m", 0.08)))
            bpy.ops.mesh.primitive_cylinder_add(
                vertices=16, radius=0.5, depth=1.0, location=tuple(em["location"])
            )
            flow_obj = bpy.context.active_object
            flow_obj.name = f"fds_inflow_{idx}"
            flow_obj.dimensions = (fw_e, fd_e, fh_e)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            flow_obj.hide_render = True
            ember_emitters.append(em)
            emitter_modes.append({"index": idx, "mode": "fallback_cylinder", "fuels": []})
        mod = flow_obj.modifiers.new("fire_flow", "FLUID")
        mod.fluid_type = "FLOW"
        fs = mod.flow_settings
        fs.flow_type = "BOTH"
        fs.flow_behavior = "INFLOW"
        fs.density = 0.0
        is_bonfire_core = experimental_pad and idx == 0 and not is_surface_emitter
        fs.surface_distance = 0.55 if is_bonfire_core else (0.75 if is_surface_emitter else 0.5)
        if is_bonfire_core:
            flow_tex = bpy.data.textures.new(f"bonfire_flow_tex_{idx}", type="CLOUDS")
            flow_tex.noise_scale = 0.28
            flow_tex.noise_depth = 3
            fs.use_texture = True
            fs.noise_texture = flow_tex
            fs.texture_map_type = "AUTO"
            fs.texture_size = 0.55
            fs.texture_offset = 0.0
        if hasattr(fs, "volume_density"):
            fs.volume_density = 0.0
        fs.smoke_color = smoke_rgb
        fs.use_initial_velocity = True
        fs.velocity_coord = (
            float(mapping["wind_vector_m_s"][0]) * 0.25,
            float(mapping["wind_vector_m_s"][1]) * 0.25,
            float(em["velocity_z"]) * (0.75 if is_surface_emitter else 1.0),
        )
        base_fuel = float(em["fuel_amount"]) * (1.85 if is_bonfire_core else 1.0)
        base_temp = float(em["temperature"])
        em_keyframes = em.get("keyframes") or default_keyframes
        active_frames = []
        for kf in em_keyframes:
            fr = max(1, min(total_frames, warmup + round(float(kf["fraction"]) * sim_frames)))
            if not is_surface_emitter:
                sx, sy = kf.get("scale_xy", [1.0, 1.0])
                flow_obj.scale = (float(sx), float(sy), 1.0)
                flow_obj.keyframe_insert(data_path="scale", frame=fr)
            fuel_val = base_fuel * float(kf["fuel_scale"])
            temp_val = base_temp * float(kf["temp_scale"])
            fs.fuel_amount = fuel_val
            fs.temperature = temp_val
            fs.keyframe_insert(data_path="fuel_amount", frame=fr)
            fs.keyframe_insert(data_path="temperature", frame=fr)
            if fuel_val > 1e-4:
                active_frames.append(fr)
        if active_frames and idx == 0:
            first_fire_frame = min(active_frames)
        fs.fuel_amount = base_fuel
        fs.temperature = base_temp

    # Non-burning furniture/objects stay as fluid colliders so plumes deflect around them,
    # while burning fuel objects omit self-collision so surface flames rise cleanly.
    for fuel in fuel_objects:
        if fuel["index"] not in burning_fuel_indices:
            for m in fuel["meshes"]:
                _add_fluid_collider(m)

    wx, wy = mapping["wind_vector_m_s"]
    wind_mag = math.hypot(wx, wy)
    if wind_mag > 0.05:
        bpy.ops.object.effector_add(type="WIND", location=(x, y, 0.8))
        wind_obj = bpy.context.object
        wind_obj.name = "fds_wind"
        wind_obj.field.strength = min(4.5, wind_mag * 1.4)
        wind_dir = Vector((wx, wy, 0.0)).normalized()
        wind_obj.rotation_euler = wind_dir.to_track_quat("Z", "Y").to_euler()

    if job["weather"] == "rain":
        bpy.ops.object.effector_add(
            type="WIND", location=(x, y, min(lz - 0.2, 2.2)), rotation=(math.pi, 0.0, 0.0)
        )
        bpy.context.object.name = "rain_downdraft"
        bpy.context.object.field.strength = 0.55

    # Indoor FDS ceiling smoke layer volume.
    ceiling_layer = None
    cl_spec = mapping["ceiling_smoke_layer"]
    if job["positive"] and cl_spec["enabled"]:
        z0, z1 = float(cl_spec["z_min_m"]), float(cl_spec["z_max_m"])
        ceiling_layer = make_box(
            "fds_ceiling_smoke",
            (lx / 2, ly / 2, (z0 + z1) / 2),
            (max(0.4, lx - 0.12), max(0.4, ly - 0.12), max(0.12, z1 - z0)),
            wall_mat,
            False,
        )
        ceiling_layer.data.materials.clear()
        ceiling_layer.data.materials.append(_ceiling_smoke_material(bpy, cl_spec["density"]))

    # Shared Mantaflow bake cache per (FDS case, weather, resolution, emitters).
    vol_manifest = volume_path.parent / "volume.json"
    case_digest = (
        hashlib.sha256(vol_manifest.read_bytes()).hexdigest()[:16]
        if vol_manifest.is_file()
        else hashlib.sha256(volume_path.read_bytes()).hexdigest()[:16]
    )
    bake_sig = hashlib.sha256(
        json.dumps(
            {
                "version": "v6_bonfire_core" if experimental_pad else "v4_fuel_surface",
                "case": case_digest,
                "weather": job["weather"],
                "resolution": resolution,
                "total_frames": total_frames,
                "positive": bool(job["positive"]),
                "wind": bake_mapping["wind_vector_m_s"],
                "flame_smoke": bake_mapping["flame_smoke"],
                "emitter_modes": emitter_modes,
                "emitters": [
                    (e["location"], e.get("footprint_xy"), e.get("keyframes"))
                    for e in emitters_spec
                ],
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    cache_root = volume_path.parent / "mantaflow_cache" / bake_sig
    cache_state = cache_root / "bake_state.json"
    cache_reused = False
    settings.cache_directory = str(cache_root.resolve())

    scene.frame_start = 1
    scene.frame_end = total_frames
    if job["positive"] and emitters_spec:
        if (
            cache_state.is_file()
            and json.loads(cache_state.read_text(encoding="utf-8")).get("sig") == bake_sig
        ):
            cache_reused = True
        else:
            if cache_root.exists():
                shutil.rmtree(cache_root, ignore_errors=True)
            cache_root.mkdir(parents=True, exist_ok=True)
            bpy.ops.object.select_all(action="DESELECT")
            domain.select_set(True)
            bpy.context.view_layer.objects.active = domain
            with bpy.context.temp_override(
                object=domain, active_object=domain, selected_objects=[domain]
            ):
                result = bpy.ops.fluid.bake_all()
            if "FINISHED" not in result:
                raise RuntimeError(f"Mantaflow fluid bake did not finish: {result}")
            cache_state.write_text(
                json.dumps({"sig": bake_sig, "frames": total_frames}), encoding="utf-8"
            )
    else:
        domain.hide_render = True

    # Embers & weather particles stepped deterministically up to target frame.
    if job["positive"]:
        _ember_particles(bpy, scene, ember_emitters, first_fire_frame, total_frames)
    _precipitation_particles(
        bpy, scene, job["weather"], (lx, ly, lz), mapping["wind_vector_m_s"], total_frames
    )

    t_end = max(
        (float(f.get("time_s", 0.0)) for f in all_case_frames),
        default=float(c.get("duration_s", 10.0)),
    )
    t_end = max(t_end, float(c.get("duration_s", 10.0)), 1e-6)
    t_frac = float(frame_feature.get("time_s", t_end * 0.8)) / t_end
    target_frame = max(warmup, min(total_frames, warmup + round(t_frac * sim_frames)))
    for fr in range(1, target_frame + 1):
        scene.frame_set(fr)

    # Camera setup (supports saved editor viewpoints, aerial views, and solid push-out).
    target = Vector((x, y, 0.9))
    a = math.radians(float(job["angle"]))
    radius = 0.52 * min(lx, ly)
    pose = resolved["cameras"].get(job.get("viewpoint")) if resolved else None
    if pose:
        target = Vector(pose["target"])
    if pose and solids:
        loc = Vector(tuple(pose["location"]))

        def _contains(pt, box):
            _n, lo_b, hi_b = box
            return all(lo_b[k] - 0.05 <= pt[k] <= hi_b[k] + 0.05 for k in range(3))

        if any(_contains(loc, b) for b in solids):
            containing = [b for b in solids if _contains(loc, b)]
            lo_b = Vector(tuple(min(b[1][k] for b in containing) for k in range(3)))
            hi_b = Vector(tuple(max(b[2][k] for b in containing) for k in range(3)))
            center = (lo_b + hi_b) / 2
            direction = loc - center
            if direction.length < 1e-6:
                direction = Vector((1.0, -1.0, 0.35))
            direction.normalize()
            standoff = max(4.5, 2.4 * max(hi_b - lo_b))
            placed = center + direction * standoff
            placed.x = max(0.3, min(lx - 0.3, placed.x))
            placed.y = max(0.3, min(ly - 0.3, placed.y))
            placed.z = max(0.3, min(lz - 0.3, placed.z))
            pose = {
                **pose,
                "location": [round(placed.x, 4), round(placed.y, 4), round(placed.z, 4)],
                "camera_pushed_out": True,
            }

    position = (
        Vector(pose["location"])
        if pose
        else target + Vector((radius * math.cos(a), -radius * math.sin(a), 0.65))
    )
    if camera_distance != 1.0:
        position = target + camera_distance * (position - target)
    bpy.ops.object.camera_add(location=position)
    camera = bpy.context.object
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    aerial_focal = profile.get("camera_focal_mm")
    camera.data.lens = aerial_focal or (
        (pose["focal_mm"] if pose else 34.0) * float(profile.get("focal_scale", 1.0))
    )
    camera.data.shift_x = float(profile.get("camera_shift_x", 0.0))
    camera.data.clip_end = max(camera.data.clip_end, max(lx, ly, lz) * 4.0)
    scene.camera = camera
    if experimental_pad:
        fit_ground_to_camera(scene, camera, floor, lx, ly)

    # Lights (attenuated by FDS smoke dimming).
    bpy.ops.object.light_add(type="AREA", location=(lx / 2, ly / 2, lz - 0.15))
    fill = bpy.context.object
    fill.data.energy = 320.0 * dimming
    fill.data.size = 3.0
    presentation_fill = not resolved or not any(item.get("enabled", True) for item in custom_lights)
    fill.hide_render = (not presentation_fill) or sunny_daylight
    if resolved:
        for item in custom_lights:
            bpy.ops.object.light_add(
                type=item["type"], location=item["location"], rotation=item["rotation"]
            )
            lamp = bpy.context.object
            lamp.data.color = item["color"]
            lamp.data.energy = float(item["energy"]) * dimming
            lamp.hide_render = not item.get("enabled", True)
            if item["type"] == "AREA":
                lamp.data.size = item["size"]
    elif not indoor and job["weather"] == "clear":
        bpy.ops.object.light_add(type="SUN", location=(x, y, lz))
        sun = bpy.context.object
        sun.rotation_euler = (0.65, 0.2, 0.85)
        sun.data.energy = 2.0 * dimming
        sun.data.color = (1.0, 0.96, 0.9)

    if sunny_daylight and not indoor:
        if not any(o.type == "LIGHT" and o.data.type == "SUN" and not o.hide_render for o in scene.objects):
            bpy.ops.object.light_add(type="SUN", location=(x, y, lz))
            sun = bpy.context.object
            sun.rotation_euler = (0.66, 0.14, 0.85)
            sun.data.energy = 4.2 * dimming
            sun.data.color = (1.0, 0.96, 0.91)
        background, _ = apply_sunny_daylight_world(
            bpy,
            scene,
            weather=job["weather"],
            dimming=dimming,
            fire_xy=(x, y) if experimental_pad else None,
            positive=bool(job["positive"]),
        )

    fog_box = None
    if job["weather"] == "fog":
        fog_box = make_box("visual_fog", (lx / 2, ly / 2, lz / 2), (lx, ly, lz), wall_mat, False)
        fog_box.data.materials.clear()
        fogmat = bpy.data.materials.new("visual_fog_mat")
        fogmat.use_nodes = True
        fn, fl = fogmat.node_tree.nodes, fogmat.node_tree.links
        fn.clear()
        fs = fn.new("ShaderNodeVolumePrincipled")
        fs.inputs["Density"].default_value = 0.045
        fo = fn.new("ShaderNodeOutputMaterial")
        fl.new(fs.outputs["Volume"], fo.inputs["Volume"])
        fog_box.data.materials.append(fogmat)

    # Enable compositor passes for RGB + flame mask + smoke mask + optional depth.
    vl = scene.view_layers[0]
    vl.use_pass_emit = True
    vl.cycles.use_pass_volume_direct = True
    vl.cycles.use_pass_volume_indirect = True
    ember_aov = vl.aovs.add()
    ember_aov.name = "ember"
    ember_aov.type = "VALUE"

    scene.use_nodes = True
    nt = scene.node_tree
    nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    comp = nt.nodes.new("CompositorNodeComposite")
    glare = nt.nodes.new("CompositorNodeGlare")
    glare.glare_type = "FOG_GLOW"
    glare.quality = "HIGH"
    if "Threshold" in glare.inputs:
        glare.inputs["Threshold"].default_value = 4.0
        if "Strength" in glare.inputs:
            glare.inputs["Strength"].default_value = 0.18
        if "Size" in glare.inputs:
            glare.inputs["Size"].default_value = 0.6
    else:
        glare.threshold = 4.0
        glare.size = 6
        glare.mix = -0.75
    nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
    nt.links.new(glare.outputs["Image"], comp.inputs[0])

    # Flame mask: Emit pass minus ember AOV sparks.
    emit_bw = nt.nodes.new("CompositorNodeRGBToBW")
    nt.links.new(rl.outputs["Emit"], emit_bw.inputs[0])
    is_ember = nt.nodes.new("CompositorNodeMath")
    is_ember.operation = "GREATER_THAN"
    is_ember.inputs[1].default_value = 0.06
    nt.links.new(rl.outputs["ember"], is_ember.inputs[0])
    not_ember = nt.nodes.new("CompositorNodeMath")
    not_ember.operation = "SUBTRACT"
    not_ember.inputs[0].default_value = 1.0
    nt.links.new(is_ember.outputs[0], not_ember.inputs[1])
    flame_mask_node = nt.nodes.new("CompositorNodeMath")
    flame_mask_node.operation = "MULTIPLY"
    nt.links.new(emit_bw.outputs[0], flame_mask_node.inputs[0])
    nt.links.new(not_ember.outputs[0], flame_mask_node.inputs[1])
    flame_out = nt.nodes.new("CompositorNodeOutputFile")
    flame_out.base_path = str(out)
    flame_out.file_slots[0].path = "flame_mask_"
    flame_out.format.file_format = "PNG"
    flame_out.format.color_mode = "BW"
    flame_out.format.color_depth = "8"
    nt.links.new(flame_mask_node.outputs[0], flame_out.inputs[0])

    # Smoke mask: VolumeDir + VolumeInd minus flame core.
    vol_add = nt.nodes.new("CompositorNodeMixRGB")
    vol_add.blend_type = "ADD"
    vol_add.inputs[0].default_value = 1.0
    nt.links.new(rl.outputs["VolumeDir"], vol_add.inputs[1])
    nt.links.new(rl.outputs["VolumeInd"], vol_add.inputs[2])
    vol_bw = nt.nodes.new("CompositorNodeRGBToBW")
    nt.links.new(vol_add.outputs[0], vol_bw.inputs[0])
    emit_clamped = nt.nodes.new("CompositorNodeMath")
    emit_clamped.operation = "MINIMUM"
    emit_clamped.inputs[1].default_value = 1.0
    nt.links.new(emit_bw.outputs[0], emit_clamped.inputs[0])
    not_flame = nt.nodes.new("CompositorNodeMath")
    not_flame.operation = "SUBTRACT"
    not_flame.inputs[0].default_value = 1.0
    nt.links.new(emit_clamped.outputs[0], not_flame.inputs[1])
    smoke_only = nt.nodes.new("CompositorNodeMath")
    smoke_only.operation = "MULTIPLY"
    nt.links.new(vol_bw.outputs[0], smoke_only.inputs[0])
    nt.links.new(not_flame.outputs[0], smoke_only.inputs[1])
    smoke_gain = nt.nodes.new("CompositorNodeMath")
    smoke_gain.operation = "MULTIPLY"
    smoke_gain.inputs[1].default_value = 4.0
    nt.links.new(smoke_only.outputs[0], smoke_gain.inputs[0])
    smoke_out = nt.nodes.new("CompositorNodeOutputFile")
    smoke_out.base_path = str(out)
    smoke_out.file_slots[0].path = "smoke_mask_"
    smoke_out.format.file_format = "PNG"
    smoke_out.format.color_mode = "BW"
    smoke_out.format.color_depth = "8"
    nt.links.new(smoke_gain.outputs[0], smoke_out.inputs[0])

    if job.get("controls"):
        vl.use_pass_z = True
        normal = nt.nodes.new("CompositorNodeMapRange")
        normal.inputs["From Max"].default_value = math.sqrt(lx * lx + ly * ly + lz * lz)
        normal.inputs["To Min"].default_value = 1.0
        normal.inputs["To Max"].default_value = 0.0
        normal.use_clamp = True
        nt.links.new(rl.outputs["Depth"], normal.inputs["Value"])
        depthout = nt.nodes.new("CompositorNodeOutputFile")
        depthout.base_path = str(out)
        depthout.file_slots[0].path = "depth_"
        depthout.format.file_format = "PNG"
        depthout.format.color_mode = "BW"
        depthout.format.color_depth = "8"
        nt.links.new(normal.outputs["Value"], depthout.inputs[0])
        rawdepth = nt.nodes.new("CompositorNodeOutputFile")
        rawdepth.base_path = str(out)
        rawdepth.file_slots[0].path = "depth_m_"
        rawdepth.format.file_format = "OPEN_EXR"
        rawdepth.format.color_depth = "32"
        nt.links.new(rl.outputs["Depth"], rawdepth.inputs[0])

    bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"))
    scene.render.filepath = str(out / "rgb.png")
    bpy.ops.render.render(write_still=True)

    # Rename frame-numbered compositor outputs to stable contract filenames.
    frame_suffix = f"{target_frame:04d}"
    for prefix, target_name in (("flame_mask_", "mask.png"), ("smoke_mask_", "smoke_mask.png")):
        src = out / f"{prefix}{frame_suffix}.png"
        if not src.is_file():
            matches = sorted(out.glob(f"{prefix}*.png"))
            src = matches[0] if matches else src
        if src.is_file():
            src.replace(out / target_name)
    if job.get("controls"):
        for prefix, ext, target_name in (
            ("depth_", "png", "depth.png"),
            ("depth_m_", "exr", "depth_m.exr"),
        ):
            matches = sorted(out.glob(f"{prefix}*.{ext}"))
            if matches:
                matches[0].replace(out / target_name)

    report = {
        "blender_version": bpy.app.version_string,
        "route": "fds_guided_mantaflow",
        "physical_backend": "FDS",
        "compute": compute_info,
        "volume_file": volume_path.name,
        "output_size": [int(c["width"]), int(c["height"])],
        "samples": scene.cycles.samples,
        "target_frame": target_frame,
        "mantaflow_resolution": resolution,
        "cache_reused": cache_reused,
        "saved_camera": pose,
        "effective_focal_mm": round(camera.data.lens, 3),
        "fds_physics": {
            "time_s": frame_feature.get("time_s"),
            "hrr_kw": frame_feature.get("hrr_kw"),
            "peak_temp_c": frame_feature.get("peak_temp_c"),
            "smoke_layer_height_m": frame_feature.get("smoke_layer_height_m"),
            "fire_stage": frame_feature.get("fire_stage"),
            "hazard_level": frame_feature.get("hazard_level"),
            "active_fire_count": frame_feature.get("active_fire_count"),
        },
        "mantaflow_mapping": mapping,
        "emitter_modes": emitter_modes,
        "controls": {"depth": "depth.png", "depth_m": "depth_m.exr"} if job.get("controls") else {},
        "mask": "emit_minus_ember_candidate_requires_review",
        "smoke_mask": "volume_scatter_minus_flame_candidate_requires_review",
        "mask_policy": "mantaflow_emit_aov_with_surface_occlusion_v1",
        "limitation": "FDS macro/spatial physics drives Mantaflow visual turbulence; candidate masks require human review and are not radiometrically calibrated.",
    }
    (out / "render.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])
