"""Photorealistic Blender Cycles helpers for the UAV experimental test-pad preset.

Pure Blender-side visual dressing (PBR weathered concrete/asphalt ground with subtle
expansion joints, hairline cracks & scorch/ash halo, stacked charred firewood bonfire pit,
weathered PBR patina on untextured perimeter props, physical Nishita daylight sky, and
frustum-fitted ground plane). Does not alter FDS physics or upstream assets.
"""

from __future__ import annotations

import math
import random

UAV_TESTPAD_SCENE_ID = "tpl_uav_testpad_fire"


def is_experimental_pad(config: dict, profile: dict | None) -> bool:
    prof = profile or {}
    return (
        prof.get("ground_surface") == "experimental_pad"
        or config.get("scene_id") == UAV_TESTPAD_SCENE_ID
    )


def uses_sunny_daylight(config: dict, profile: dict | None) -> bool:
    prof = profile or {}
    return prof.get("lighting_preset") == "sunny_daylight" or is_experimental_pad(config, prof)


def _mix_rgba(nodes, links, fac_socket_or_val, col_a, col_b):
    """Blender 3.6–4.5 compatible RGBA mix node."""
    try:
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        node.clamp_factor = True
        fac_in, a_in, b_in, out = node.inputs[0], node.inputs[6], node.inputs[7], node.outputs[2]
    except Exception:
        node = nodes.new("ShaderNodeMixRGB")
        node.use_clamp = True
        fac_in, a_in, b_in, out = node.inputs[0], node.inputs[1], node.inputs[2], node.outputs[0]

    if isinstance(fac_socket_or_val, (int, float)):
        fac_in.default_value = float(fac_socket_or_val)
    else:
        links.new(fac_socket_or_val, fac_in)

    if isinstance(col_a, (tuple, list)):
        a_in.default_value = tuple(col_a)
    else:
        links.new(col_a, a_in)

    if isinstance(col_b, (tuple, list)):
        b_in.default_value = tuple(col_b)
    else:
        links.new(col_b, b_in)
    return out


def _math(nodes, links, op: str, a, b=None, *, clamp: bool = False):
    node = nodes.new("ShaderNodeMath")
    node.operation = op
    node.use_clamp = clamp
    if isinstance(a, (int, float)):
        node.inputs[0].default_value = float(a)
    else:
        links.new(a, node.inputs[0])
    if b is not None:
        if isinstance(b, (int, float)):
            node.inputs[1].default_value = float(b)
        else:
            links.new(b, node.inputs[1])
    return node.outputs[0]


def apply_experimental_pad_ground(
    bpy,
    floor,
    fire_xy: tuple[float, float],
    fire_size: tuple[float, float],
    *,
    weather: str = "clear",
):
    """Build a multi-scale PBR weathered concrete/asphalt test pad with firepit scorch & ash."""
    mat = bpy.data.materials.new("UAV_Experimental_Pad_PBR")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    geom = nodes.new("ShaderNodeNewGeometry")
    pos = geom.outputs["Position"]

    # 1. Multi-scale weathered concrete/asphalt texture (macro stains, medium blotches, fine aggregate)
    macro_noise = nodes.new("ShaderNodeTexNoise")
    macro_noise.inputs["Scale"].default_value = 0.16
    macro_noise.inputs["Detail"].default_value = 6.0
    macro_noise.inputs["Roughness"].default_value = 0.68
    macro_noise.inputs["Distortion"].default_value = 0.25
    links.new(pos, macro_noise.inputs["Vector"])

    med_noise = nodes.new("ShaderNodeTexNoise")
    med_noise.inputs["Scale"].default_value = 1.8
    med_noise.inputs["Detail"].default_value = 9.0
    med_noise.inputs["Roughness"].default_value = 0.76
    links.new(pos, med_noise.inputs["Vector"])

    fine_noise = nodes.new("ShaderNodeTexNoise")
    fine_noise.inputs["Scale"].default_value = 22.0
    fine_noise.inputs["Detail"].default_value = 8.0
    fine_noise.inputs["Roughness"].default_value = 0.80
    links.new(pos, fine_noise.inputs["Vector"])

    # Fine aggregate speckle (Voronoi)
    grit_vor = nodes.new("ShaderNodeTexVoronoi")
    grit_vor.inputs["Scale"].default_value = 55.0
    links.new(pos, grit_vor.inputs["Vector"])

    # Organic hairline concrete cracks (warped Voronoi distance-to-edge)
    crack_warp = nodes.new("ShaderNodeVectorMath")
    crack_warp.operation = "ADD"
    links.new(pos, crack_warp.inputs[0])
    crack_shift = nodes.new("ShaderNodeVectorMath")
    crack_shift.operation = "SCALE"
    crack_shift.inputs["Scale"].default_value = 0.35
    links.new(med_noise.outputs["Color"], crack_shift.inputs[0])
    links.new(crack_shift.outputs["Vector"], crack_warp.inputs[1])

    crack_vor = nodes.new("ShaderNodeTexVoronoi")
    crack_vor.feature = "DISTANCE_TO_EDGE"
    crack_vor.inputs["Scale"].default_value = 0.45
    links.new(crack_warp.outputs["Vector"], crack_vor.inputs["Vector"])

    crack_mask = nodes.new("ShaderNodeMapRange")
    crack_mask.clamp = True
    crack_mask.inputs["From Min"].default_value = 0.0
    crack_mask.inputs["From Max"].default_value = 0.012
    crack_mask.inputs["To Min"].default_value = 0.42
    crack_mask.inputs["To Max"].default_value = 0.0
    links.new(crack_vor.outputs["Distance"], crack_mask.inputs["Value"])

    # Subtle concrete expansion joints (6m x 6m slabs, very thin & weathered)
    brick = nodes.new("ShaderNodeTexBrick")
    brick.offset = 0.0
    brick.inputs["Scale"].default_value = 0.165
    brick.inputs["Mortar Size"].default_value = 0.0022
    brick.inputs["Mortar Smooth"].default_value = 0.45
    brick.inputs["Brick Width"].default_value = 1.0
    brick.inputs["Row Height"].default_value = 1.0
    brick.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
    brick.inputs["Color2"].default_value = (0.96, 0.955, 0.94, 1.0)
    brick.inputs["Mortar"].default_value = (0.35, 0.34, 0.32, 1.0)
    links.new(pos, brick.inputs["Vector"])

    # Weathered outdoor asphalt-concrete albedo (realistic mid-dark outdoor reflectance)
    blend_var = _math(
        nodes,
        links,
        "ADD",
        _math(nodes, links, "MULTIPLY", macro_noise.outputs["Fac"], 0.58),
        _math(nodes, links, "MULTIPLY", med_noise.outputs["Fac"], 0.42),
        clamp=True,
    )
    concrete_ramp = nodes.new("ShaderNodeValToRGB")
    cr = concrete_ramp.color_ramp
    cr.elements[0].position = 0.18
    cr.elements[0].color = (0.095, 0.094, 0.090, 1.0)  # darker oil/weathered asphalt-concrete
    cr.elements[1].position = 0.84
    cr.elements[1].color = (0.245, 0.238, 0.222, 1.0)  # dusty warm sunlit concrete
    cr.elements.new(0.45).color = (0.148, 0.146, 0.140, 1.0)
    cr.elements.new(0.68).color = (0.198, 0.194, 0.184, 1.0)
    links.new(blend_var, concrete_ramp.inputs["Fac"])

    # Faint weathered expansion joints (35% blend so they never look like tiles)
    joint_fac = _math(nodes, links, "MULTIPLY", brick.outputs["Fac"], 0.35, clamp=True)
    pad_with_joints = _mix_rgba(
        nodes,
        links,
        joint_fac,
        concrete_ramp.outputs["Color"],
        (0.062, 0.060, 0.058, 1.0),
    )

    # Subtle cracks + fine aggregate speckle
    pad_with_cracks = _mix_rgba(
        nodes,
        links,
        crack_mask.outputs["Result"],
        pad_with_joints,
        (0.052, 0.050, 0.048, 1.0),
    )
    speckle = _math(
        nodes,
        links,
        "MULTIPLY",
        _math(nodes, links, "ADD", fine_noise.outputs["Fac"], grit_vor.outputs["Distance"]),
        0.16,
        clamp=True,
    )
    pad_color = _mix_rgba(nodes, links, speckle, pad_with_cracks, (0.075, 0.072, 0.068, 1.0))

    # 2. Organic radial scorch ring & ash bed around fire_xy
    fx, fy = float(fire_xy[0]), float(fire_xy[1])
    fire_r = max(0.35, 0.5 * math.hypot(float(fire_size[0]), float(fire_size[1])))

    fire_vec = nodes.new("ShaderNodeCombineXYZ")
    fire_vec.inputs["X"].default_value = fx
    fire_vec.inputs["Y"].default_value = fy
    fire_vec.inputs["Z"].default_value = 0.0

    sep = nodes.new("ShaderNodeSeparateXYZ")
    links.new(pos, sep.inputs["Vector"])
    ground_xy = nodes.new("ShaderNodeCombineXYZ")
    links.new(sep.outputs["X"], ground_xy.inputs["X"])
    links.new(sep.outputs["Y"], ground_xy.inputs["Y"])
    ground_xy.inputs["Z"].default_value = 0.0

    dist_node = nodes.new("ShaderNodeVectorMath")
    dist_node.operation = "DISTANCE"
    links.new(ground_xy.outputs["Vector"], dist_node.inputs[0])
    links.new(fire_vec.outputs["Vector"], dist_node.inputs[1])

    perturb = _math(
        nodes,
        links,
        "MULTIPLY",
        _math(nodes, links, "SUBTRACT", med_noise.outputs["Fac"], 0.5),
        fire_r * 0.85,
    )
    eff_dist = _math(nodes, links, "ADD", dist_node.outputs["Value"], perturb)

    scorch_map = nodes.new("ShaderNodeMapRange")
    scorch_map.interpolation_type = "SMOOTHSTEP"
    scorch_map.clamp = True
    scorch_map.inputs["From Min"].default_value = fire_r * 0.90
    scorch_map.inputs["From Max"].default_value = fire_r * 2.65
    scorch_map.inputs["To Min"].default_value = 0.86
    scorch_map.inputs["To Max"].default_value = 0.0
    links.new(eff_dist, scorch_map.inputs["Value"])

    ash_map = nodes.new("ShaderNodeMapRange")
    ash_map.interpolation_type = "SMOOTHSTEP"
    ash_map.clamp = True
    ash_map.inputs["From Min"].default_value = fire_r * 0.35
    ash_map.inputs["From Max"].default_value = fire_r * 1.18
    ash_map.inputs["To Min"].default_value = 0.72
    ash_map.inputs["To Max"].default_value = 0.0
    links.new(eff_dist, ash_map.inputs["Value"])

    ash_color = _mix_rgba(
        nodes,
        links,
        fine_noise.outputs["Fac"],
        (0.025, 0.024, 0.023, 1.0),
        (0.18, 0.175, 0.168, 1.0),
    )
    with_scorch = _mix_rgba(
        nodes,
        links,
        scorch_map.outputs["Result"],
        pad_color,
        (0.024, 0.022, 0.020, 1.0),
    )
    final_albedo = _mix_rgba(nodes, links, ash_map.outputs["Result"], with_scorch, ash_color)

    if weather == "rain":
        final_albedo = _mix_rgba(nodes, links, 0.42, final_albedo, (0.032, 0.034, 0.036, 1.0))

    links.new(final_albedo, bsdf.inputs["Base Color"])

    # 3. Spatially varying roughness
    rough_map = nodes.new("ShaderNodeMapRange")
    rough_map.clamp = True
    rough_map.inputs["From Min"].default_value = 0.22
    rough_map.inputs["From Max"].default_value = 0.80
    rough_map.inputs["To Min"].default_value = 0.20 if weather == "rain" else 0.68
    rough_map.inputs["To Max"].default_value = 0.46 if weather == "rain" else 0.94
    links.new(blend_var, rough_map.inputs["Value"])
    rough_scorch = _math(
        nodes,
        links,
        "MAXIMUM",
        rough_map.outputs["Result"],
        _math(nodes, links, "MULTIPLY", scorch_map.outputs["Result"], 0.96),
        clamp=True,
    )
    links.new(rough_scorch, bsdf.inputs["Roughness"])

    # 4. Multi-scale bump (subtle joint groove + cracks + coarse/fine aggregate grit)
    joint_bump = _math(nodes, links, "MULTIPLY", brick.outputs["Fac"], -0.22)
    crack_bump = _math(nodes, links, "MULTIPLY", crack_mask.outputs["Result"], -0.45)
    grit_bump = _math(
        nodes,
        links,
        "ADD",
        _math(nodes, links, "MULTIPLY", med_noise.outputs["Fac"], 0.42),
        _math(nodes, links, "MULTIPLY", fine_noise.outputs["Fac"], 0.58),
    )
    total_height = _math(
        nodes, links, "ADD", grit_bump, _math(nodes, links, "ADD", joint_bump, crack_bump)
    )
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.28
    bump.inputs["Distance"].default_value = 0.016
    links.new(total_height, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    if floor.data.materials:
        floor.data.materials[0] = mat
    else:
        floor.data.materials.append(mat)
    return mat


def enhance_untextured_props(bpy, fuel_objects: list[dict]):
    """Upgrade flat-shaded untextured fallback GLB props with realistic weathered PBR shaders."""
    for fuel in fuel_objects:
        name_lower = str(fuel.get("name", "")).lower()
        is_metal = "barrel" in name_lower or "tank" in name_lower or "桶" in name_lower
        for obj in fuel.get("meshes") or []:
            if obj.type != "MESH" or obj.data is None:
                continue
            for poly in obj.data.polygons:
                poly.use_smooth = True
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                mat.use_nodes = True
                nodes = mat.node_tree.nodes
                links = mat.node_tree.links
                # Skip real textured Poly Haven GLBs that already carry PBR image textures
                if any(n.type == "TEX_IMAGE" and n.image is not None for n in nodes):
                    continue
                bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is None:
                    continue
                base_col = tuple(bsdf.inputs["Base Color"].default_value)
                # Mute overly saturated pastel colors from simplified fallback GLBs
                muted = (
                    base_col[0] * 0.42 + 0.04,
                    base_col[1] * 0.42 + 0.04,
                    base_col[2] * 0.42 + 0.04,
                    1.0,
                )
                geom = nodes.new("ShaderNodeNewGeometry")
                pos = geom.outputs["Position"]

                grime = nodes.new("ShaderNodeTexNoise")
                grime.inputs["Scale"].default_value = 4.5 if is_metal else 8.0
                grime.inputs["Detail"].default_value = 8.0
                grime.inputs["Roughness"].default_value = 0.72
                links.new(pos, grime.inputs["Vector"])

                fine = nodes.new("ShaderNodeTexNoise")
                fine.inputs["Scale"].default_value = 26.0
                fine.inputs["Detail"].default_value = 6.0
                links.new(pos, fine.inputs["Vector"])

                patina_col = (0.14, 0.075, 0.042, 1.0) if is_metal else (0.12, 0.095, 0.068, 1.0)
                wear_map = nodes.new("ShaderNodeMapRange")
                wear_map.clamp = True
                wear_map.inputs["From Min"].default_value = 0.42
                wear_map.inputs["From Max"].default_value = 0.76
                wear_map.inputs["To Min"].default_value = 0.0
                wear_map.inputs["To Max"].default_value = 0.65
                links.new(grime.outputs["Fac"], wear_map.inputs["Value"])

                blended = _mix_rgba(nodes, links, wear_map.outputs["Result"], muted, patina_col)
                links.new(blended, bsdf.inputs["Base Color"])

                if is_metal and "Metallic" in bsdf.inputs:
                    bsdf.inputs["Metallic"].default_value = 0.55
                rough = nodes.new("ShaderNodeMapRange")
                rough.clamp = True
                rough.inputs["From Min"].default_value = 0.2
                rough.inputs["From Max"].default_value = 0.8
                rough.inputs["To Min"].default_value = 0.42 if is_metal else 0.72
                rough.inputs["To Max"].default_value = 0.88 if is_metal else 0.94
                links.new(grime.outputs["Fac"], rough.inputs["Value"])
                links.new(rough.outputs["Result"], bsdf.inputs["Roughness"])

                bump = nodes.new("ShaderNodeBump")
                bump.inputs["Strength"].default_value = 0.25 if is_metal else 0.38
                bump.inputs["Distance"].default_value = 0.01
                links.new(fine.outputs["Fac"], bump.inputs["Height"])
                links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])


def _charred_wood_material(bpy, fire_xy: tuple[float, float], fire_r: float, *, positive: bool):
    """PBR weathered timber + charcoal charring + subtle glowing ember cracks near core."""
    mat = bpy.data.materials.new("UAV_Charred_Firewood_PBR")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    geom = nodes.new("ShaderNodeNewGeometry")
    pos = geom.outputs["Position"]
    texcoord = nodes.new("ShaderNodeTexCoord")

    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (14.0, 14.0, 2.2)
    links.new(texcoord.outputs["Object"], mapping.inputs["Vector"])

    grain = nodes.new("ShaderNodeTexNoise")
    grain.inputs["Scale"].default_value = 2.4
    grain.inputs["Detail"].default_value = 8.0
    grain.inputs["Roughness"].default_value = 0.72
    links.new(mapping.outputs["Vector"], grain.inputs["Vector"])

    char_vor = nodes.new("ShaderNodeTexVoronoi")
    char_vor.feature = "DISTANCE_TO_EDGE"
    char_vor.inputs["Scale"].default_value = 28.0
    links.new(pos, char_vor.inputs["Vector"])

    fx, fy = float(fire_xy[0]), float(fire_xy[1])
    center = nodes.new("ShaderNodeCombineXYZ")
    center.inputs["X"].default_value = fx
    center.inputs["Y"].default_value = fy
    center.inputs["Z"].default_value = 0.08

    dist = nodes.new("ShaderNodeVectorMath")
    dist.operation = "DISTANCE"
    links.new(pos, dist.inputs[0])
    links.new(center.outputs["Vector"], dist.inputs[1])

    char_mask = nodes.new("ShaderNodeMapRange")
    char_mask.interpolation_type = "SMOOTHSTEP"
    char_mask.clamp = True
    char_mask.inputs["From Min"].default_value = fire_r * 0.25
    char_mask.inputs["From Max"].default_value = fire_r * 1.05
    char_mask.inputs["To Min"].default_value = 0.94
    char_mask.inputs["To Max"].default_value = 0.10
    links.new(dist.outputs["Value"], char_mask.inputs["Value"])

    wood_ramp = nodes.new("ShaderNodeValToRGB")
    wood_ramp.color_ramp.elements[0].position = 0.22
    wood_ramp.color_ramp.elements[0].color = (0.095, 0.058, 0.032, 1.0)
    wood_ramp.color_ramp.elements[1].position = 0.78
    wood_ramp.color_ramp.elements[1].color = (0.26, 0.165, 0.092, 1.0)
    links.new(grain.outputs["Fac"], wood_ramp.inputs["Fac"])

    final_col = _mix_rgba(
        nodes,
        links,
        char_mask.outputs["Result"],
        wood_ramp.outputs["Color"],
        (0.015, 0.014, 0.013, 1.0),
    )
    links.new(final_col, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.93

    bump_h = _math(
        nodes,
        links,
        "ADD",
        _math(nodes, links, "MULTIPLY", grain.outputs["Fac"], 0.6),
        _math(nodes, links, "MULTIPLY", char_vor.outputs["Distance"], 0.4),
    )
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.58
    bump.inputs["Distance"].default_value = 0.022
    links.new(bump_h, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Subtle glowing ember cracks (gated tightly so Mantaflow's Emit - ember mask stays full)
    if positive:
        crack_glow = nodes.new("ShaderNodeMapRange")
        crack_glow.clamp = True
        crack_glow.inputs["From Min"].default_value = 0.0
        crack_glow.inputs["From Max"].default_value = 0.09
        crack_glow.inputs["To Min"].default_value = 1.0
        crack_glow.inputs["To Max"].default_value = 0.0
        links.new(char_vor.outputs["Distance"], crack_glow.inputs["Value"])

        core_zone = nodes.new("ShaderNodeMapRange")
        core_zone.interpolation_type = "SMOOTHSTEP"
        core_zone.clamp = True
        core_zone.inputs["From Min"].default_value = fire_r * 0.15
        core_zone.inputs["From Max"].default_value = fire_r * 0.52
        core_zone.inputs["To Min"].default_value = 1.0
        core_zone.inputs["To Max"].default_value = 0.0
        links.new(dist.outputs["Value"], core_zone.inputs["Value"])

        ember_fac = _math(
            nodes,
            links,
            "MULTIPLY",
            crack_glow.outputs["Result"],
            core_zone.outputs["Result"],
            clamp=True,
        )
        ec = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
        if ec is not None:
            ec.default_value = (1.0, 0.22, 0.02, 1.0)
        es = bsdf.inputs.get("Emission Strength")
        if es is not None:
            links.new(_math(nodes, links, "MULTIPLY", ember_fac, 4.5), es)
    return mat


def _ash_mound_material(bpy):
    mat = bpy.data.materials.new("UAV_Ash_Bed_PBR")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    geom = nodes.new("ShaderNodeNewGeometry")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 18.0
    noise.inputs["Detail"].default_value = 8.0
    links.new(geom.outputs["Position"], noise.inputs["Vector"])
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.020, 0.018, 0.017, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.17, 0.165, 0.16, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.96
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.55
    bump.inputs["Distance"].default_value = 0.025
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_realistic_bonfire_pit(
    bpy,
    scene,
    fire_xy: tuple[float, float],
    fire_size: tuple[float, float],
    *,
    positive: bool = True,
    seed: int = 42,
):
    """Build a realistic stacked firewood/pallet bonfire pile + ash bed at (fx, fy)."""
    import bmesh
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(int(seed) + 701)
    fx, fy = float(fire_xy[0]), float(fire_xy[1])
    fw, fd = float(fire_size[0]), float(fire_size[1])
    fire_r = max(0.32, 0.5 * math.hypot(fw, fd))

    wood_mat = _charred_wood_material(bpy, fire_xy, fire_r, positive=positive)
    ash_mat = _ash_mound_material(bpy)
    created_meshes = []

    # 1. Irregular low ash & charcoal mound at the base
    bm_ash = bmesh.new()
    bmesh.ops.create_icosphere(bm_ash, subdivisions=3, radius=1.0)
    for v in bm_ash.verts:
        r_xy = math.hypot(v.co.x, v.co.y)
        jitter = 0.85 + 0.30 * rng.random()
        v.co.x *= fire_r * 1.02 * jitter
        v.co.y *= fire_r * 1.02 * jitter
        if v.co.z > 0:
            v.co.z = max(0.0, v.co.z * 0.08 * max(0.25, 1.0 - 0.55 * r_xy) * jitter)
        else:
            v.co.z = -0.02
    ash_mesh = bpy.data.meshes.new("uav_bonfire_ash_bed")
    bm_ash.to_mesh(ash_mesh)
    bm_ash.free()
    for poly in ash_mesh.polygons:
        poly.use_smooth = True
    ash_obj = bpy.data.objects.new("uav_bonfire_ash_bed", ash_mesh)
    ash_obj.location = (fx, fy, 0.0)
    ash_obj.data.materials.append(ash_mat)
    scene.collection.objects.link(ash_obj)
    created_meshes.append(ash_obj)

    # 2. Stacked logs, split timber, and charred pallet slats
    bm_wood = bmesh.new()

    def _add_log(center, length, radius, rot_euler, *, plank: bool = False):
        sub = bmesh.new()
        if plank:
            bmesh.ops.create_cube(sub, size=1.0)
            bmesh.ops.subdivide_edges(sub, edges=sub.edges[:], cuts=2, use_grid_fill=True)
            for v in sub.verts:
                v.co.x *= length
                v.co.y *= radius * 2.4
                v.co.z *= radius * 0.72
                v.co.x += rng.uniform(-0.006, 0.006)
                v.co.y += rng.uniform(-0.004, 0.004)
                v.co.z += rng.uniform(-0.004, 0.004)
        else:
            bmesh.ops.create_cone(
                sub,
                cap_ends=True,
                cap_tris=False,
                segments=12,
                radius1=radius * rng.uniform(0.88, 1.12),
                radius2=radius * rng.uniform(0.82, 1.08),
                depth=length,
            )
            rot_x = Matrix.Rotation(math.pi / 2.0, 4, "Y")
            bmesh.ops.transform(sub, matrix=rot_x, verts=sub.verts)
            for v in sub.verts:
                v.co.y *= rng.uniform(0.86, 1.14)
                v.co.z *= rng.uniform(0.86, 1.14)

        xform = Matrix.Translation(Vector(center)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
        bmesh.ops.transform(sub, matrix=xform, verts=sub.verts)

        tmp_mesh = bpy.data.meshes.new("_tmp_log")
        sub.to_mesh(tmp_mesh)
        sub.free()
        bm_wood.from_mesh(tmp_mesh)
        bpy.data.meshes.remove(tmp_mesh)

    # Bottom crib layer (7 longer logs/pallet slats forming a perimeter ring around the inner fire core)
    for i in range(7):
        ang = (i / 7.0) * math.pi * 2.0 + rng.uniform(-0.22, 0.22)
        radial = fire_r * rng.uniform(0.32, 0.56)
        cx = radial * math.cos(ang)
        cy = radial * math.sin(ang)
        length = fire_r * rng.uniform(1.35, 1.85)
        radius = rng.uniform(0.044, 0.064)
        _add_log(
            (cx, cy, radius + 0.012),
            length,
            radius,
            (rng.uniform(-0.08, 0.08), rng.uniform(-0.14, 0.14), ang + math.pi / 2.0),
            plank=(i % 3 == 0),
        )

    # Mid leaned teepee/stacked layer (9 angled firewood logs leaning inward over the fire cavity)
    for i in range(9):
        ang = (i / 9.0) * math.pi * 2.0 + rng.uniform(-0.24, 0.24)
        radial = fire_r * rng.uniform(0.28, 0.48)
        cx = radial * math.cos(ang)
        cy = radial * math.sin(ang)
        length = fire_r * rng.uniform(1.25, 1.65)
        radius = rng.uniform(0.034, 0.054)
        pitch = rng.uniform(0.38, 0.62)
        _add_log(
            (cx, cy, 0.14 + rng.uniform(0.0, 0.08)),
            length,
            radius,
            (rng.uniform(-0.12, 0.12), pitch, ang),
            plank=(i % 4 == 1),
        )

    # Top smaller kindling / broken pallet slats crisscrossing the upper core (6 pieces)
    for i in range(6):
        ang = (i / 6.0) * math.pi * 2.0 + rng.uniform(-0.3, 0.3)
        radial = fire_r * rng.uniform(0.14, 0.32)
        cx = radial * math.cos(ang)
        cy = radial * math.sin(ang)
        length = fire_r * rng.uniform(0.75, 1.18)
        radius = rng.uniform(0.022, 0.036)
        _add_log(
            (cx, cy, 0.22 + rng.uniform(0.0, 0.09)),
            length,
            radius,
            (rng.uniform(-0.2, 0.2), rng.uniform(0.35, 0.68), ang),
            plank=(i % 2 == 0),
        )

    wood_mesh = bpy.data.meshes.new("uav_bonfire_woodpile")
    bm_wood.to_mesh(wood_mesh)
    bm_wood.free()
    for poly in wood_mesh.polygons:
        poly.use_smooth = True
    wood_obj = bpy.data.objects.new("uav_bonfire_woodpile", wood_mesh)
    wood_obj.location = (fx, fy, 0.0)
    wood_obj.data.materials.append(wood_mat)
    scene.collection.objects.link(wood_obj)
    created_meshes.append(wood_obj)
    return created_meshes


def build_bonfire_inner_emitter(
    bpy,
    scene,
    fire_xy: tuple[float, float],
    fire_size: tuple[float, float],
    *,
    name: str = "uav_bonfire_inner_emitter",
    seed: int = 42,
):
    """Build an irregular multi-pocket emitter nestled INSIDE the woodpile (replaces cylinder)."""
    import bmesh
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(int(seed) + 1307)
    fx, fy = float(fire_xy[0]), float(fire_xy[1])
    fw, fd = float(fire_size[0]), float(fire_size[1])
    fire_r = max(0.28, 0.5 * math.hypot(fw, fd))

    bm = bmesh.new()

    def _add_pocket(offset, radii, rot_euler):
        sub = bmesh.new()
        bmesh.ops.create_icosphere(sub, subdivisions=2, radius=1.0)
        for v in sub.verts:
            jitter = 0.72 + 0.55 * rng.random()
            v.co.x *= radii[0] * jitter
            v.co.y *= radii[1] * jitter
            v.co.z *= radii[2] * jitter
        xform = Matrix.Translation(Vector(offset)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
        bmesh.ops.transform(sub, matrix=xform, verts=sub.verts)
        tmp = bpy.data.meshes.new("_tmp_pocket")
        sub.to_mesh(tmp)
        sub.free()
        bm.from_mesh(tmp)
        bpy.data.meshes.remove(tmp)

    # Central glowing ember heart nestled inside the lower log cavity
    _add_pocket(
        (rng.uniform(-0.05, 0.05), rng.uniform(-0.05, 0.05), 0.16),
        (fire_r * 0.38, fire_r * 0.34, 0.14),
        (rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2), rng.uniform(0, math.pi)),
    )

    # 8 asymmetric burning wood-gap pockets at staggered heights & radii (never a circular ring)
    for i in range(8):
        ang = (i / 8.0) * math.pi * 2.0 + rng.uniform(-0.40, 0.40)
        radial = fire_r * rng.uniform(0.18, 0.52)
        ox = radial * math.cos(ang)
        oy = radial * math.sin(ang)
        oz = rng.uniform(0.10, 0.34)
        _add_pocket(
            (ox, oy, oz),
            (
                fire_r * rng.uniform(0.16, 0.30),
                fire_r * rng.uniform(0.10, 0.20),
                rng.uniform(0.08, 0.16),
            ),
            (rng.uniform(-0.4, 0.4), rng.uniform(-0.4, 0.4), ang + rng.uniform(-0.5, 0.5)),
        )

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = (fx, fy, 0.0)
    obj.hide_render = True
    scene.collection.objects.link(obj)
    return obj


def apply_sunny_daylight_world(
    bpy,
    scene,
    *,
    weather: str = "clear",
    dimming: float = 1.0,
    fire_xy: tuple[float, float] | None = None,
    positive: bool = True,
):
    """Configure physically based Nishita sky, AgX tone mapping, crisp sun angle, and fire bounce."""
    try:
        scene.view_settings.view_transform = "AgX"
        try:
            scene.view_settings.look = "AgX - Medium High Contrast"
        except TypeError:
            scene.view_settings.look = "None"
        scene.view_settings.exposure = -0.25 if weather == "clear" else -0.05
    except TypeError:
        try:
            scene.view_settings.view_transform = "Filmic"
            scene.view_settings.look = "Medium High Contrast"
            scene.view_settings.exposure = -0.15
        except TypeError:
            pass

    scene.world.use_nodes = True
    nodes = scene.world.node_tree.nodes
    links = scene.world.node_tree.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputWorld")
    bg = nodes.new("ShaderNodeBackground")
    links.new(bg.outputs["Background"], out.inputs["Surface"])

    if weather == "clear":
        sky = nodes.new("ShaderNodeTexSky")
        sky.sky_type = "NISHITA"
        if hasattr(sky, "sun_disc"):
            sky.sun_disc = False
        if hasattr(sky, "sun_elevation"):
            sky.sun_elevation = math.radians(44.0)
        if hasattr(sky, "sun_rotation"):
            sky.sun_rotation = math.radians(130.0)
        if hasattr(sky, "altitude"):
            sky.altitude = 180.0
        if hasattr(sky, "air_density"):
            sky.air_density = 1.15
        if hasattr(sky, "dust_density"):
            sky.dust_density = 1.25
        if hasattr(sky, "ozone_density"):
            sky.ozone_density = 1.0
        links.new(sky.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 0.24 * float(dimming)
    else:
        overcast = {
            "fog": ((0.55, 0.58, 0.62), 0.45),
            "rain": ((0.36, 0.40, 0.46), 0.35),
            "snow": ((0.64, 0.68, 0.74), 0.48),
        }
        col, strength = overcast.get(weather, ((0.50, 0.56, 0.64), 0.40))
        bg.inputs["Color"].default_value = (*col, 1.0)
        bg.inputs["Strength"].default_value = strength * float(dimming)

    for obj in scene.objects:
        if obj.type == "LIGHT" and obj.data.type == "SUN":
            obj.data.angle = math.radians(0.65 if weather == "clear" else 8.0)
            if weather != "clear":
                obj.data.energy *= 0.35

    fire_lamp = None
    if positive and fire_xy is not None:
        bpy.ops.object.light_add(type="POINT", location=(float(fire_xy[0]), float(fire_xy[1]), 0.38))
        fire_lamp = bpy.context.object
        fire_lamp.name = "uav_bonfire_bounce"
        fire_lamp.data.color = (1.0, 0.44, 0.12)
        fire_lamp.data.energy = 95.0
        fire_lamp.data.shadow_soft_size = 0.24

    return bg, fire_lamp


def fit_ground_to_camera(scene, camera, floor, lx: float, ly: float, *, min_span_m: float = 80.0):
    """Extend the ground plane to fully cover the oblique UAV camera frustum without visible edges."""
    position = camera.location
    rays = [
        camera.rotation_euler.to_matrix() @ corner
        for corner in camera.data.view_frame(scene=scene)
    ]
    if all(ray.z < -1e-4 for ray in rays):
        footprint = [position + ray * ((-0.01 - position.z) / ray.z) for ray in rays]
        left = min(0.0, *(pt.x for pt in footprint))
        right = max(lx, *(pt.x for pt in footprint))
        bottom = min(0.0, *(pt.y for pt in footprint))
        top = max(ly, *(pt.y for pt in footprint))
        span_x = max(min_span_m, 1.35 * (right - left))
        span_y = max(min_span_m, 1.35 * (top - bottom))
        floor.location.x = (left + right) / 2.0
        floor.location.y = (bottom + top) / 2.0
        floor.dimensions = (span_x, span_y, 0.1)
        max_dist = max((pt - position).length for pt in footprint)
        camera.data.clip_end = max(camera.data.clip_end, max(160.0, 1.5 * max_dist))
    else:
        floor.location.x = lx / 2.0
        floor.location.y = ly / 2.0
        floor.dimensions = (max(min_span_m, lx * 8.0), max(min_span_m, ly * 8.0), 0.1)
        camera.data.clip_end = max(camera.data.clip_end, 200.0)
