"""Blender-side FDS/OpenVDB renderer; no second CFD or procedural fallback.

Adapts the volume/blackbody/camera separation used by the provided FirePhantom
physics/blender_scene.py. Independent main-platform file contract, no upstream DB.
"""

import json
import hashlib
import math
from pathlib import Path
import sys


def isolate_mask_surfaces(bpy, scene):
    """Keep opaque geometry and glTF alpha cutouts, with zero surface emission/reflection."""
    materials = {
        slot.material
        for obj in scene.objects
        if obj.type == "MESH"
        for slot in obj.material_slots
        if slot.material is not None
    }
    for material in materials:
        material.use_nodes = True
        nodes, links = material.node_tree.nodes, material.node_tree.links
        outputs = [node for node in nodes if node.type == "OUTPUT_MATERIAL"]
        output = next((node for node in outputs if node.is_active_output), None)
        if output is None:
            output = nodes.new("ShaderNodeOutputMaterial")
        surface = output.inputs["Surface"]
        source = surface.links[0].from_node if surface.is_linked else None
        alpha = source.inputs["Alpha"] if source and source.type == "BSDF_PRINCIPLED" else None
        if surface.is_linked:
            links.remove(surface.links[0])
        for name in ("Volume", "Displacement"):
            socket = output.inputs[name]
            if socket.is_linked:
                links.remove(socket.links[0])
        black = nodes.new("ShaderNodeBsdfDiffuse")
        black.inputs["Color"].default_value = (0, 0, 0, 1)
        shader = black.outputs[0]
        if alpha is not None and (alpha.is_linked or alpha.default_value < 1):
            transparent = nodes.new("ShaderNodeBsdfTransparent")
            mix = nodes.new("ShaderNodeMixShader")
            if alpha.is_linked:
                links.new(alpha.links[0].from_socket, mix.inputs[0])
            else:
                mix.inputs[0].default_value = alpha.default_value
            links.new(transparent.outputs[0], mix.inputs[1])
            links.new(shader, mix.inputs[2])
            shader = mix.outputs[0]
        links.new(shader, surface)
    # Meshes without a material otherwise use the engine's default surface.
    for obj in scene.objects:
        if (
            obj.type != "MESH"
            or all(slot.material is not None for slot in obj.material_slots)
            and obj.material_slots
        ):
            continue
        black_material = bpy.data.materials.get("FDS_mask_black")
        if black_material is None:
            black_material = bpy.data.materials.new("FDS_mask_black")
            black_material.use_nodes = True
            nodes = black_material.node_tree.nodes
            nodes.clear()
            output = nodes.new("ShaderNodeOutputMaterial")
            black = nodes.new("ShaderNodeBsdfDiffuse")
            black.inputs["Color"].default_value = (0, 0, 0, 1)
            black_material.node_tree.links.new(black.outputs[0], output.inputs["Surface"])
        if not obj.material_slots:
            obj.data.materials.append(black_material)
        else:
            for slot in obj.material_slots:
                if slot.material is None:
                    slot.material = black_material


def main(job_path):
    import bpy
    import numpy as np
    import openvdb as vdb
    from mathutils import Vector

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    from fire_modeling.realistic_testpad import (
        apply_experimental_pad_ground,
        apply_sunny_daylight_world,
        build_realistic_bonfire_pit,
        fit_ground_to_camera,
        is_experimental_pad,
        uses_sunny_daylight,
    )
    from fire_modeling.synthesis_contracts import RenderProfile, BASELINE

    profile = RenderProfile.parse(job.get("profile") or BASELINE).to_dict()
    fixed_transfer = profile.get("transfer_mode") == "fixed"
    c = job["config"]
    out = Path(job["output"])
    out.mkdir(parents=True, exist_ok=True)
    with np.load(job["volume"], allow_pickle=False) as data:
        axes = [np.array(data[k + "_m"]) for k in ("x", "y", "z")]
        temperature = np.array(data["temperature_c"], dtype=np.float32)
        soot = np.array(data["soot_kg_m3"], dtype=np.float32)
        hrr = np.array(data["hrrpuv_kw_m3"], dtype=np.float32)
    shape = tuple(len(a) for a in axes)
    if (
        temperature.shape != shape
        or soot.shape != shape
        or hrr.shape != shape
        or np.prod(shape) > 160000
    ):
        raise ValueError("Invalid FDS volume dimensions")
    if not all(np.isfinite(a).all() for a in (temperature, soot, hrr, *axes)):
        raise ValueError("Nonfinite FDS volume")
    # FDS slices fill obstruction cells with ambient bulk density (~1.16 kg/m3) as a
    # placeholder, not soot. Rendering it as smoke turns every structure into an
    # opaque black block (the whole-frame black root cause when the camera is close).
    obstruction_fill = soot > 0.05
    filled_cells = int(obstruction_fill.sum())
    soot = np.where(obstruction_fill, np.float32(0), soot)
    hrr_peak = float(np.max(hrr))
    soot_peak = float(np.max(soot))
    hrr_norm = np.clip(hrr / hrr_peak, 0, 1) if hrr_peak > 1e-9 else np.zeros_like(hrr)
    soot_norm = np.clip(soot / soot_peak, 0, 1) if soot_peak > 1e-9 else np.zeros_like(soot)
    # Blender multiplies volume emission by density, and this propane fire carries almost
    # no soot (~1e-6 kg/m3), so a soot-only medium renders the flame invisible.
    # Bake a display medium (flame + smoke) for the emission to ride on; the NPZ keeps
    # the lossless physical fields.
    if fixed_transfer:
        display_density = np.clip(
            soot * profile["soot_density_gain"]
            + np.maximum(hrr - profile["hrrpuv_cutoff_kw_m3"], 0) * profile["hrrpuv_emission_gain"],
            0,
            1,
        ).astype(np.float32)
    else:
        display_density = np.clip(soot_norm * 0.12 + hrr_norm * 0.6, 0, 1).astype(np.float32)
    step = float(axes[0][1] - axes[0][0])
    if step <= 0 or any(not np.allclose(np.diff(a), step, rtol=1e-4, atol=1e-6) for a in axes):
        raise ValueError("Nonuniform FDS volume transform")
    # Cache independent of camera/weather; only the optical transfer is scaled.
    cache = out / "volume-fixed.vdb" if fixed_transfer else Path(job["volume"]).with_suffix(".vdb")
    cache_record = cache.with_suffix(".vdb.json")
    cache_version = (
        "fixed-v2:" + hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
        if fixed_transfer
        else "display-medium-v3"
    )
    digest = hashlib.sha256(Path(job["volume"]).read_bytes()).hexdigest()
    reuse = False
    if cache.exists() and cache_record.exists():
        record = json.loads(cache_record.read_text(encoding="utf-8"))
        reuse = (
            record.get("cache_version") == cache_version
            and record.get("source_sha256") == digest
            and record.get("vdb_sha256") == hashlib.sha256(cache.read_bytes()).hexdigest()
        )
    if not reuse:
        grids = []
        for name, array in [
            ("density", display_density),
            ("temperature", np.maximum(temperature + 273.15, 0)),
            ("hrrpuv", np.maximum(hrr, 0)),
            ("soot", soot_norm.astype(np.float32)),
        ]:
            grid = vdb.FloatGrid()
            grid.name = name
            grid.transform = vdb.createLinearTransform(voxelSize=step)
            grid.transform.preTranslate(tuple(float(a[0]) for a in axes))
            if not np.allclose(grid.transform.indexToWorld((0, 0, 0)), [a[0] for a in axes]):
                raise ValueError("OpenVDB world origin mismatch")
            grid.copyFromArray(np.ascontiguousarray(array))
            grids.append(grid)
        temporary = cache.with_suffix(".tmp.vdb")
        vdb.write(str(temporary), grids=grids)
        temporary.replace(cache)
        cache_record.write_text(
            json.dumps(
                {
                    "cache_version": cache_version,
                    "source_sha256": digest,
                    "vdb_sha256": hashlib.sha256(cache.read_bytes()).hexdigest(),
                }
            ),
            encoding="utf-8",
        )
    from fire_modeling.blender_adapter import configure_cycles

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    compute_info = configure_cycles(bpy, scene)
    scene.cycles.samples = c.get("render_samples", 48)
    scene.cycles.seed = job["seed"]
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 1
    scene.cycles.volume_bounces = 2
    scene.render.resolution_x = c["width"]
    scene.render.resolution_y = c["height"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    try:
        scene.view_settings.view_transform = "Filmic"
        scene.view_settings.look = "Medium High Contrast"
    except TypeError:
        scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = profile["exposure"]
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.16, 0.2, 0.25, 1)
    background.inputs["Strength"].default_value = 0.35
    surface = bpy.data.materials.new("neutral_surfaces")
    surface.use_nodes = True
    bsdf = surface.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (0.16, 0.18, 0.18, 1)
    bsdf.inputs["Roughness"].default_value = 0.82

    def cube(name, location, dimensions):
        bpy.ops.mesh.primitive_cube_add(size=1, location=location)
        obj = bpy.context.object
        obj.name = name
        obj.dimensions = dimensions
        obj.data.materials.append(surface)
        return obj

    lx, ly, lz = c["room_size_m"]
    x, y = c["fire_center_m"]
    fw, fd = c["fire_size_m"]
    experimental_pad = is_experimental_pad(c, profile)
    sunny_daylight = uses_sunny_daylight(c, profile)
    camera_distance = profile.get("camera_distance_scale", 1)
    ground_scale = 1 if camera_distance == 1 else 4 * camera_distance
    ground_material = profile.get("ground_surface")
    if ground_material and not profile.get("camera_focal_mm"):
        # Keep the edge of the finite FDS floor outside outdoor ground-level shots.
        ground_scale = max(8, ground_scale)
    if experimental_pad:
        ground_scale = max(8, ground_scale)
    floor = cube("floor", (lx / 2, ly / 2, -0.06), (ground_scale * lx, ground_scale * ly, 0.1))
    if experimental_pad:
        apply_experimental_pad_ground(bpy, floor, (x, y), (fw, fd), weather=job["weather"])
        build_realistic_bonfire_pit(
            bpy, scene, (x, y), (fw, fd), positive=bool(job["positive"]), seed=int(job["seed"])
        )
    elif ground_material:
        terrain = surface.copy()
        terrain.name = ground_material
        nodes = terrain.node_tree.nodes
        links = terrain.node_tree.links
        world_position = nodes.new("ShaderNodeNewGeometry").outputs["Position"]
        patches = nodes.new("ShaderNodeTexNoise")
        patches.inputs["Scale"].default_value = 0.36
        patches.inputs["Detail"].default_value = 3
        grain = nodes.new("ShaderNodeTexNoise")
        grain.inputs["Scale"].default_value = 9
        grain.inputs["Detail"].default_value = 2
        links.new(world_position, patches.inputs["Vector"])
        links.new(world_position, grain.inputs["Vector"])
        variation = nodes.new("ShaderNodeMixRGB")
        variation.inputs[0].default_value = 0.23
        links.new(patches.outputs["Fac"], variation.inputs[1])
        links.new(grain.outputs["Fac"], variation.inputs[2])
        colors = nodes.new("ShaderNodeValToRGB")
        ramp = colors.color_ramp
        ramp.elements[0].position = 0.18
        if ground_material == "weathered_pavement":
            palette = [
                (0.035, 0.032, 0.03, 1),
                (0.10, 0.094, 0.086, 1),
                (0.15, 0.14, 0.13, 1),
                (0.25, 0.235, 0.22, 1),
            ]
        else:
            palette = [
                (0.04, 0.054, 0.019, 1),
                (0.098, 0.12, 0.04, 1),
                (0.15, 0.16, 0.075, 1),
                (0.24, 0.17, 0.09, 1),
            ]
        ramp.elements[0].color = palette[0]
        ramp.elements[1].position = 0.82
        ramp.elements[1].color = palette[3]
        ramp.elements.new(0.48).color = palette[1]
        ramp.elements.new(0.66).color = palette[2]
        links.new(variation.outputs["Color"], colors.inputs["Fac"])
        links.new(colors.outputs["Color"], nodes.get("Principled BSDF").inputs["Base Color"])
        floor.data.materials[0] = terrain
    editor = c.get("editor_scene")
    resolved = None
    custom_lights = []
    solids = []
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
        for box in spec.obstacles:
            a = box.xb
            solids.append((box.name, [a[0], a[2], a[4]], [a[1], a[3], a[5]]))
            cube(
                box.name,
                ((a[0] + a[1]) / 2, (a[2] + a[3]) / 2, (a[4] + a[5]) / 2),
                (a[1] - a[0], a[3] - a[2], a[5] - a[4]),
            )
        packages = p.normalize_placements(spec, editor["placements"], editor["origin_fuel"])
        for index, item in enumerate(packages):
            solids.append(
                (
                    f"object_{index}",
                    [item["center"][k] - item["size"][k] / 2 for k in range(3)],
                    [item["center"][k] + item["size"][k] / 2 for k in range(3)],
                )
            )
            path = Path(item["asset_path"]) if item["asset_path"] else None
            if path and path.is_file():
                before = set(bpy.data.objects)
                bpy.ops.import_scene.gltf(filepath=str(path))
                objects = set(bpy.data.objects) - before
                meshes = [o for o in objects if o.type == "MESH"]
                if not meshes:
                    raise ValueError("模型没有可渲染网格")
                points = [o.matrix_world @ Vector(corner) for o in meshes for corner in o.bound_box]
                lo = Vector(tuple(min(v[k] for v in points) for k in range(3)))
                hi = Vector(tuple(max(v[k] for v in points) for k in range(3)))
                group = bpy.data.objects.new(f"model_{index}", None)
                scene.collection.objects.link(group)
                for obj in objects:
                    if obj.parent not in objects:
                        obj.parent = group
                group.scale = tuple(item["size"][k] / max(hi[k] - lo[k], 1e-6) for k in range(3))
                # Translate the fitted model to the same saved centre used by FDS.
                for obj in objects:
                    if obj.parent == group:
                        obj.location -= (lo + hi) / 2
                group.location = item["center"]
                group.rotation_euler[2] = item["yaw"]
            else:
                obj = cube(f"fuel_box_{index}", item["center"], item["size"])
                obj.rotation_euler[2] = item["yaw"]
        custom_lights = resolved["lights"]
    elif c["scene_type"] == "indoor":
        cube("left_wall", (-0.06, ly / 2, lz / 2), (0.1, ly, lz))
        cube("back_wall", (lx / 2, ly + 0.06, lz / 2), (lx, 0.1, lz))
        # Front and right cutaway are intentionally hidden from the observation camera.
    burner = cube("burner", (x, y, -0.01), (fw, fd, 0.03))
    if experimental_pad:
        burner.hide_render = True
    elif ground_material and profile.get("flame_detail"):
        burner.data.materials[0] = floor.data.materials[0]
    bpy.ops.object.volume_import(filepath=str(cache))
    volume = bpy.context.object
    volume.name = "FDS_physical_volume"
    volume.hide_render = not job["positive"]
    mat = bpy.data.materials.new("FDS_optical_transfer")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    links = mat.node_tree.links
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeVolumePrincipled")
    shader.inputs["Color"].default_value = (0.14, 0.14, 0.15, 1)
    shader.inputs["Absorption Color"].default_value = (0.16, 0.15, 0.15, 1)
    shader.inputs["Anisotropy"].default_value = 0.35
    shader.inputs["Blackbody Tint"].default_value = (1.0, 0.88, 0.72, 1.0)
    shader.inputs["Temperature Attribute"].default_value = ""

    def attribute(name):
        n = nodes.new("ShaderNodeAttribute")
        n.attribute_name = name
        return n.outputs["Fac"]

    def multiply(source, value):
        n = nodes.new("ShaderNodeMath")
        n.operation = "MULTIPLY"
        n.inputs[1].default_value = value
        links.new(source, n.inputs[0])
        return n.outputs[0]

    # Procedural 3D fBm turbulence upsampling breaks up coarse FDS grid blobs into
    # realistic curling flame tongues and wispy smoke plumes.
    texcoord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (1.0, 1.0, 0.55)
    links.new(texcoord.outputs["Object"], mapping.inputs["Vector"])
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 4.8
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Roughness"].default_value = 0.65
    noise.inputs["Distortion"].default_value = 1.2
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    turb_density = nodes.new("ShaderNodeMapRange")
    turb_density.clamp = True
    turb_density.inputs["From Min"].default_value = 0.28
    turb_density.inputs["From Max"].default_value = 0.78
    turb_density.inputs["To Min"].default_value = 0.25
    turb_density.inputs["To Max"].default_value = 1.45
    links.new(noise.outputs["Fac"], turb_density.inputs["Value"])
    turb_flame = nodes.new("ShaderNodeMapRange")
    turb_flame.clamp = True
    turb_flame.inputs["From Min"].default_value = 0.34
    turb_flame.inputs["From Max"].default_value = 0.76
    turb_flame.inputs["To Min"].default_value = 0.0
    turb_flame.inputs["To Max"].default_value = 1.6
    links.new(noise.outputs["Fac"], turb_flame.inputs["Value"])

    density_mul = nodes.new("ShaderNodeMath")
    density_mul.operation = "MULTIPLY"
    links.new(multiply(attribute("density"), 4.5), density_mul.inputs[0])
    links.new(turb_density.outputs["Result"], density_mul.inputs[1])
    links.new(density_mul.outputs[0], shader.inputs["Density"])

    if fixed_transfer:
        emission_gain = profile["hrrpuv_emission_gain"]
        emission_cutoff = profile["hrrpuv_cutoff_kw_m3"]
        ramp_gain = emission_gain
    else:
        emission_cutoff = 0.02 * hrr_peak
        ramp_gain = 1.0 / max(hrr_peak - emission_cutoff, 1e-9)
        emission_gain = 18.0 / hrr_peak if hrr_peak > 1e-9 else 0.0
    cutoff = nodes.new("ShaderNodeMath")
    cutoff.operation = "SUBTRACT"
    cutoff.inputs[1].default_value = emission_cutoff
    links.new(attribute("hrrpuv"), cutoff.inputs[0])
    positive = nodes.new("ShaderNodeMath")
    positive.operation = "MAXIMUM"
    positive.inputs[1].default_value = 0
    links.new(cutoff.outputs[0], positive.inputs[0])
    norm_hrr = multiply(positive.outputs[0], ramp_gain)
    sculpted = nodes.new("ShaderNodeMath")
    sculpted.operation = "MULTIPLY"
    links.new(norm_hrr, sculpted.inputs[0])
    links.new(turb_flame.outputs["Result"], sculpted.inputs[1])
    if fixed_transfer:
        links.new(sculpted.outputs[0], shader.inputs["Emission Strength"])
    else:
        shaped = nodes.new("ShaderNodeMath")
        shaped.operation = "POWER"
        shaped.inputs[1].default_value = 1.35
        links.new(sculpted.outputs[0], shaped.inputs[0])
        emission_strength = multiply(shaped.outputs[0], 18.0)
        links.new(emission_strength, shader.inputs["Emission Strength"])
    if profile["color_mode"] == "blackbody":
        tmap = nodes.new("ShaderNodeMapRange")
        tmap.interpolation_type = "SMOOTHSTEP"
        tmap.clamp = True
        tmap.inputs["From Min"].default_value = 0.05
        tmap.inputs["From Max"].default_value = 0.95
        tmap.inputs["To Min"].default_value = 1150.0
        tmap.inputs["To Max"].default_value = 2950.0
        links.new(sculpted.outputs[0], tmap.inputs["Value"])
        blackbody = nodes.new("ShaderNodeBlackbody")
        links.new(tmap.outputs["Result"], blackbody.inputs["Temperature"])
        links.new(blackbody.outputs["Color"], shader.inputs["Emission Color"])
    else:
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.05
        ramp.color_ramp.elements[0].color = (0.75, 0.04, 0.002, 1)
        mid = ramp.color_ramp.elements.new(0.45)
        mid.color = (1.0, 0.32, 0.02, 1)
        ramp.color_ramp.elements[-1].position = 0.88
        ramp.color_ramp.elements[-1].color = (1.0, 0.88, 0.52, 1)
        links.new(sculpted.outputs[0], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], shader.inputs["Emission Color"])
    links.new(shader.outputs["Volume"], output.inputs["Volume"])
    volume.data.materials.append(mat)
    target = Vector((x, y, 0.9))
    a = math.radians(job["angle"])
    radius = 0.52 * min(lx, ly)
    pose = resolved["cameras"].get(job.get("viewpoint")) if resolved else None
    if pose:
        target = Vector(pose["target"])
    if pose and solids:
        # 相机落在结构/物件实体内时（原样渲染只能看到内壁或贴脸黑块），
        # 退到该实体外侧一个完整取景距离，而不是贴在外壁上。
        loc = Vector(tuple(pose["location"]))

        def _contains(p, box):
            _n, lo, hi = box
            return all(lo[k] - 0.05 <= p[k] <= hi[k] + 0.05 for k in range(3))

        def _inside(p):
            return any(_contains(p, b) for b in solids)

        if _inside(loc):
            containing = [b for b in solids if _contains(loc, b)]
            lo = Vector(tuple(min(b[1][k] for b in containing) for k in range(3)))
            hi = Vector(tuple(max(b[2][k] for b in containing) for k in range(3)))
            center = (lo + hi) / 2
            span = max(hi - lo)
            direction = loc - center
            if direction.length < 1e-6:
                direction = Vector((1.0, -1.0, 0.35))
            direction.normalize()
            standoff = max(5.0, 2.6 * span)
            angle = math.atan2(direction.y, direction.x)
            placed = center + direction * standoff
            turned = 0
            while _inside(placed) and turned < 12:
                turned += 1
                theta = angle + math.radians(30 * turned)
                q = Vector((math.cos(theta), math.sin(theta), direction.z))
                if q.length < 1e-6:
                    q = Vector((1.0, -1.0, 0.35))
                q.normalize()
                placed = center + q * standoff
            placed.x = max(0.3, min(lx - 0.3, placed.x))
            placed.y = max(0.3, min(ly - 0.3, placed.y))
            placed.z = max(0.3, min(lz - 0.3, placed.z))
            pose = {
                **pose,
                "saved_target": pose.get("target"),
                "target": [round(center.x, 4), round(center.y, 4), round(center.z, 4)],
                "location": [round(placed.x, 4), round(placed.y, 4), round(placed.z, 4)],
                "inside_solid": True,
                "camera_pushed_out": True,
                "camera_standoff_m": round(standoff, 3),
                "camera_turn_steps": turned,
            }
    position = (
        Vector(pose["location"])
        if pose
        else target + Vector((radius * math.cos(a), -radius * math.sin(a), 0.65))
    )
    if camera_distance != 1:
        position = target + camera_distance * (position - target)
        if pose:
            pose = {**pose, "location": list(position), "distance_scale": camera_distance}
    bpy.ops.object.camera_add(location=position)
    camera = bpy.context.object
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    aerial_focal = profile.get("camera_focal_mm")
    camera.data.lens = aerial_focal or (
        (pose["focal_mm"] if pose else 34) * profile.get("focal_scale", 1)
    )
    camera.data.shift_x = profile.get("camera_shift_x", 0)
    scene.camera = camera
    if experimental_pad:
        fit_ground_to_camera(scene, camera, floor, lx, ly)
    elif aerial_focal:
        rays = [
            camera.rotation_euler.to_matrix() @ corner
            for corner in camera.data.view_frame(scene=scene)
        ]
        if all(ray.z < 0 for ray in rays):
            footprint = [position + ray * ((-0.01 - position.z) / ray.z) for ray in rays]
            left = min(0, *(point.x for point in footprint))
            right = max(lx, *(point.x for point in footprint))
            bottom = min(0, *(point.y for point in footprint))
            top = max(ly, *(point.y for point in footprint))
            floor.location.x = (left + right) / 2
            floor.location.y = (bottom + top) / 2
            floor.dimensions = (1.1 * (right - left), 1.1 * (top - bottom), 0.1)
            camera.data.clip_end = max(
                camera.data.clip_end, 1.15 * max((point - position).length for point in footprint)
            )
    bpy.ops.object.light_add(type="AREA", location=(lx / 2, ly / 2, lz - 0.1))
    light = bpy.context.object
    light.data.energy = 450
    light.data.size = 3
    presentation_fill = not resolved or not any(item["enabled"] for item in custom_lights)
    light.hide_render = (not presentation_fill) or sunny_daylight
    if resolved:
        for item in custom_lights:
            bpy.ops.object.light_add(
                type=item["type"], location=item["location"], rotation=item["rotation"]
            )
            obj = bpy.context.object
            obj.data.color = item["color"]
            obj.data.energy = item["energy"]
            obj.hide_render = not item["enabled"]
            if item["type"] == "AREA":
                obj.data.size = item["size"]
    if sunny_daylight and c.get("scene_type") != "indoor":
        if not any(o.type == "LIGHT" and o.data.type == "SUN" and not o.hide_render for o in scene.objects):
            bpy.ops.object.light_add(type="SUN", location=(x, y, lz))
            sun = bpy.context.object
            sun.rotation_euler = (0.66, 0.14, 0.85)
            sun.data.energy = 4.2
            sun.data.color = (1.0, 0.96, 0.91)
        background, _ = apply_sunny_daylight_world(
            bpy,
            scene,
            weather=job["weather"],
            dimming=1.0,
            fire_xy=(x, y) if experimental_pad else None,
            positive=bool(job["positive"]),
        )
    if job["weather"] == "fog":
        # Presentation condition only: recorded separately from FDS boundary/weather.
        fog = cube("visual_fog", (lx / 2, ly / 2, lz / 2), (lx, ly, lz))
        fog.data.materials.clear()
        fogmat = bpy.data.materials.new("visual_fog")
        fogmat.use_nodes = True
        fn = fogmat.node_tree.nodes
        fn.clear()
        fs = fn.new("ShaderNodeVolumePrincipled")
        fs.inputs["Density"].default_value = 0.055
        fo = fn.new("ShaderNodeOutputMaterial")
        fogmat.node_tree.links.new(fs.outputs["Volume"], fo.inputs["Volume"])
        fog.data.materials.append(fogmat)
    else:
        fog = None
    precipitation = []
    if job["weather"] in {"rain", "snow"}:
        rng = np.random.default_rng(job["seed"])
        particlemat = bpy.data.materials.new("visual_precipitation")
        particlemat.diffuse_color = (0.75, 0.85, 0.95, 1)
        for i in range(80):
            loc = (
                float(rng.uniform(0, lx)),
                float(rng.uniform(0, ly)),
                float(rng.uniform(0.2, lz)),
            )
            if job["weather"] == "snow":
                bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.035, location=loc)
            else:
                bpy.ops.mesh.primitive_cylinder_add(
                    vertices=4, radius=0.004, depth=0.22, location=loc
                )
            bpy.context.object.name = "visual_precipitation"
            bpy.context.object.data.materials.append(particlemat)
            precipitation.append(bpy.context.object)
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
    if job.get("controls"):
        scene.view_layers[0].use_pass_z = True
        normal = nt.nodes.new("CompositorNodeMapRange")
        normal.inputs["From Max"].default_value = math.sqrt(lx * lx + ly * ly + lz * lz)
        normal.inputs["To Min"].default_value = 1
        normal.inputs["To Max"].default_value = 0
        normal.use_clamp = True
        nt.links.new(rl.outputs["Depth"], normal.inputs["Value"])
        depthout = nt.nodes.new("CompositorNodeOutputFile")
        depthout.base_path = str(out)
        depthout.file_slots[0].path = "depth"
        depthout.format.file_format = "PNG"
        depthout.format.color_mode = "BW"
        depthout.format.color_depth = "8"
        nt.links.new(normal.outputs["Value"], depthout.inputs[0])
        rawdepth = nt.nodes.new("CompositorNodeOutputFile")
        rawdepth.base_path = str(out)
        rawdepth.file_slots[0].path = "depth_m"
        rawdepth.format.file_format = "OPEN_EXR"
        rawdepth.format.color_depth = "32"
        nt.links.new(rl.outputs["Depth"], rawdepth.inputs[0])
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"))
    scene.render.filepath = str(out / "rgb.png")
    bpy.ops.render.render(write_still=True)
    if job.get("controls"):
        (out / "depth0001.png").replace(out / "depth.png")
        (out / "depth_m0001.exr").replace(out / "depth_m.exr")
    scene.use_nodes = False
    # Emission-only pass gives a candidate silhouette; not an independently validated label.
    light.hide_render = True
    background.inputs["Strength"].default_value = 0
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
    isolate_mask_surfaces(bpy, scene)
    for particle in precipitation:
        particle.hide_render = True
    if fog:
        fog.hide_render = True
    for link in list(shader.inputs["Emission Color"].links):
        links.remove(link)
    shader.inputs["Emission Color"].default_value = (1, 1, 1, 1)
    scene.view_settings.view_transform = "Standard"
    # Candidate masks only need direct volume emission/scattering, not multi-bounce noisy shading.
    rgb_samples = scene.cycles.samples
    scene.cycles.samples = min(12, rgb_samples)
    scene.cycles.volume_bounces = 0
    scene.cycles.use_denoising = False
    scene.render.filepath = str(out / "mask.png")
    bpy.ops.render.render(write_still=True)
    # Smoke candidate silhouette from FDS soot density grid (non-flame volume scatter).
    for link in list(shader.inputs["Emission Strength"].links):
        links.remove(link)
    soot_mask_gain = multiply(attribute("soot"), 3.5)
    links.new(soot_mask_gain, shader.inputs["Emission Strength"])
    scene.render.filepath = str(out / "smoke_mask.png")
    bpy.ops.render.render(write_still=True)
    report = {
        "blender_version": bpy.app.version_string,
        "route": "fds_openvdb_volume",
        "physical_backend": "FDS",
        "compute": compute_info,
        "volume_file": str(Path(job["volume"]).name),
        "vdb_file": cache.name,
        "shape": shape,
        "output_size": [c["width"], c["height"]],
        "samples": rgb_samples,
        "editor_scene_revision": editor["revision"] if editor else None,
        "saved_camera": pose,
        "effective_focal_mm": round(camera.data.lens, 3),
        "saved_models": len(editor["placements"]) if editor else 0,
        "saved_lights": len(custom_lights),
        "optical_transfer": profile,
        "display_transfer": {
            "mode": "fixed_v1" if fixed_transfer else "frame_peak_turbulence_v3",
            "hrrpuv_peak_kw_m3": round(hrr_peak, 6),
            "hrrpuv_display_gain": round(emission_gain, 6),
            "hrrpuv_cutoff_kw_m3": emission_cutoff,
            "soot_peak_kg_m3": round(soot_peak, 9),
            "obstruction_fill_cells": filled_cells,
            **(
                {"soot_density_gain": profile["soot_density_gain"]}
                if fixed_transfer
                else {
                    "hrrpuv_relative_cutoff": 0.02,
                    "soot_display_density_peak": 0.12,
                    "flame_display_density_peak": 0.6,
                }
            ),
        },
        "presentation_fill_light": presentation_fill,
        "controls": {"depth": "depth.png", "depth_m": "depth_m.exr"} if job.get("controls") else {},
        "mask": "emission_candidate_requires_review",
        "mask_policy": "direct_volume_with_surface_occlusion_v2",
        "scene_presentation": "indoor_cutaway" if c["scene_type"] == "indoor" else "outdoor",
        "limitation": (
            "Fixed visibility transfer"
            if fixed_transfer
            else "Per-frame normalized visibility transfer"
        )
        + "; obstruction-filled soot placeholders are masked. No radiometric calibration or validation claim.",
    }
    (out / "render.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])
