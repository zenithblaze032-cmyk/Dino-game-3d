"""Scene construction: dino rig, obstacle templates, desert world, sky & lights."""

import math
import random
import bpy
from mathutils import Vector, Euler

from .config import (
    DINO_X, SKINS, DIFFICULTY, CACTUS_VARIANTS, OBSTACLE_TYPES,
    hex_to_linear, lerp, clamp,
)
from .meshkit import (
    GeoBuilder, get_material, get_emission_material,
    make_mesh_object, make_empty, clone_hierarchy, iter_hierarchy,
)

SKIN_MAT_NAMES = ("Dino_Skin_Main", "Dino_Skin_Dark", "Dino_Skin_Belly")
LEG_L1 = 0.50
LEG_L2 = 0.56


# -----------------------------------------------------------------------------
# Collections & scene lookup helpers
# -----------------------------------------------------------------------------
def ensure_collection(name, parent=None):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        target = parent if parent is not None else bpy.context.scene.collection
        target.children.link(col)
    elif parent is not None and col.name not in parent.children:
        try:
            parent.children.link(col)
        except Exception:
            pass
    return col


def exclude_collection_from_viewlayer(col_name, view_layer=None):
    vl = view_layer or bpy.context.view_layer

    def _find(lc):
        if lc.name == col_name:
            return lc
        for ch in lc.children:
            r = _find(ch)
            if r is not None:
                return r
        return None

    found = _find(vl.layer_collection)
    if found is not None:
        found.exclude = True


def clear_game_collections():
    """Remove all game-owned collections/objects/materials/meshes for a clean rebuild."""
    names = (
        "DINO_WORLD", "DINO_CHARACTERS", "DINO_OBSTACLES", "DINO_ENV",
        "DINO_LIGHTS", "DINO_TEMPLATES", "DINO_HUD_3D", "DINO_FX",
    )
    for name in names:
        col = bpy.data.collections.get(name)
        if col is not None:
            for obj in list(col.all_objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(col)
    # Also purge leftover objects by name prefix (safety)
    for obj in list(bpy.data.objects):
        if obj.name.startswith(("Dino_", "Obs_", "Env_", "Sky_", "Dino3D_")):
            bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0 and mesh.name.startswith(("Dino", "Obs", "Env", "Sky")):
            bpy.data.meshes.remove(mesh)


# -----------------------------------------------------------------------------
# Materials
# -----------------------------------------------------------------------------
def build_skin_materials(skin_key="EMERALD"):
    label, main_hex, dark_hex, belly_hex = SKINS.get(skin_key, SKINS["EMERALD"])
    metallic = 0.65 if skin_key == "CLASSIC" else 0.0
    rough = 0.28 if skin_key == "CLASSIC" else 0.52
    m_main = get_material(SKIN_MAT_NAMES[0], main_hex, roughness=rough, metallic=metallic, specular=0.45)
    m_dark = get_material(SKIN_MAT_NAMES[1], dark_hex, roughness=rough, metallic=metallic * 0.8, specular=0.4)
    m_belly = get_material(SKIN_MAT_NAMES[2], belly_hex, roughness=0.62, metallic=0.0, specular=0.3)
    # Force refresh in case material was cached
    for mat, hx in ((m_main, main_hex), (m_dark, dark_hex), (m_belly, belly_hex)):
        col = hex_to_linear(hx)
        mat.diffuse_color = col
        mat.metallic = metallic if mat != m_belly else 0.0
        mat.roughness = rough if mat != m_belly else 0.62
        bsdf = next((n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = col
            bsdf.inputs["Metallic"].default_value = mat.metallic
            bsdf.inputs["Roughness"].default_value = mat.roughness
            if "Subsurface Weight" in bsdf.inputs:
                bsdf.inputs["Subsurface Weight"].default_value = 0.0 if skin_key == "CLASSIC" else 0.08
            # Add procedural reptilian scale bump, roughness map, AO, and Fresnel rim
            if skin_key != "CLASSIC" and not any(n.type == 'BUMP' for n in mat.node_tree.nodes):
                nt = mat.node_tree
                tex_coord = nt.nodes.new('ShaderNodeTexCoord')
                vor = nt.nodes.new('ShaderNodeTexVoronoi')
                vor.inputs['Scale'].default_value = 28.0
                vor.feature = 'F1'
                bump = nt.nodes.new('ShaderNodeBump')
                bump.inputs['Strength'].default_value = 0.14
                bump.inputs['Distance'].default_value = 0.02
                nt.links.new(tex_coord.outputs['Object'], vor.inputs['Vector'])
                nt.links.new(vor.outputs['Distance'], bump.inputs['Height'])
                nt.links.new(bump.outputs['Normal'], bsdf.inputs['Normal'])

                # Procedural roughness map
                r_noise = nt.nodes.new('ShaderNodeTexNoise')
                r_noise.inputs['Scale'].default_value = 12.0
                r_noise.inputs['Detail'].default_value = 4.0
                nt.links.new(tex_coord.outputs['Object'], r_noise.inputs['Vector'])
                r_ramp = nt.nodes.new('ShaderNodeValToRGB')
                r_ramp.color_ramp.elements[0].color = (0.36, 0.36, 0.36, 1.0)
                r_ramp.color_ramp.elements[1].color = (0.68, 0.68, 0.68, 1.0)
                nt.links.new(r_noise.outputs['Fac'], r_ramp.inputs['Fac'])
                nt.links.new(r_ramp.outputs['Color'], bsdf.inputs['Roughness'])

                # Ambient Occlusion multiplied into Base Color
                ao = nt.nodes.new('ShaderNodeAmbientOcclusion')
                ao.inputs['Color'].default_value = col
                ao.inputs['Distance'].default_value = 0.45
                nt.links.new(ao.outputs['Color'], bsdf.inputs['Base Color'])

                # Fresnel rim light
                lw = nt.nodes.new('ShaderNodeLayerWeight')
                lw.inputs['Blend'].default_value = 0.35
                rim_ramp = nt.nodes.new('ShaderNodeValToRGB')
                rim_ramp.color_ramp.elements[0].position = 0.55
                rim_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
                rim_ramp.color_ramp.elements[1].position = 0.95
                rim_ramp.color_ramp.elements[1].color = col
                nt.links.new(lw.outputs['Facing'], rim_ramp.inputs['Fac'])
                if "Emission Color" in bsdf.inputs:
                    nt.links.new(rim_ramp.outputs['Color'], bsdf.inputs['Emission Color'])
                    bsdf.inputs['Emission Strength'].default_value = 0.22
    return m_main, m_dark, m_belly


def apply_skin(skin_key):
    build_skin_materials(skin_key)


# -----------------------------------------------------------------------------
# Dino character (articulated, 2-bone IK legs, joint pivots as Empties)
# -----------------------------------------------------------------------------
def _get_ink_material():
    """Return backface-culled black ink material for inverted-hull toon outlines."""
    mat = bpy.data.materials.get("Dino_InkOutline")
    if mat is None:
        mat = bpy.data.materials.new("Dino_InkOutline")
    mat.use_nodes = True
    mat.use_backface_culling = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (0.01, 0.01, 0.012, 1.0)
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    mat.diffuse_color = (0.01, 0.01, 0.012, 1.0)
    return mat


def _add_toon_outline(obj, thickness=0.035):
    """Apply smooth shading + inverted-hull Solidify ink outline for comic/toon style."""
    if obj is None or obj.type != 'MESH':
        return
    for poly in obj.data.polygons:
        poly.use_smooth = True
    ink = _get_ink_material()
    if ink.name not in [m.name for m in obj.data.materials if m is not None]:
        obj.data.materials.append(ink)
    ink_idx = [m.name for m in obj.data.materials if m is not None].index(ink.name)
    sol = obj.modifiers.new(name="ToonOutline", type='SOLIDIFY')
    sol.thickness = thickness
    sol.offset = 1.0
    sol.use_flip_normals = True
    sol.material_offset = ink_idx


def build_dino(collection, skin_key="EMERALD"):
    m_main, m_dark, m_belly = build_skin_materials(skin_key)
    m_white = get_material("Dino_EyeWhite", "#FFFFFF", roughness=0.25, specular=0.6)
    m_black = get_material("Dino_Pupil", "#15191E", roughness=0.2, specular=0.5)
    m_claw = get_material("Dino_Claw", "#F4EFE4", roughness=0.4)
    m_tooth = get_material("Dino_Teeth", "#FFFDF5", roughness=0.35)
    m_mouth = get_material("Dino_Mouth", "#7A2E35", roughness=0.7)
    m_tongue = get_material("Dino_Tongue", "#E56B7B", roughness=0.55)
    m_nostril = get_material("Dino_Nostril", "#1E3322", roughness=0.6)

    root = make_empty("Dino_Root", collection, location=(DINO_X, 0.0, 0.0), size=1.2)
    root["dino_part"] = "root"

    def part(role, obj):
        obj["dino_part"] = role
        return obj

    body = part("body", make_empty("Dino_BodyPivot", collection, (0.0, 0.0, 1.32), root, 0.4))

    # Torso & belly (sculpted organic T-Rex body)
    g = GeoBuilder()
    # Main ribcage / chest
    g.sphere((0.18, 0.0, 0.14), 0.72, m_main, scale=(1.32, 0.84, 0.94), segments=18, rings=12)
    # Muscular pelvis / haunches
    g.sphere((-0.44, 0.0, -0.08), 0.68, m_main, scale=(1.15, 0.88, 0.92), segments=16, rings=10)
    # Shoulder & back muscle bridge
    g.cylinder((-0.38, 0.0, 0.10), 0.56, 1.05, m_main, vertices=14, r_top=0.58, rot=(0, math.pi / 2 - 0.12, 0))
    # Dark hip/flank markings for organic patterning
    for sy in (-1.0, 1.0):
        g.sphere((-0.48, sy * 0.50, -0.02), 0.34, m_dark, scale=(1.18, 0.36, 0.95), segments=12, rings=8)
        g.sphere((0.25, sy * 0.48, 0.24), 0.24, m_dark, scale=(1.30, 0.30, 0.75), segments=10, rings=8)
    mesh = g.build_mesh("Dino_TorsoMesh")
    part("torso_mesh", make_mesh_object("Dino_TorsoMesh", mesh, collection, (0, 0, 0), body))

    gb = GeoBuilder()
    gb.sphere((0.26, 0.0, -0.18), 0.60, m_belly, scale=(1.34, 0.78, 0.76), segments=16, rings=10)
    gb.sphere((-0.24, 0.0, -0.26), 0.52, m_belly, scale=(1.15, 0.76, 0.72), segments=14, rings=8)
    # Belly scale ribs
    for zz, xx in ((-0.46, 0.22), (-0.30, 0.34), (-0.12, 0.44), (0.06, 0.50)):
        gb.cylinder((xx, 0.0, zz), 0.46, 0.04, m_dark, vertices=14, r_top=0.46, rot=(0, 0.15, 0))
    part("belly_mesh", make_mesh_object("Dino_BellyMesh", gb.build_mesh("Dino_BellyMesh"), collection, (0, 0, 0), body))

    # Back scutes (organic dorsal osteoderms along spine)
    gs = GeoBuilder()
    for sx, sz, sc in ((-0.86, 0.52, 0.28), (-0.52, 0.62, 0.34), (-0.16, 0.68, 0.36), (0.20, 0.72, 0.32), (0.54, 0.70, 0.24)):
        gs.cone((sx - sc * 0.2, 0.0, sz + sc * 0.9), (sx, 0.0, sz - 0.04), sc * 0.45, m_dark, vertices=8)
    part("scutes_mesh", make_mesh_object("Dino_ScutesMesh", gs.build_mesh("Dino_ScutesMesh"), collection, (0, 0, 0), body))

    # Neck (muscular S-curve)
    neck = part("neck", make_empty("Dino_NeckPivot", collection, (0.76, 0.0, 0.52), body, 0.3))
    gn = GeoBuilder()
    gn.cylinder((0.18, 0.0, 0.28), 0.54, 0.98, m_main, vertices=14, r_top=0.44, rot=(0, 0.22, 0))
    gn.sphere((0.06, 0.0, 0.04), 0.52, m_main, scale=(1.0, 0.88, 0.95), segments=14, rings=8)
    gn.cylinder((0.30, 0.0, 0.22), 0.42, 0.84, m_belly, vertices=12, r_top=0.32, rot=(0, 0.24, 0))
    gn.cone((-0.26, 0.0, 0.68), (-0.10, 0.0, 0.44), 0.13, m_dark, vertices=8)
    make_mesh_object("Dino_NeckMesh", gn.build_mesh("Dino_NeckMesh"), collection, (0, 0, 0), neck)

    # Head (sculpted T-Rex skull with tapered snout & brow ridges)
    head = part("head", make_empty("Dino_HeadPivot", collection, (0.24, 0.0, 0.74), neck, 0.3))
    gh = GeoBuilder()
    # Cranium
    gh.sphere((0.12, 0.0, 0.28), 0.54, m_main, scale=(1.15, 0.94, 0.88), segments=16, rings=10)
    # Tapered snout
    gh.cylinder((0.66, 0.0, 0.24), 0.46, 0.94, m_main, vertices=14, r_top=0.30, rot=(0, math.pi / 2 + 0.06, 0))
    gh.sphere((1.06, 0.0, 0.20), 0.30, m_main, scale=(1.10, 0.88, 0.84), segments=12, rings=8)
    # Snout bridge & brow ridges
    gh.cylinder((0.58, 0.0, 0.56), 0.22, 0.72, m_dark, vertices=10, r_top=0.14, rot=(0, math.pi / 2 + 0.12, 0))
    for sy in (-1.0, 1.0):
        gh.sphere((0.46, sy * 0.42, 0.62), 0.16, m_dark, scale=(2.1, 0.65, 0.60), segments=10, rings=6)
        gh.sphere((-0.02, sy * 0.46, 0.14), 0.20, m_dark, scale=(1.2, 0.45, 0.85), segments=10, rings=6)
    # Upper teeth (sharp conical fangs)
    for tx, tz, tr in ((0.36, -0.06, 0.055), (0.56, -0.05, 0.06), (0.76, -0.04, 0.055), (0.94, -0.03, 0.045)):
        for sy in (-1.0, 1.0):
            gh.cone((tx, sy * 0.30, tz - 0.14), (tx, sy * 0.30, tz), tr, m_tooth, vertices=8)
    make_mesh_object("Dino_HeadMesh", gh.build_mesh("Dino_HeadMesh"), collection, (0, 0, 0), head)

    # Eyes (spherical eyeballs with glossy pupils, tucked under brow ridges)
    ge = GeoBuilder()
    for sy in (-1.0, 1.0):
        ge.sphere((0.46, sy * 0.44, 0.42), 0.16, m_white, scale=(1.0, 0.65, 1.0), segments=12, rings=8)
        ge.sphere((0.50, sy * 0.50, 0.42), 0.09, m_black, scale=(1.0, 0.60, 1.1), segments=10, rings=6)
        ge.sphere((0.53, sy * 0.53, 0.46), 0.032, m_white, segments=8, rings=6)
    make_mesh_object("Dino_EyesOpen", ge.build_mesh("Dino_EyesOpen"), collection, (0, 0, 0), head)

    gx = GeoBuilder()
    for sy in (-1.0, 1.0):
        gx.box((0.48, sy * 0.48, 0.42), (0.30, 0.06, 0.07), m_black, bevel=0.02, rot=(0, 0.78, 0))
        gx.box((0.48, sy * 0.48, 0.42), (0.30, 0.06, 0.07), m_black, bevel=0.02, rot=(0, -0.78, 0))
    eyes_dead = make_mesh_object("Dino_EyesDead", gx.build_mesh("Dino_EyesDead"), collection, (0, 0, 0), head)
    eyes_dead.scale = (0.0, 0.0, 0.0)
    eyes_dead["dino_part"] = "eyes_dead"
    eyes_open_obj = bpy.data.objects.get("Dino_EyesOpen")
    if eyes_open_obj is not None:
        eyes_open_obj["dino_part"] = "eyes_open"

    # Nostrils (positioned on the tapered snout tip)
    gn2 = GeoBuilder()
    gn2.sphere((1.12, -0.18, 0.36), 0.065, m_nostril, scale=(1.1, 0.7, 0.9), segments=10, rings=6)
    gn2.sphere((1.12, 0.18, 0.36), 0.065, m_nostril, scale=(1.1, 0.7, 0.9), segments=10, rings=6)
    make_mesh_object("Dino_Nostrils", gn2.build_mesh("Dino_Nostrils"), collection, (0, 0, 0), head)

    # Jaw (tapered organic lower jaw with conical teeth)
    jaw = part("jaw", make_empty("Dino_JawPivot", collection, (0.04, 0.0, -0.04), head, 0.2))
    gj = GeoBuilder()
    gj.cylinder((0.54, 0.0, -0.08), 0.40, 0.96, m_main, vertices=14, r_top=0.22, rot=(0, math.pi / 2 + 0.04, 0))
    gj.sphere((0.98, 0.0, -0.10), 0.22, m_main, scale=(1.1, 0.85, 0.75), segments=12, rings=8)
    gj.sphere((0.46, 0.0, 0.01), 0.34, m_tongue, scale=(1.4, 0.72, 0.22), segments=12, rings=6)
    gj.cylinder((0.48, 0.0, -0.01), 0.36, 0.84, m_mouth, vertices=12, r_top=0.18, rot=(0, math.pi / 2, 0))
    for tx, tr in ((0.44, 0.045), (0.64, 0.05), (0.82, 0.045), (0.96, 0.038)):
        for sy in (-1.0, 1.0):
            gj.cone((tx, sy * 0.24, 0.11), (tx, sy * 0.24, 0.0), tr, m_tooth, vertices=8)
    make_mesh_object("Dino_JawMesh", gj.build_mesh("Dino_JawMesh"), collection, (0, 0, 0), jaw)

    # Tail (2 articulated organic segments with dorsal scutes)
    tail1 = part("tail1", make_empty("Dino_TailPivot1", collection, (-0.90, 0.0, -0.04), body, 0.3))
    gt1 = GeoBuilder()
    gt1.cylinder((-0.52, 0.0, 0.08), 0.48, 1.24, m_main, vertices=14, r_top=0.26, rot=(0, math.pi / 2 - 0.14, 0))
    gt1.sphere((-0.04, 0.0, 0.02), 0.48, m_main, segments=14, rings=8)
    gt1.cone((-0.44, 0.0, 0.50), (-0.36, 0.0, 0.28), 0.11, m_dark, vertices=8)
    gt1.cone((-0.82, 0.0, 0.48), (-0.74, 0.0, 0.26), 0.09, m_dark, vertices=8)
    make_mesh_object("Dino_TailMesh1", gt1.build_mesh("Dino_TailMesh1"), collection, (0, 0, 0), tail1)

    tail2 = part("tail2", make_empty("Dino_TailPivot2", collection, (-1.06, 0.0, 0.22), tail1, 0.2))
    gt2 = GeoBuilder()
    gt2.cylinder((-0.60, 0.0, 0.10), 0.26, 1.32, m_main, vertices=12, r_top=0.04, rot=(0, math.pi / 2 - 0.16, 0))
    gt2.cone((-0.34, 0.0, 0.32), (-0.28, 0.0, 0.16), 0.07, m_dark, vertices=8)
    make_mesh_object("Dino_TailMesh2", gt2.build_mesh("Dino_TailMesh2"), collection, (0, 0, 0), tail2)

    # Muscular little T-Rex arms with 2-clawed hands
    for side, sy in (("l", -1.0), ("r", 1.0)):
        arm = part(f"arm_{side}", make_empty(f"Dino_ArmPivot_{side.upper()}", collection,
                                             (0.76, sy * 0.52, -0.10), body, 0.15))
        ga = GeoBuilder()
        ga.sphere((0.0, 0.0, 0.0), 0.15, m_main, segments=10, rings=8)
        ga.cylinder((0.12, 0.0, -0.16), 0.13, 0.36, m_main, vertices=10, r_top=0.10, rot=(0, -0.55, 0))
        ga.cylinder((0.32, 0.0, -0.32), 0.10, 0.28, m_main, vertices=10, r_top=0.08, rot=(0, math.pi / 2 - 0.2, 0))
        ga.cone((0.54, sy * 0.05, -0.34), (0.43, sy * 0.05, -0.33), 0.042, m_claw, vertices=8)
        ga.cone((0.52, -sy * 0.05, -0.38), (0.41, -sy * 0.05, -0.37), 0.038, m_claw, vertices=8)
        make_mesh_object(f"Dino_ArmMesh_{side.upper()}", ga.build_mesh(f"Dino_ArmMesh_{side.upper()}"), collection, (0, 0, 0), arm)

    # Legs with 2-bone IK pivots (muscular organic thigh, sleek shin, 3-toed foot)
    for side, sy in (("l", -1.0), ("r", 1.0)):
        hip = part(f"hip_{side}", make_empty(f"Dino_Hip_{side.upper()}", collection,
                                             (-0.18, sy * 0.42, 1.02), root, 0.2))
        thigh = part(f"thigh_{side}", make_empty(f"Dino_ThighPivot_{side.upper()}", collection,
                                                 (0.0, 0.0, 0.0), hip, 0.15))
        gth = GeoBuilder()
        gth.sphere((0.0, 0.0, -0.05), 0.34, m_main, scale=(1.1, 0.78, 1.25), segments=14, rings=10)
        gth.cylinder((0.0, 0.0, -LEG_L1 * 0.50), 0.32, LEG_L1 + 0.10, m_main, vertices=14, r_top=0.20)
        make_mesh_object(f"Dino_ThighMesh_{side.upper()}", gth.build_mesh(f"Dino_ThighMesh_{side.upper()}"), collection, (0, 0, 0), thigh)

        shin = part(f"shin_{side}", make_empty(f"Dino_ShinPivot_{side.upper()}", collection,
                                               (0.0, 0.0, -LEG_L1), thigh, 0.12))
        gsh = GeoBuilder()
        gsh.sphere((0.0, 0.0, 0.0), 0.19, m_main, segments=12, rings=8)
        gsh.cylinder((0.0, 0.0, -LEG_L2 * 0.50), 0.18, LEG_L2 + 0.06, m_main, vertices=12, r_top=0.13)
        make_mesh_object(f"Dino_ShinMesh_{side.upper()}", gsh.build_mesh(f"Dino_ShinMesh_{side.upper()}"), collection, (0, 0, 0), shin)

        foot = part(f"foot_{side}", make_empty(f"Dino_FootPivot_{side.upper()}", collection,
                                               (0.0, 0.0, -LEG_L2), shin, 0.1))
        gf = GeoBuilder()
        gf.sphere((0.04, 0.0, 0.11), 0.18, m_dark, scale=(1.4, 1.15, 0.75), segments=12, rings=8)
        for fy, fl in ((-0.14, 0.38), (0.0, 0.44), (0.14, 0.38)):
            gf.cylinder((0.26, fy, 0.08), 0.08, fl, m_dark, vertices=10, r_top=0.05, rot=(0, math.pi / 2 + 0.08, 0))
            gf.cone((0.30 + fl * 0.85, fy, 0.05), (0.24 + fl * 0.60, fy, 0.08), 0.055, m_claw, vertices=8)
        make_mesh_object(f"Dino_FootMesh_{side.upper()}", gf.build_mesh(f"Dino_FootMesh_{side.upper()}"), collection, (0, 0, 0), foot)

    bind_rig(root)
    for mname in ("Dino_TorsoMesh", "Dino_BellyMesh", "Dino_NeckMesh", "Dino_HeadMesh",
                  "Dino_JawMesh", "Dino_TailMesh1", "Dino_TailMesh2",
                  "Dino_ThighMesh_L", "Dino_ThighMesh_R", "Dino_ShinMesh_L", "Dino_ShinMesh_R",
                  "Dino_FootMesh_L", "Dino_FootMesh_R", "Dino_ArmMesh_L", "Dino_ArmMesh_R"):
        _add_toon_outline(bpy.data.objects.get(mname), thickness=0.032)
    pose_dino(bind_rig(root), state="READY", dino_z=0.0, dino_vz=0.0, on_ground=True,
              ducking=False, anim_phase=0.0, speed=14.0, death_timer=0.0, death_z=0.0)
    return root


def bind_rig(root_obj=None):
    """Resolve dino rig pivots by 'dino_part' custom prop (survives .blend reload)."""
    rig = {}
    objs = root_obj.children_recursive if root_obj is not None else bpy.data.objects
    for obj in objs:
        role = obj.get("dino_part")
        if role:
            rig[role] = obj
    if root_obj is not None and "root" not in rig:
        rig["root"] = root_obj
    return rig


def _solve_leg_ik(rig, side, target_x, ankle_z_rel_ground, hip_z, foot_pitch=0.0):
    """Position thigh/shin/foot so ankle lands at (target_x, ankle_z_rel_ground) in root space."""
    hip_obj = rig.get(f"hip_{side}")
    thigh = rig.get(f"thigh_{side}")
    shin = rig.get(f"shin_{side}")
    foot = rig.get(f"foot_{side}")
    if not all((hip_obj, thigh, shin, foot)):
        return
    hip_obj.location.z = hip_z
    # FootPivot origin sits at the sole of the foot (local z=0 is bottom of foot box),
    # so FootPivot should land directly at the desired foot-bottom Z.
    dx = target_x
    dz = ankle_z_rel_ground - hip_z
    d = math.sqrt(dx * dx + dz * dz)
    d_max = LEG_L1 + LEG_L2 - 0.01
    d_min = abs(LEG_L1 - LEG_L2) + 0.08
    dc = clamp(d, d_min, d_max)
    if d > 1e-6:
        # Clamp target along direction so unreachable targets pull gracefully
        scale = dc / d
        dx *= scale
        dz *= scale

    phi = math.atan2(-dx, -dz)
    cos_a = clamp((LEG_L1 * LEG_L1 + dc * dc - LEG_L2 * LEG_L2) / (2.0 * LEG_L1 * dc), -1.0, 1.0)
    a = math.acos(cos_a)
    theta1 = phi - a  # knee forward (+X)
    kx = -LEG_L1 * math.sin(theta1)
    kz = -LEG_L1 * math.cos(theta1)
    theta2 = math.atan2(-(dx - kx), -(dz - kz)) - theta1

    thigh.rotation_euler = (0.0, theta1, 0.0)
    shin.rotation_euler = (0.0, theta2, 0.0)
    foot.rotation_euler = (0.0, -(theta1 + theta2) + foot_pitch, 0.0)


def pose_dino(rig, state, dino_z, dino_vz, on_ground, ducking, anim_phase, speed,
              death_timer, death_z, duck_blend=0.0, land_impact=0.0):
    """Procedural pose applied to rig (shared by live play, bake & stills)."""
    root = rig.get("root")
    if root is None:
        return

    p = anim_phase
    is_dead = state == "DEAD"
    is_ready = state == "READY"

    # Root position & KO dismantle
    if is_dead:
        root.location = (DINO_X, 0.0, 0.0)
        root.rotation_euler = (0.0, 0.0, 0.0)
    else:
        root.location = (DINO_X, 0.0, dino_z)
        root.rotation_euler = (0.0, 0.0, 0.0)

    db = clamp(duck_blend, 0.0, 1.0)
    ducking_b = max(db, 1.0 if ducking else 0.0)

    body = rig["body"]
    neck = rig["neck"]
    head = rig["head"]
    jaw = rig["jaw"]
    tail1 = rig["tail1"]
    tail2 = rig["tail2"]

    if not is_dead:
        jaw.location = (0.04, 0.0, -0.04)
        tail1.location = (-0.90, 0.0, -0.04)
        tail2.location = (-1.06, 0.0, 0.22)
        for k in ("torso_mesh", "belly_mesh", "scutes_mesh"):
            if rig.get(k) is not None:
                rig[k].location = (0.0, 0.0, 0.0)
                rig[k].rotation_euler = (0.0, 0.0, 0.0)
        for side, sy in (("l", -1.0), ("r", 1.0)):
            if rig.get(f"arm_{side}") is not None:
                rig[f"arm_{side}"].location = (0.76, sy * 0.52, -0.10)
            if rig.get(f"thigh_{side}") is not None:
                rig[f"thigh_{side}"].location = (0.0, 0.0, 0.0)
            if rig.get(f"shin_{side}") is not None:
                rig[f"shin_{side}"].location = (0.0, 0.0, -LEG_L1)
            if rig.get(f"foot_{side}") is not None:
                rig[f"foot_{side}"].location = (0.0, 0.0, -LEG_L2)

    if is_dead:
        t = death_timer
        g = 28.0

        def _scatter(obj, x0, y0, z0, vx, vy, vz, rx, ry, rz, floor_z=0.25):
            if obj is None:
                return
            # Time of flight until hitting floor_z
            disc = vz * vz + 2.0 * g * max(0.0, z0 - floor_z)
            t_hit = (vz + math.sqrt(disc)) / g
            tc = min(t, t_hit)
            px = x0 + vx * tc + (vx * 0.25 * min(0.35, max(0.0, t - t_hit)))
            py = y0 + vy * tc + (vy * 0.25 * min(0.35, max(0.0, t - t_hit)))
            pz = max(floor_z, z0 + vz * tc - 0.5 * g * tc * tc)
            obj.location = (px, py, pz)
            obj.rotation_euler = (rx * tc, ry * tc, rz * tc)

        _scatter(body, 0.0, 0.0, 1.32, -0.6, 0.0, 3.8, 0.15, -0.25, 0.1, floor_z=0.72)
        _scatter(rig.get("torso_mesh"), 0.0, 0.0, 0.0, -1.6, -1.2, 5.2, 1.2, -1.8, 1.4, floor_z=0.05)
        _scatter(rig.get("belly_mesh"), 0.0, 0.0, 0.0, 1.4, 1.5, 4.8, -1.4, 1.6, -1.2, floor_z=0.05)
        _scatter(rig.get("scutes_mesh"), 0.0, 0.0, 0.0, -0.4, 2.2, 6.4, 2.2, 1.2, 2.6, floor_z=0.05)
        _scatter(neck, 0.78, 0.0, 0.55, 1.6, -1.1, 6.0, 1.8, 2.2, -1.4, floor_z=0.45)
        _scatter(head, 0.25, 0.0, 0.78, 2.4, 0.9, 6.8, -1.4, 2.6, 1.8, floor_z=0.52)
        _scatter(jaw, 0.04, 0.0, -0.04, 2.0, -1.4, 5.5, 2.2, -1.8, 1.2, floor_z=0.32)
        _scatter(tail1, -0.90, 0.0, -0.04, -2.6, -0.9, 5.0, -1.2, -2.0, 1.0, floor_z=0.42)
        _scatter(tail2, -1.06, 0.0, 0.22, -3.2, 1.2, 5.8, 1.8, -2.5, -1.5, floor_z=0.32)
        for side, sy in (("l", -1.0), ("r", 1.0)):
            _scatter(rig.get(f"arm_{side}"), 0.76, sy * 0.52, -0.10, 0.9, sy * 1.9, 5.4, sy * 2.5, 1.6, -1.1, floor_z=0.28)
            _scatter(rig.get(f"thigh_{side}"), 0.0, 0.0, 0.0, -1.1, sy * 1.6, 4.6, sy * 1.8, -1.5, 0.8, floor_z=0.38)
            _scatter(rig.get(f"shin_{side}"), 0.0, 0.0, -LEG_L1, 0.7, sy * 2.0, 5.2, -sy * 2.0, 1.8, 1.2, floor_z=0.28)
            _scatter(rig.get(f"foot_{side}"), 0.0, 0.0, -LEG_L2, 1.3, sy * 1.3, 4.2, sy * 1.5, 2.2, -0.9, floor_z=0.22)
    elif is_ready:
        # Idle breathing + curious look toward camera
        bob = 0.035 * math.sin(p * 1.4)
        body.location = (0.0, 0.0, 1.32 + bob)
        body.rotation_euler = (0.0, 0.03, -0.06)
        neck.location = (0.78, 0.0, 0.55)
        neck.rotation_euler = (0.0, -0.03, -0.10)
        head.location = (0.25, 0.0, 0.78)
        head.rotation_euler = (0.0, 0.05 * math.sin(p * 0.9), -0.12 + 0.04 * math.sin(p * 1.1))
        jaw.rotation_euler = (0.0, 0.04 + 0.03 * max(0.0, math.sin(p * 0.7)), 0.0)
        tail1.rotation_euler = (0.0, 0.20 + 0.10 * math.sin(p * 1.2), 0.12 * math.sin(p * 1.2))
        tail2.rotation_euler = (0.0, 0.14 * math.sin(p * 1.2 - 0.6), 0.14 * math.sin(p * 1.2 - 0.8))
        _solve_leg_ik(rig, "l", 0.04, 0.0, 1.02)
        _solve_leg_ik(rig, "r", -0.04, 0.0, 1.02)
    else:
        # RUNNING (ground, air, duck)
        ph = p
        run_bob = 0.085 * abs(math.sin(ph))
        air = not on_ground

        # Body pitch: negative Y = nose UP
        if air:
            pitch_air = clamp(-dino_vz * 0.012, -0.24, 0.22)
            by = pitch_air
            bz_off = 1.36
        else:
            by = 0.07 + 0.04 * math.sin(ph * 2.0)
            bz_off = 1.32 + run_bob

        # Blend toward duck posture
        body.location = (
            lerp(0.0, 0.0, ducking_b),
            0.0,
            lerp(bz_off, 0.70, ducking_b),
        )
        body.rotation_euler = (0.0, lerp(by, 0.32, ducking_b), 0.0)

        neck.location = (
            lerp(0.78, 0.58, ducking_b),
            0.0,
            lerp(0.55, 0.04, ducking_b),
        )
        neck.rotation_euler = (0.0, lerp(-0.05 + 0.05 * math.sin(ph * 2), -0.22, ducking_b), 0.0)
        head.location = (
            lerp(0.25, 0.42, ducking_b),
            0.0,
            lerp(0.78, 0.16, ducking_b),
        )
        head.rotation_euler = (
            0.0,
            lerp(-0.02 - 0.06 * math.sin(ph * 2.0) if not air else -0.10, -0.05, ducking_b),
            0.0,
        )
        # Roar slightly mid-jump, chomp while ducking
        jaw_open = (0.26 if (air and dino_vz > -5.0) else 0.05 + 0.06 * max(0.0, math.sin(ph * 2.0)))
        jaw.rotation_euler = (0.0, lerp(jaw_open, 0.02, ducking_b), 0.0)

        tail_wag = math.sin(ph - 0.8) * 0.14
        tail1.rotation_euler = (0.0, lerp(0.22 + tail_wag, 0.06 + tail_wag * 0.6, ducking_b), 0.0)
        tail2.rotation_euler = (0.0, lerp(0.14 + 0.12 * math.sin(ph - 1.5), 0.06, ducking_b), 0.0)

        # Legs
        hip_z = lerp(1.02, 0.68, ducking_b)
        stride = 0.42 if not ducking_b > 0.5 else 0.48
        if air:
            # Tucked mid-air legs (front leg forward, rear leg trailing)
            _solve_leg_ik(rig, "l", 0.34, 0.40, hip_z, -0.25)
            _solve_leg_ik(rig, "r", -0.22, 0.26, hip_z, 0.15)
        else:
            freq_scale = 1.0 if ducking_b < 0.5 else 1.55
            pp = ph * freq_scale
            for side, off in (("l", 0.0), ("r", math.pi)):
                sp = math.sin(pp + off)
                cp = math.cos(pp + off)
                fx = stride * sp
                fz = max(0.0, 0.36 * cp)
                fpitch = -0.25 * max(0.0, cp)
                _solve_leg_ik(rig, side, fx, fz, hip_z, fpitch)

    # Arms (swing while running, tuck up on duck)
    for side, off in (("l", 0.0), ("r", math.pi)):
        arm = rig.get(f"arm_{side}")
        if arm is not None:
            if is_dead or is_ready:
                arm.rotation_euler = (0.0, -0.15 if is_ready else 0.5, 0.0)
            else:
                arm.rotation_euler = (0.0, (-0.45 if ducking_b > 0.5 else 0.35 * math.sin(p + off) - 0.1), 0.0)

    # Eye swap on KO
    eo = rig.get("eyes_open")
    ed = rig.get("eyes_dead")
    if eo is not None:
        eo.scale = (0.0, 0.0, 0.0) if is_dead else (1.0, 1.0, 1.0)
    if ed is not None:
        ed.scale = (1.0, 1.0, 1.0) if is_dead else (0.0, 0.0, 0.0)

    # Landing squash-and-stretch + airborne takeoff stretch on torso
    li = clamp(land_impact, 0.0, 1.0)
    if not is_dead and on_ground and li > 0.001:
        body.scale = (1.0 + 0.10 * li, 1.0 + 0.05 * li, 1.0 - 0.12 * li)
    elif not is_dead and not on_ground and dino_vz > 2.0:
        st = clamp(dino_vz / 32.0, 0.0, 1.0) * 0.08
        body.scale = (1.0 - st * 0.7, 1.0 - st * 0.5, 1.0 + st)
    else:
        body.scale = (1.0, 1.0, 1.0)


# -----------------------------------------------------------------------------
# Obstacle templates (cacti + pterodactyls)
# -----------------------------------------------------------------------------
def _cactus_variant_mesh(variant_key, mats):
    """Build merged mesh for one cactus variant. mats = (green, dark_green, light, flower, soil)."""
    m_green, m_dark, m_light, m_flower, m_soil, m_rock = mats[:6]
    spec = CACTUS_VARIANTS[variant_key]
    h = spec["height"]
    g = GeoBuilder()

    # Soil mound & tiny pebbles at base
    g.sphere((0.0, 0.0, -0.05), 0.58, m_soil, scale=(1.0, 0.9, 0.28), segments=14, rings=8)
    g.sphere((0.42, 0.2, 0.03), 0.12, m_rock, scale=(1.2, 0.9, 0.7), segments=8, rings=6)
    g.sphere((-0.38, -0.25, 0.02), 0.09, m_rock, scale=(1.1, 1.0, 0.8), segments=8, rings=6)

    trunk_r = max(0.15, min(0.25, h * 0.085))

    def column(cx, cy, z0, height, r):
        # Core column + vertical ribs for sculpted cactus look
        g.cylinder((cx, cy, z0 + height * 0.5), r * 0.88, height, m_green, vertices=12, bevel=0.02)
        g.sphere((cx, cy, z0 + height), r * 0.92, m_green, scale=(1.0, 1.0, 0.95), segments=12, rings=8)
        for k in range(8):
            ang = k * math.tau / 8.0
            rx = cx + math.cos(ang) * r * 0.86
            ry = cy + math.sin(ang) * r * 0.86
            rib_mat = m_light if k % 2 == 0 else m_dark
            g.cylinder((rx, ry, z0 + height * 0.48), r * 0.22, height * 0.96, rib_mat, vertices=6)

    # Trunk height calibrated to hitbox visual height
    column(0.0, 0.0, 0.0, h * 0.93, trunk_r)

    # Arms depend on variant
    if variant_key in ("medium", "large", "flower"):
        # Left arm (+X or -X)
        arm_z = h * 0.40
        reach = h * 0.20
        arm_h = h * 0.26
        g.cylinder((-trunk_r * 0.5 - reach * 0.5, 0.0, arm_z), trunk_r * 0.72, reach + trunk_r, m_green,
                   vertices=10, rot=(0, math.pi / 2, 0))
        g.sphere((-trunk_r * 0.5 - reach, 0.0, arm_z), trunk_r * 0.72, m_green, segments=10, rings=6)
        column(-trunk_r * 0.5 - reach, 0.0, arm_z - trunk_r * 0.3, arm_h, trunk_r * 0.70)

        arm_z2 = h * 0.52
        reach2 = h * 0.17
        arm_h2 = h * 0.20
        g.cylinder((trunk_r * 0.5 + reach2 * 0.5, 0.0, arm_z2), trunk_r * 0.68, reach2 + trunk_r, m_green,
                   vertices=10, rot=(0, math.pi / 2, 0))
        g.sphere((trunk_r * 0.5 + reach2, 0.0, arm_z2), trunk_r * 0.68, m_green, segments=10, rings=6)
        column(trunk_r * 0.5 + reach2, 0.0, arm_z2 - trunk_r * 0.3, arm_h2, trunk_r * 0.66)
    elif variant_key == "small":
        # Single tiny nub arm
        g.cylinder((trunk_r * 0.9, 0.0, h * 0.45), trunk_r * 0.62, 0.22, m_green, vertices=8, rot=(0, math.pi / 2, 0))
        column(trunk_r * 1.5, 0.0, h * 0.45, h * 0.22, trunk_r * 0.58)

    # Spines (tiny cream prickles) on trunk silhouette
    for k in range(7):
        zz = h * (0.16 + 0.11 * k)
        side = -1.0 if k % 2 == 0 else 1.0
        g.cone((side * (trunk_r + 0.09), -0.06, zz + 0.04), (side * trunk_r * 0.95, -0.06, zz), 0.025, m_flower if False else mats[6], vertices=5)

    if variant_key == "flower":
        # Vibrant blooming flower on top
        fx, fy, fz = 0.0, 0.0, h * 0.93 + trunk_r * 0.75
        for p in range(5):
            ang = p * math.tau / 5.0
            g.sphere((fx + math.cos(ang) * 0.13, fy + math.sin(ang) * 0.13, fz), 0.13,
                     m_flower, scale=(1.0, 1.0, 0.55), segments=10, rings=6)
        g.sphere((fx, fy, fz + 0.04), 0.10, mats[7], segments=10, rings=6)

    return g.build_mesh(f"Obs_Cactus_{variant_key}")


def build_obstacle_templates(template_col):
    """Build all cactus & bird templates in hidden/excluded template collection.

    Each template is a root object (Mesh for cacti, Empty for birds) whose local
    origin sits at ground point (z=0) for cacti and body center for birds.
    Returns dict kind -> template_root.
    """
    m_green = get_material("Obs_CactusGreen", "#3F9E4D", roughness=0.58)
    m_dark = get_material("Obs_CactusDark", "#267235", roughness=0.62)
    m_light = get_material("Obs_CactusLight", "#74C86B", roughness=0.55)
    m_flower = get_material("Obs_FlowerPink", "#F45B8C", roughness=0.45)
    m_soil = get_material("Obs_SoilMound", "#C9A26B", roughness=0.9)
    m_rock = get_material("Obs_Rock", "#9A8B7A", roughness=0.85)
    m_spine = get_material("Obs_Spine", "#FFF3CF", roughness=0.4)
    m_pollen = get_material("Obs_Pollen", "#FFD43B", roughness=0.4)
    mats = (m_green, m_dark, m_light, m_flower, m_soil, m_rock, m_spine, m_pollen)

    templates = {}

    # Cacti: create mesh directly on template root (origin = ground contact)
    variant_for_kind = {
        "s1": "small", "stub1": "stub", "m1": "medium", "l1": "large", "fl1": "flower",
    }
    built_variants = {}
    for kind, vkey in variant_for_kind.items():
        mesh = _cactus_variant_mesh(vkey, mats)
        obj = make_mesh_object(f"Tmpl_Obs_{kind}", mesh, template_col, (0.0, 600.0, -50.0))
        obj["tmpl_kind"] = kind
        templates[kind] = obj
        built_variants[vkey] = mesh

    # Cluster kinds: root Empty with multiple cactus mesh children sharing variant meshes
    for kind, spec in OBSTACLE_TYPES.items():
        if kind in templates or spec["is_bird"]:
            continue
        root = make_empty(f"Tmpl_Obs_{kind}", template_col, (0.0, 600.0, -50.0), size=0.5)
        root["tmpl_kind"] = kind
        for vkey, dx in spec["pieces"]:
            mesh = built_variants.get(vkey)
            if mesh is None:
                mesh = _cactus_variant_mesh(vkey, mats)
                built_variants[vkey] = mesh
            ch = make_mesh_object(f"TmplPiece_{kind}_{vkey}_{dx:.2f}", mesh, template_col,
                                  (dx, 0.0, 0.0), root)
            # Slight size variety within clusters for organic look
            if vkey == "stub":
                ch.scale = (0.95, 0.95, 0.95)
        templates[kind] = root

    # Birds: pterodactyl-like flying reptiles facing -X, with flapping wing pivots
    m_bird = get_material("Obs_BirdBody", "#8E5BD6", roughness=0.5)
    m_bird_dark = get_material("Obs_BirdDark", "#5E34A3", roughness=0.55)
    m_bird_belly = get_material("Obs_BirdBelly", "#E3C8FF", roughness=0.55)
    m_beak = get_material("Obs_BirdBeak", "#FFB830", roughness=0.4)
    m_beak_tip = get_material("Obs_BirdBeakTip", "#E56B1F", roughness=0.4)

    bird_root = make_empty("Tmpl_Obs_bird", template_col, (0.0, 600.0, -50.0), size=0.5)
    bird_root["tmpl_kind"] = "bird"
    gb = GeoBuilder()
    # Body (aerodynamic fusiform torso along X; head toward -X)
    gb.sphere((0.05, 0.0, 0.0), 0.44, m_bird, scale=(1.65, 0.80, 0.78), segments=16, rings=10)
    gb.sphere((-0.05, 0.0, -0.14), 0.36, m_bird_belly, scale=(1.50, 0.75, 0.62), segments=14, rings=8)
    # Sleek S-curved neck & sculpted skull at -X
    gb.cylinder((-0.56, 0.0, 0.14), 0.22, 0.56, m_bird, vertices=12, r_top=0.17, rot=(0, -math.pi / 2 + 0.38, 0))
    gb.sphere((-0.84, 0.0, 0.26), 0.28, m_bird, scale=(1.25, 0.88, 0.92), segments=14, rings=8)
    # Long pointed beak pointing -X
    gb.cone((-1.72, 0.0, 0.14), (-1.04, 0.0, 0.22), 0.19, m_beak, vertices=10)
    gb.cone((-1.74, 0.0, 0.14), (-1.50, 0.0, 0.16), 0.068, m_beak_tip, vertices=10)
    # Swept-back aerodynamic cranial crest (+X)
    gb.cone((0.05, 0.0, 0.86), (-0.84, 0.0, 0.42), 0.20, m_bird_dark, vertices=10)
    # Eyes (spherical)
    m_eye = get_material("Dino_EyeWhite", "#FFFFFF", roughness=0.25)
    m_pupil = get_material("Dino_Pupil", "#15191E", roughness=0.2)
    for sy in (-1.0, 1.0):
        gb.sphere((-0.92, sy * 0.24, 0.34), 0.11, m_eye, scale=(1.0, 0.65, 1.0), segments=10, rings=6)
        gb.sphere((-0.95, sy * 0.28, 0.34), 0.065, m_pupil, scale=(1.0, 0.60, 1.1), segments=8, rings=6)
    # Tapered tail
    gb.cone((1.05, 0.0, 0.12), (0.62, 0.0, 0.04), 0.17, m_bird_dark, vertices=10)
    # Tucked aerodynamic legs
    for sy in (-1.0, 1.0):
        gb.cylinder((0.20, sy * 0.18, -0.32), 0.07, 0.38, m_beak, vertices=8, r_top=0.05, rot=(0, math.pi / 2 + 0.28, 0))
    body_mesh = gb.build_mesh("Obs_BirdBodyMesh")
    make_mesh_object("Tmpl_BirdBody", body_mesh, template_col, (0, 0, 0), bird_root)

    # Wings: long tapered bat-like wings extending along +/-Y from shoulder pivot
    for side, sy in (("L", -1.0), ("R", 1.0)):
        wp = make_empty(f"Tmpl_BirdWingPivot_{side}", template_col, (0.0, sy * 0.32, 0.20), bird_root, 0.2)
        wp["wing_side"] = sy
        gw = GeoBuilder()
        # Wing membrane: custom wedge-like tapered boxes + finger bones
        gw.box((-0.05, sy * 0.52, 0.02), (0.86, 1.08, 0.10), m_bird, bevel=0.04, rot=(0, 0, sy * -0.12))
        gw.box((-0.12, sy * 1.38, 0.02), (0.58, 0.86, 0.08), m_bird_dark, bevel=0.03, rot=(0, 0, sy * -0.28))
        # Leading edge bone spar
        gw.cylinder((-0.38, sy * 0.55, 0.06), 0.06, 1.05, m_bird_dark, vertices=8, rot=(math.pi / 2, 0, sy * 0.1))
        gw.cone((-0.30, sy * 1.80, 0.04), (-0.42, sy * 0.95, 0.06), 0.065, m_bird_dark, vertices=6)
        wmesh = gw.build_mesh(f"Obs_BirdWingMesh_{side}")
        make_mesh_object(f"Tmpl_BirdWing_{side}", wmesh, template_col, (0, 0, 0), wp)

    templates["__bird_base"] = bird_root
    for bkind in ("bird_low", "bird_mid", "bird_high"):
        # Separate named root templates pointing to clones (so clone_hierarchy works per kind)
        if bkind != "bird_low":
            r_clone, _ = clone_hierarchy(bird_root, template_col, name_prefix=f"Tmpl_{bkind}")
            r_clone.location = (0.0, 600.0, -50.0)
            r_clone["tmpl_kind"] = bkind
            templates[bkind] = r_clone
        else:
            bird_root.name = "Tmpl_Obs_bird_low"
            templates[bkind] = bird_root

    # Ensure template objects have clean local visibility (collection excluded from view layer)
    exclude_collection_from_viewlayer(template_col.name)
    return templates


def _finish_mesh(gb, name):
    return gb.build_mesh(name)


# -----------------------------------------------------------------------------
# Environment, parallax desert, sky & lights
# -----------------------------------------------------------------------------
def _build_sky_material():
    mat = bpy.data.materials.get("Dino_SkyMat") or bpy.data.materials.new("Dino_SkyMat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0

    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])
    # Use world-space Z via Geometry Position for exact horizon alignment
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sepz = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sepz.inputs["Vector"])

    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 4.5
    mr.inputs["From Max"].default_value = 26.5
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = 1.0
    mr.clamp = True
    nt.links.new(sepz.outputs["Z"], mr.inputs["Value"])

    def ramp(name, c_low, c_lowmid, c_highmid, c_high):
        cr = nt.nodes.new("ShaderNodeValToRGB")
        cr.name = name
        els = cr.color_ramp.elements
        els[0].position = 0.0
        els[0].color = hex_to_linear(c_low)
        els[1].position = 1.0
        els[1].color = hex_to_linear(c_high)
        e1 = els.new(0.24)
        e1.color = hex_to_linear(c_lowmid)
        e2 = els.new(0.60)
        e2.color = hex_to_linear(c_highmid)
        nt.links.new(mr.outputs["Result"], cr.inputs["Fac"])
        return cr

    r_day = ramp("DayRamp", "#FFE4B5", "#9CE0FF", "#54B8F8", "#2B8DE8")
    r_dusk = ramp("SunsetRamp", "#FFC96B", "#FF8B5E", "#E75382", "#38266B")
    r_night = ramp("NightRamp", "#3B5DA3", "#2B498C", "#1E356E", "#15275A")

    dusk_val = nt.nodes.new("ShaderNodeValue")
    dusk_val.name = "DuskVal"
    dusk_val.label = "DuskVal"
    dusk_val.outputs[0].default_value = 0.0

    night_val = nt.nodes.new("ShaderNodeValue")
    night_val.name = "NightVal"
    night_val.label = "NightVal"
    night_val.outputs[0].default_value = 0.0

    mix1 = nt.nodes.new("ShaderNodeMix")
    mix1.data_type = 'RGBA'
    mix1.name = "SkyMixDusk"
    nt.links.new(dusk_val.outputs[0], mix1.inputs["Factor"])
    nt.links.new(r_day.outputs["Color"], mix1.inputs[6])
    nt.links.new(r_dusk.outputs["Color"], mix1.inputs[7])

    mix2 = nt.nodes.new("ShaderNodeMix")
    mix2.data_type = 'RGBA'
    mix2.name = "SkyMixNight"
    nt.links.new(night_val.outputs[0], mix2.inputs["Factor"])
    nt.links.new(mix1.outputs[2], mix2.inputs[6])
    nt.links.new(r_night.outputs["Color"], mix2.inputs[7])

    nt.links.new(mix2.outputs[2], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    mat.diffuse_color = hex_to_linear("#7EC8F8")
    return mat


def apply_sky_blend(night_w):
    """Drive sky Value nodes from smoothed night weight (0=day, 1=night)."""
    nw = clamp(night_w, 0.0, 1.0)
    dusk_w = clamp(4.5 * nw * (1.0 - nw), 0.0, 1.0)
    night_fac = clamp((nw - 0.38) / 0.58, 0.0, 1.0)
    mat = bpy.data.materials.get("Dino_SkyMat")
    if mat and mat.node_tree:
        nv = mat.node_tree.nodes.get("NightVal")
        dv = mat.node_tree.nodes.get("DuskVal")
        if nv:
            nv.outputs[0].default_value = night_fac
        if dv:
            dv.outputs[0].default_value = dusk_w * (1.0 - night_fac)

    # Star visibility
    smat = bpy.data.materials.get("Dino_StarsMat")
    if smat and smat.node_tree:
        sv = smat.node_tree.nodes.get("StarVal")
        if sv:
            sv.outputs[0].default_value = clamp((nw - 0.55) / 0.35, 0.0, 1.0)

    return night_fac


def _build_sand_material(name, hex_a, hex_b, roughness=0.92, bump_strength=0.16):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = roughness

    tc = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.6
    noise.inputs["Detail"].default_value = 5.0
    noise.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

    cr = nt.nodes.new("ShaderNodeValToRGB")
    cr.color_ramp.elements[0].position = 0.25
    cr.color_ramp.elements[0].color = hex_to_linear(hex_a)
    cr.color_ramp.elements[1].position = 0.78
    cr.color_ramp.elements[1].color = hex_to_linear(hex_b)
    nt.links.new(noise.outputs["Fac"], cr.inputs["Fac"])
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.inputs["Distance"].default_value = 0.6
    nt.links.new(cr.outputs["Color"], ao.inputs["Color"])
    nt.links.new(ao.outputs["Color"], bsdf.inputs["Base Color"])

    # Procedural roughness map for sand
    r_ramp = nt.nodes.new("ShaderNodeValToRGB")
    r_ramp.color_ramp.elements[0].color = (0.78, 0.78, 0.78, 1.0)
    r_ramp.color_ramp.elements[1].color = (0.98, 0.98, 0.98, 1.0)
    nt.links.new(noise.outputs["Fac"], r_ramp.inputs["Fac"])
    nt.links.new(r_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    noise2 = nt.nodes.new("ShaderNodeTexNoise")
    noise2.inputs["Scale"].default_value = 18.0
    noise2.inputs["Detail"].default_value = 3.0
    nt.links.new(tc.outputs["Object"], noise2.inputs["Vector"])

    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = 'BANDS'
    wave.bands_direction = 'X'
    wave.inputs["Scale"].default_value = 2.4
    wave.inputs["Distortion"].default_value = 3.5
    wave.inputs["Detail"].default_value = 2.0
    nt.links.new(tc.outputs["Object"], wave.inputs["Vector"])

    mix_b = nt.nodes.new("ShaderNodeMix")
    mix_b.data_type = 'FLOAT'
    mix_b.inputs["Factor"].default_value = 0.45
    nt.links.new(noise2.outputs["Fac"], mix_b.inputs["A"])
    nt.links.new(wave.outputs["Fac"], mix_b.inputs["B"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = bump_strength * 1.4
    bump.inputs["Distance"].default_value = 0.10
    nt.links.new(mix_b.outputs["Result"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mat.diffuse_color = hex_to_linear(hex_a)
    return mat


def _make_mesa_mesh(name, base_r, top_r, height, seed, mat_top, mat_band_a, mat_band_b):
    """Monument Valley style terraced butte with horizontal rock strata."""
    rng = random.Random(seed)
    g = GeoBuilder()
    layers = 5
    z = 0.0
    r = base_r
    for i in range(layers):
        frac = (i + 1) / layers
        lh = height * rng.uniform(0.16, 0.24)
        r_next = base_r + (top_r - base_r) * frac
        mat = mat_band_a if i % 2 == 0 else mat_band_b
        # Tapered drum layer with slight ledge overhang on next
        g.cylinder((rng.uniform(-0.3, 0.3), rng.uniform(-0.3, 0.3), z + lh * 0.5),
                   r, lh, mat, vertices=9, r_top=r_next * 1.02, bevel=0.18)
        # Ledge cap disc
        z += lh * 0.92
        r = r_next * 1.06
    # Flat cap rock
    g.cylinder((0.0, 0.0, z + height * 0.06), r * 0.95, height * 0.14, mat_top,
               vertices=9, r_top=top_r * 0.88, bevel=0.22)
    return g.build_mesh(name)


def build_environment(env_col, light_col):
    # --- Ground plane & lane strip ---
    g = GeoBuilder()
    m_sand = _build_sand_material("Dino_Sand", "#DDB982", "#CFA568")
    m_lane = _build_sand_material("Dino_TrackSand", "#D0A66C", "#C4985E", bump_strength=0.12)
    # Ground extends only up to y=86 (sky backdrop is at y=88) so horizon is crisp
    g.box((0.0, 13.0, -1.02), (460.0, 146.0, 2.0), m_sand, bevel=0.0)
    make_mesh_object("Env_Ground", g.build_mesh("Env_Ground"), env_col, (0, 0, 0))

    gl = GeoBuilder()
    gl.box((0.0, 0.0, -0.008), (420.0, 3.6, 0.02), m_lane, bevel=0.0)
    make_mesh_object("Env_LaneStrip", gl.build_mesh("Env_LaneStrip"), env_col, (0, 0, 0))

    # --- Scrolling ground pebbles, tufts & ripples (parallax 1.0) ---
    m_peb1 = get_material("Env_PebbleA", "#B4936A", roughness=0.9)
    m_peb2 = get_material("Env_PebbleB", "#C7A77C", roughness=0.9)
    m_grass = get_material("Env_DryGrass", "#A7A159", roughness=0.85)
    m_grass2 = get_material("Env_DryGrass2", "#8E964E", roughness=0.85)
    m_ripple = get_material("Env_SandRipple", "#CFA978", roughness=0.95)

    gp1 = GeoBuilder()
    gp1.sphere((0, 0, 0.06), 0.18, m_peb1, scale=(1.3, 0.9, 0.6), segments=8, rings=6)
    gp1.sphere((0.24, 0.08, 0.03), 0.10, m_peb2, scale=(1.1, 1.0, 0.7), segments=8, rings=6)
    peb_mesh1 = gp1.build_mesh("Env_PebbleMesh1")

    gp2 = GeoBuilder()
    gp2.sphere((0, 0, 0.08), 0.26, m_peb2, scale=(1.2, 0.85, 0.65), segments=8, rings=6)
    peb_mesh2 = gp2.build_mesh("Env_PebbleMesh2")

    gg = GeoBuilder()
    for k, ang in enumerate((-0.4, 0.0, 0.45)):
        gg.cone((ang * 0.5, (k - 1) * 0.08, 0.42 + (k % 2) * 0.12), (ang * 0.12, (k - 1) * 0.05, 0.0),
                0.055, m_grass if k % 2 == 0 else m_grass2, vertices=5)
    grass_mesh = gg.build_mesh("Env_GrassMesh")

    gr = GeoBuilder()
    gr.box((0, 0, 0.012), (1.5, 0.16, 0.025), m_ripple, bevel=0.01, rot=(0, 0, 0.12))
    rip_mesh = gr.build_mesh("Env_RippleMesh")

    rng = random.Random(2024)
    loop_w = 120.0
    x_min = -52.0
    scrollers = []
    for i in range(62):
        r = rng.random()
        if r < 0.42:
            me, nm = peb_mesh1, "Env_Pebble"
        elif r < 0.68:
            me, nm = peb_mesh2, "Env_Rock"
        elif r < 0.88:
            me, nm = grass_mesh, "Env_Tuft"
        else:
            me, nm = rip_mesh, "Env_Ripple"
        y = rng.uniform(-11.0, 8.5)
        if nm == "Env_Ripple":
            y = rng.choice([rng.uniform(-7.5, -2.2), rng.uniform(2.2, 7.5)])
        sc = rng.uniform(0.65, 1.45)
        obj = make_mesh_object(f"{nm}_{i:03d}", me, env_col,
                               (x_min + (i / 62.0) * loop_w + rng.uniform(-0.8, 0.8), y, 0.0))
        obj.scale = (sc, sc, sc * rng.uniform(0.85, 1.2))
        obj.rotation_euler = (0.0, 0.0, rng.uniform(0, math.tau))
        obj["scroll_base"] = obj.location.x - x_min
        obj["scroll_xmin"] = x_min
        obj["scroll_w"] = loop_w
        obj["parallax"] = 1.0
        scrollers.append(obj)

    # --- Mid-ground boulders (parallax 0.45) ---
    m_boulder = get_material("Env_Boulder", "#C48863", roughness=0.88)
    m_boulder2 = get_material("Env_BoulderB", "#AD7250", roughness=0.88)

    gbou = GeoBuilder()
    gbou.sphere((0, 0, 0.35), 1.1, m_boulder, scale=(1.4, 1.0, 0.8), segments=9, rings=6)
    gbou.sphere((1.1, 0.3, 0.2), 0.7, m_boulder2, scale=(1.2, 1.0, 0.75), segments=8, rings=6)
    bou_mesh = gbou.build_mesh("Env_BoulderMesh")

    mid_min, mid_w = -60.0, 150.0
    for i in range(14):
        obj = make_mesh_object(f"Env_MidProp_{i:02d}", bou_mesh, env_col)
        _add_toon_outline(obj, thickness=0.06)
        obj.location = (mid_min + (i / 24.0) * mid_w + rng.uniform(-1.5, 1.5), rng.uniform(12.0, 22.0), 0.0)
        sc = rng.uniform(0.55, 1.0)
        obj.scale = (sc, sc, sc)
        obj.rotation_euler = (0, 0, rng.uniform(-0.4, 0.4))
        obj["scroll_base"] = obj.location.x - mid_min
        obj["scroll_xmin"] = mid_min
        obj["scroll_w"] = mid_w
        obj["parallax"] = 0.45

    # --- Far Monument Valley mesas (parallax 0.14) ---
    m_mesa_top = get_material("Env_MesaTop", "#D9885B", roughness=0.9)
    m_mesa_a = get_material("Env_MesaA", "#C46A45", roughness=0.92)
    m_mesa_b = get_material("Env_MesaB", "#DE9468", roughness=0.92)
    m_mesa_far_a = get_material("Env_MesaFarA", "#D88B6B", roughness=0.95)
    m_mesa_far_b = get_material("Env_MesaFarB", "#E3A484", roughness=0.95)

    mesa_meshes = []
    for k in range(4):
        mesa_meshes.append(_make_mesa_mesh(
            f"Env_MesaMesh_{k}", 5.0 + k * 1.1, 2.6 + k * 0.6, 6.0 + k * 0.85,
            100 + k, m_mesa_top, m_mesa_a, m_mesa_b,
        ))
    far_mesa_meshes = []
    for k in range(3):
        far_mesa_meshes.append(_make_mesa_mesh(
            f"Env_FarMesaMesh_{k}", 9.0 + k * 2.2, 5.0 + k * 1.2, 7.2 + k * 1.05,
            200 + k, m_mesa_far_b, m_mesa_far_a, m_mesa_far_b,
        ))

    f_min, f_w = -110.0, 240.0
    for i in range(14):
        me = mesa_meshes[i % len(mesa_meshes)]
        obj = make_mesh_object(f"Env_Mesa_{i:02d}", me, env_col)
        _add_toon_outline(obj, thickness=0.06)
        obj.location = (f_min + (i / 14.0) * f_w + rng.uniform(-3, 3), rng.uniform(52.0, 62.0), -0.2)
        sc = rng.uniform(0.72, 1.0)
        obj.scale = (sc, sc, sc)
        obj.rotation_euler = (0, 0, rng.uniform(0, math.tau))
        obj["scroll_base"] = obj.location.x - f_min
        obj["scroll_xmin"] = f_min
        obj["scroll_w"] = f_w
        obj["parallax"] = 0.14

    ff_min, ff_w = -140.0, 280.0
    for i in range(9):
        me = far_mesa_meshes[i % len(far_mesa_meshes)]
        obj = make_mesh_object(f"Env_FarMesa_{i:02d}", me, env_col)
        obj.location = (ff_min + (i / 9.0) * ff_w + rng.uniform(-5, 5), rng.uniform(68.0, 78.0), -0.5)
        sc = rng.uniform(0.80, 1.1)
        obj.scale = (sc, sc, sc)
        obj.rotation_euler = (0, 0, rng.uniform(0, math.tau))
        obj["scroll_base"] = obj.location.x - ff_min
        obj["scroll_xmin"] = ff_min
        obj["scroll_w"] = ff_w
        obj["parallax"] = 0.06

    # --- Puffy clouds ---
    m_cloud = get_material("Env_Cloud", "#FFF9EE", roughness=0.85, emission_hex="#FFF5E0", emission_strength=0.12)
    c_min, c_w = -90.0, 190.0
    for i in range(11):
        gc = GeoBuilder()
        for b in range(6):
            bx = (b - 2.5) * 1.25 + rng.uniform(-0.2, 0.2)
            bz = 0.6 * math.sin(b * 0.9) + rng.uniform(0, 0.4)
            rad = rng.uniform(1.25, 1.95) * (1.0 - 0.12 * abs(b - 2.5))
            gc.sphere((bx, rng.uniform(-0.4, 0.4), bz), rad, m_cloud, scale=(1.2, 0.85, 0.82), segments=14, rings=10)
        cmesh = gc.build_mesh(f"Env_CloudMesh_{i}")
        obj = make_mesh_object(f"Env_Cloud_{i:02d}", cmesh, env_col)
        obj.location = (c_min + (i / 11.0) * c_w, rng.uniform(62.0, 76.0), rng.uniform(11.0, 17.5))
        sc = rng.uniform(0.68, 1.05)
        obj.scale = (sc, sc, sc)
        obj["scroll_base"] = obj.location.x - c_min
        obj["scroll_xmin"] = c_min
        obj["scroll_w"] = c_w
        obj["parallax"] = 0.08
        obj["cloud_drift"] = rng.uniform(0.15, 0.4)

    # --- Sky backdrop plane ---
    sky_mat = _build_sky_material()
    gs = GeoBuilder()
    gs.box((0, 0, 0), (460.0, 0.2, 220.0), sky_mat, bevel=0.0)
    sky = make_mesh_object("Sky_Backdrop", gs.build_mesh("Sky_BackdropMesh"), env_col, (0.0, 88.0, 58.0))
    try:
        sky.visible_shadow = False
    except Exception:
        pass

    gs_east = GeoBuilder()
    gs_east.box((0, 0, 0), (0.2, 460.0, 220.0), sky_mat, bevel=0.0)
    sky_east = make_mesh_object("Sky_Backdrop_East", gs_east.build_mesh("Sky_BackdropEastMesh"), env_col, (220.0, 0.0, 58.0))
    try:
        sky_east.visible_shadow = False
    except Exception:
        pass

    gs_west = GeoBuilder()
    gs_west.box((0, 0, 0), (0.2, 460.0, 220.0), sky_mat, bevel=0.0)
    sky_west = make_mesh_object("Sky_Backdrop_West", gs_west.build_mesh("Sky_BackdropWestMesh"), env_col, (-220.0, 0.0, 58.0))
    try:
        sky_west.visible_shadow = False
    except Exception:
        pass

    # --- Sun & Moon discs ---
    m_sun = get_emission_material("Dino_SunDiscMat", "#FFD86B", strength=3.2)
    gsun = GeoBuilder()
    gsun.sphere((0, 0, 0), 3.4, m_sun, scale=(1.0, 0.25, 1.0), segments=32, rings=16)
    sun_disc = make_mesh_object("Sky_SunDisc", gsun.build_mesh("Sky_SunDiscMesh"), env_col, (20.0, 82.0, 18.5))
    try:
        sun_disc.visible_shadow = False
    except Exception:
        pass

    m_moon = get_emission_material("Dino_MoonDiscMat", "#EEF2FF", strength=2.2)
    gmoon = GeoBuilder()
    gmoon.sphere((0, 0, 0), 2.7, m_moon, scale=(1.0, 0.25, 1.0), segments=32, rings=16)
    moon_disc = make_mesh_object("Sky_MoonDisc", gmoon.build_mesh("Sky_MoonDiscMesh"), env_col, (-16.0, 81.5, -14.0))
    try:
        moon_disc.visible_shadow = False
    except Exception:
        pass

    # --- Stars (one mesh, transparent/emission mix via StarVal Value node) ---
    smat = bpy.data.materials.get("Dino_StarsMat") or bpy.data.materials.new("Dino_StarsMat")
    smat.use_nodes = True
    nt = smat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = hex_to_linear("#FFF6DA")
    em.inputs["Strength"].default_value = 3.5
    mixs = nt.nodes.new("ShaderNodeMixShader")
    sv = nt.nodes.new("ShaderNodeValue")
    sv.name = "StarVal"
    sv.label = "StarVal"
    sv.outputs[0].default_value = 0.0
    nt.links.new(sv.outputs[0], mixs.inputs[0])
    nt.links.new(transp.outputs[0], mixs.inputs[1])
    nt.links.new(em.outputs[0], mixs.inputs[2])
    nt.links.new(mixs.outputs[0], out.inputs["Surface"])
    try:
        smat.surface_render_method = 'BLENDED'
    except Exception:
        pass

    gst = GeoBuilder()
    srng = random.Random(777)
    for k in range(260):
        sx = srng.uniform(-75.0, 65.0)
        sz = srng.uniform(11.8, 26.0)
        r = srng.uniform(0.15, 0.33)
        # Diamond star quad in XZ plane facing -Y
        bm = gst.bm
        v0 = bm.verts.new((sx - r, 0, sz))
        v1 = bm.verts.new((sx, 0, sz + r * 1.35))
        v2 = bm.verts.new((sx + r, 0, sz))
        v3 = bm.verts.new((sx, 0, sz - r * 1.35))
        f = bm.faces.new((v0, v3, v2, v1))
        f.material_index = gst.mat_slot(smat)
        f.smooth = False
    stars = make_mesh_object("Sky_Stars", gst.build_mesh("Sky_StarsMesh", [smat]), env_col, (0.0, 83.0, 0.0))
    try:
        stars.visible_shadow = False
    except Exception:
        pass

    # --- Lights ---
    def add_light(name, ltype, loc, energy, color_hex, rot=None, size=None, target=None):
        ld = bpy.data.lights.new(name, ltype)
        ld.energy = energy
        ld.color = hex_to_linear(color_hex)[:3]
        if size is not None and hasattr(ld, "size"):
            ld.size = size
        if ltype == 'SUN':
            ld.angle = 0.12
        obj = bpy.data.objects.new(name, ld)
        light_col.objects.link(obj)
        obj.location = loc
        if target is not None:
            direction = Vector(target) - Vector(loc)
            obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
        elif rot is not None:
            obj.rotation_euler = rot
        return obj

    sun = add_light("Dino_SunLight", 'SUN', (DINO_X + 10, -14, 32), 2.3, "#FFF1DA",
                    rot=(math.radians(34), math.radians(-26), math.radians(-28)))
    sun.data.angle = math.radians(4.5)  # Soft directional shadows
    fill = add_light("Dino_FillLight", 'AREA', (DINO_X + 6, -24, 14), 320.0, "#DCEEFF",
                     size=26.0, target=(DINO_X, 0, 2.0))
    rim = add_light("Dino_RimLight", 'AREA', (DINO_X - 16, 14, 13), 380.0, "#FFE1B5",
                    size=18.0, target=(DINO_X, 0, 2.5))
    lamp = add_light("Dino_LampLight", 'POINT', (DINO_X + 1.1, -1.8, 2.2), 0.0, "#FFD084")
    lamp.data.shadow_soft_size = 0.45

    # --- World background ---
    world = bpy.data.worlds.get("Dino_World") or bpy.data.worlds.new("Dino_World")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    wo = world.node_tree.nodes.get("World Output") or world.node_tree.nodes.new("ShaderNodeOutputWorld")
    if bg is None:
        bg = world.node_tree.nodes.new("ShaderNodeBackground")
        world.node_tree.links.new(bg.outputs[0], wo.inputs[0])
    bg.inputs["Color"].default_value = hex_to_linear("#BFE3FF")
    bg.inputs["Strength"].default_value = 0.32

    return {
        "sun_light": sun, "fill_light": fill, "rim_light": rim, "lamp_light": lamp,
        "sun_disc": sun_disc, "moon_disc": moon_disc, "world_bg": bg,
        "sky": sky, "stars": stars,
    }


def apply_atmosphere(env_refs, night_w):
    """Drive sun, moon, lights & world colors from smoothed night weight."""
    nw = clamp(night_w, 0.0, 1.0)
    apply_sky_blend(nw)

    # Smooth sunset bell curve (strong around nw = 0.5)
    dusk = clamp(4.0 * nw * (1.0 - nw), 0.0, 1.0)
    t_night = clamp(nw, 0.0, 1.0)
    t_sm = t_night * t_night * (3.0 - 2.0 * t_night)

    sun = env_refs.get("sun_light")
    if sun:
        # Day warm white -> dusk amber-orange -> cool silvery moonlight
        day_c = hex_to_linear("#FFF1DA")
        dusk_c = hex_to_linear("#FF9A52")
        night_c = hex_to_linear("#9EC2FF")
        c_mid = tuple(lerp(a, b, clamp(dusk * 1.1, 0, 1)) for a, b in zip(day_c, dusk_c))
        c = tuple(lerp(a, b, t_sm) for a, b in zip(c_mid, night_c))
        sun.data.color = c[:3]
        sun.data.energy = lerp(2.35, 1.25, t_sm) * lerp(1.0, 0.95, dusk)
        rx = lerp(lerp(34.0, 54.0, dusk), 38.0, t_sm)
        sun.rotation_euler = (
            math.radians(rx),
            math.radians(lerp(lerp(-26.0, -38.0, dusk), -24.0, t_sm)),
            math.radians(lerp(-28.0, -20.0, t_sm)),
        )

    fill = env_refs.get("fill_light")
    if fill:
        fill.data.energy = lerp(360.0, 680.0, t_sm)
        fc = hex_to_linear(lerp_hex("#DCEEFF", "#5F92FF", t_sm))
        fill.data.color = fc[:3]

    rim = env_refs.get("rim_light")
    if rim:
        rim.data.energy = lerp(380.0, 760.0, t_sm)
        rc = hex_to_linear(lerp_hex("#FFE1B5", "#8EB8FF", t_sm))
        rim.data.color = rc[:3]

    lamp = env_refs.get("lamp_light")
    if lamp:
        lamp.data.energy = lerp(0.0, 65.0, t_sm)

    bg = env_refs.get("world_bg")
    if bg is not None:
        wc = hex_to_linear(lerp_hex(lerp_hex("#BFE3FF", "#FFAF86", dusk), "#3E62AE", t_sm))
        bg.inputs["Color"].default_value = wc
        bg.inputs["Strength"].default_value = lerp(0.35, 0.50, t_sm)

    # Sun & moon discs arc across the visible sky band (z ~ 5..26 at y=82)
    sd = env_refs.get("sun_disc")
    if sd:
        sd.location = (DINO_X + lerp(28.0, -24.0, t_sm), 82.0, lerp(16.5, -10.0, t_sm ** 1.4))
        s = 1.0 + 0.35 * dusk
        sd.scale = (s, 1.0, s)
        sd.hide_render = t_sm > 0.86
    md = env_refs.get("moon_disc")
    if md:
        tm = clamp((t_sm - 0.24) / 0.60, 0.0, 1.0)
        md.location = (DINO_X + lerp(-40.0, -18.0, tm), 81.5, lerp(-12.0, 17.2, tm ** 0.65))
        md.hide_render = t_sm < 0.27


def lerp_hex(h1, h2, t):
    """Interpolate two hex sRGB strings -> hex sRGB string."""
    from .config import hex_to_srgb
    t = clamp(t, 0.0, 1.0)
    a = hex_to_srgb(h1)
    b = hex_to_srgb(h2)
    rgb = [int(round(clamp(lerp(x, y, t), 0.0, 1.0) * 255.0)) for x, y in zip(a, b)]
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def update_scrollers(objects, distance, run_time=0.0):
    """Advance parallax desert props deterministically from distance."""
    for obj in objects:
        xmin = obj.get("scroll_xmin")
        w = obj.get("scroll_w")
        base = obj.get("scroll_base")
        if xmin is None or w is None or base is None:
            continue
        par = obj.get("parallax", 1.0)
        drift = obj.get("cloud_drift", 0.0) * run_time
        off = (base - distance * par + drift) % w
        obj.location.x = xmin + off


def iter_env_scrollers():
    col = bpy.data.collections.get("DINO_ENV")
    if col is None:
        return []
    return [o for o in col.objects if "scroll_w" in o]


# -----------------------------------------------------------------------------
# Camera rig
# -----------------------------------------------------------------------------
def build_camera(collection):
    cd = bpy.data.cameras.new("Dino_Camera")
    cd.lens = 32.0
    cd.sensor_width = 36.0
    cd.sensor_fit = 'HORIZONTAL'
    cd.clip_start = 0.1
    cd.clip_end = 600.0
    cam = bpy.data.objects.new("Dino_Camera", cd)
    collection.objects.link(cam)
    bpy.context.scene.camera = cam
    apply_camera_pose(cam, mode="SIDE", shake=(0.0, 0.0, 0.0), focus_z=0.0)
    return cam


def apply_camera_pose(cam, mode="SIDE", shake=(0.0, 0.0, 0.0), focus_z=0.0, hero=False):
    """Position camera deterministically for the given camera mode."""
    if hero:
        pos = Vector((DINO_X + 10.5, -17.5, 6.2))
        target = Vector((DINO_X + 1.8, 0.0, 2.6))
        lens = 38.0
    elif mode == "THREE_Q":
        pos = Vector((DINO_X + 11.5, -20.0, 7.2))
        target = Vector((DINO_X + 4.0, 0.0, 2.6))
        lens = 30.0
    elif mode == "CHASE":
        pos = Vector((DINO_X - 12.5, -10.5, 6.4))
        target = Vector((DINO_X + 15.0, 0.0, 2.8))
        lens = 28.0
    else:  # SIDE (default gameplay view with subtle 3D angle)
        pos = Vector((DINO_X + 5.2, -22.5, 5.2))
        target = Vector((DINO_X + 4.4, 0.0, 2.5))
        lens = 32.0

    # Follow dino jump slightly so high jumps never approach top edge
    follow_z = max(0.0, focus_z - 2.0) * 0.28
    pos.z += follow_z
    target.z += follow_z

    pos.x += shake[0]
    pos.y += shake[1]
    pos.z += shake[2]

    cam.location = pos
    direction = target - pos
    cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = lens


def build_all_scene(skin_key="EMERALD", difficulty="NORMAL"):
    """Rebuild the entire Dino 3D scene from scratch. Returns context dict."""
    clear_game_collections()
    root_col = ensure_collection("DINO_WORLD")
    char_col = ensure_collection("DINO_CHARACTERS", root_col)
    obs_col = ensure_collection("DINO_OBSTACLES", root_col)
    env_col = ensure_collection("DINO_ENV", root_col)
    light_col = ensure_collection("DINO_LIGHTS", root_col)
    tmpl_col = ensure_collection("DINO_TEMPLATES", root_col)

    # Remove default cube/light/camera if present in factory scene
    for name in ("Cube", "Light", "Camera"):
        obj = bpy.data.objects.get(name)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)

    env_refs = build_environment(env_col, light_col)
    dino_root = build_dino(char_col, skin_key=skin_key)
    templates = build_obstacle_templates(tmpl_col)
    cam = build_camera(root_col)
    if env_refs.get("lamp_light") is not None:
        lamp = env_refs["lamp_light"]
        lamp.parent = dino_root
        lamp.location = (1.1, -1.8, 2.2)

    scene = bpy.context.scene
    scene.render.fps = 30
    scene.frame_start = 1
    scene.frame_end = 300
    try:
        scene.view_settings.view_transform = 'Khronos PBR Neutral'
        scene.view_settings.look = 'None'
        scene.view_settings.exposure = 0.0
    except Exception:
        try:
            scene.view_settings.view_transform = 'Standard'
            scene.view_settings.look = 'None'
        except Exception:
            pass

    # Subtle bloom/glare in compositor for sun, stars and night mood
    try:
        scene.use_nodes = True
        nt = scene.node_tree
        rl = nt.nodes.get("Render Layers") or nt.nodes.new("CompositorNodeRLayers")
        comp = nt.nodes.get("Composite") or nt.nodes.new("CompositorNodeComposite")
        glare = nt.nodes.get("DinoGlow")
        if glare is None:
            glare = nt.nodes.new("CompositorNodeGlare")
            glare.name = "DinoGlow"
        glare.glare_type = 'FOG_GLOW'
        glare.quality = 'HIGH'
        try:
            glare.inputs["Threshold"].default_value = 1.4
            glare.inputs["Strength"].default_value = 0.35
        except Exception:
            pass
        nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
        nt.links.new(glare.outputs["Image"], comp.inputs["Image"])
    except Exception:
        scene.use_nodes = False

    # Assign via RNA properties (never raw scene["dino_skin"] strings, which clash with EnumProperty int storage)
    try:
        if hasattr(bpy.types.Scene, "dino_skin") and skin_key in SKINS:
            scene.dino_skin = skin_key
    except Exception:
        pass
    try:
        if hasattr(bpy.types.Scene, "dino_difficulty") and difficulty in DIFFICULTY:
            scene.dino_difficulty = difficulty
    except Exception:
        pass
    return {
        "dino_root": dino_root,
        "templates": templates,
        "camera": cam,
        "env_refs": env_refs,
        "collections": {
            "obs": obs_col, "char": char_col, "env": env_col, "tmpl": tmpl_col,
        },
    }
