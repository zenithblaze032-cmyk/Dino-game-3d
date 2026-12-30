"""Render high-quality Cycles showcase stills from the baked demo scene.

Run with:
  blender.exe -b DinoRunner3D.blend --python make_showcase.py
"""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from dinogame3d import demo as demo_mod

OUT_DIR = ROOT / "renders"
OUT_DIR.mkdir(exist_ok=True)

manifest = json.loads((ROOT / "demo_manifest.json").read_text())

scene = bpy.context.scene
cam = scene.camera

# --- Configure Cycles on RTX GPU (OptiX denoising) ---
scene.render.engine = 'CYCLES'
prefs = bpy.context.preferences.addons["cycles"].preferences
gpu_ok = False
for ctype in ("OPTIX", "CUDA"):
    try:
        prefs.compute_device_type = ctype
        prefs.get_devices()
        if any(d.type != "CPU" for d in prefs.devices):
            for d in prefs.devices:
                d.use = (d.type != "CPU")
            gpu_ok = True
            print(f"[Showcase] Using Cycles GPU via {ctype}")
            break
    except Exception as exc:
        print(f"[Showcase] {ctype} unavailable: {exc}")

scene.cycles.device = 'GPU' if gpu_ok else 'CPU'
scene.cycles.samples = 64
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.03
scene.cycles.use_denoising = True
try:
    scene.cycles.denoiser = 'OPTIX' if gpu_ok else 'OPENIMAGEDENOISE'
except Exception:
    pass
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 3
scene.cycles.glossy_bounces = 3
scene.cycles.transmission_bounces = 2
scene.cycles.transparent_max_bounces = 8

scene.render.resolution_x = 1600
scene.render.resolution_y = 900
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.render.image_settings.color_depth = '8'

hud_col = bpy.data.collections["DINO_HUD_3D"]
dino_root = bpy.data.objects["Dino_Root"]
dino_parts = [o for o in dino_root.children_recursive if o.type == 'MESH']
print(f"[Showcase] Dino mesh parts ({len(dino_parts)}): {[o.name for o in dino_parts][:8]}")

cam_action = cam.animation_data.action if cam.animation_data else None
cam_data_action = cam.data.animation_data.action if cam.data.animation_data else None


def use_baked_cam(f):
    if cam.animation_data:
        cam.animation_data.action = cam_action
    if cam.data.animation_data:
        cam.data.animation_data.action = cam_data_action
    scene.frame_set(f)
    bpy.context.view_layer.update()


def make_hud_handles():
    items = {o.name[len("HUD_Txt_"):]: o for o in hud_col.objects if o.name.startswith("HUD_Txt_")}
    panels = {o.name[len("HUD_Panel_"):]: o for o in hud_col.objects if o.name.startswith("HUD_Panel_")}
    return {"cam": cam, "items": items, "panels": panels}


hud_handles = make_hud_handles()
obs_roots = [o for o in bpy.data.collections["DINO_OBSTACLES"].objects
             if o.get("demo_pool") and (o.parent is None or not o.parent.get("demo_pool"))]


def visible_world_verts(objs, max_per_obj=120):
    dg = bpy.context.evaluated_depsgraph_get()
    pts = []
    for o in objs:
        ev = o.evaluated_get(dg)
        if o.hide_render or ev.matrix_world.to_scale().length < 1e-4:
            continue
        mw = ev.matrix_world
        verts = ev.data.vertices
        step = max(1, len(verts) // max_per_obj)
        for i in range(0, len(verts), step):
            p = mw @ verts[i].co
            if p.z > 0.02:
                pts.append(p)
    return pts


def project_box(pts):
    us, vs = [], []
    for p in pts:
        q = world_to_camera_view(scene, cam, p)
        us.append(q.x)
        vs.append(1.0 - q.y)
    return min(us), max(us), min(vs), max(vs)


def frame_subjects(f, dir_vec, lens, u_goal=0.44, v_goal=0.46, fill_h=0.34):
    """Closed-form framing: dino fills ~fill_h of screen height, centered at (u_goal, v_goal)."""
    use_baked_cam(f)
    if cam.animation_data:
        cam.animation_data.action = None
    if cam.data.animation_data:
        cam.data.animation_data.action = None

    dino_pts = visible_world_verts(dino_parts)
    dg = bpy.context.evaluated_depsgraph_get()
    # Pick single nearest ground cactus cluster to DINO_X + 0.8 (the one being cleared)
    best_o = None
    best_dist = 1e9
    for o in obs_roots:
        if o.evaluated_get(dg).matrix_world.to_scale().x < 0.5 or "bird" in o.name.lower():
            continue
        ox = o.matrix_world.translation.x
        dd = abs(ox - (-10.0 + 0.8))
        if dd < best_dist and -15.0 < ox < -3.0:
            best_dist = dd
            best_o = o
    near_obs = [best_o] if best_o is not None else []
    obs_meshes = [c for o in near_obs for c in [o] + list(o.children_recursive) if c.type == 'MESH']
    obs_pts = visible_world_verts(obs_meshes)

    # Center between dino center and cactus center so both frame together
    d_c = sum(dino_pts, Vector()) / len(dino_pts)
    if obs_pts:
        o_c = Vector(((min(p.x for p in obs_pts) + max(p.x for p in obs_pts)) * 0.5,
                      0.0,
                      (max(p.z for p in obs_pts)) * 0.5))
        center = d_c.lerp(o_c, 0.38)
    else:
        center = d_c
    dir_n = Vector(dir_vec).normalized()  # from subject toward camera
    F = -dir_n
    R = F.cross(Vector((0, 0, 1))).normalized()
    U = R.cross(F).normalized()

    cam.data.lens = lens
    tan_h = (cam.data.sensor_width * 0.5) / lens
    tan_v = tan_h * (scene.render.resolution_y / float(scene.render.resolution_x))

    # Dino height & union height (dino + cactus along camera up axis)
    d_y = [p.dot(U) for p in dino_pts]
    d_y_span = max(d_y) - min(d_y)
    d_x = [p.dot(R) for p in dino_pts]
    d_x_span = max(d_x) - min(d_x)
    d_z_mid = sum(p.dot(dir_n) for p in dino_pts) / len(dino_pts)
    union_y = [p.dot(U) for p in (dino_pts + obs_pts)]
    u_y_span = max(union_y) - min(union_y)

    # Dino fills ~fill_h of screen height, union (with cactus below) fits in ~0.62 height
    D_h = d_z_mid + d_y_span / (2.0 * tan_v * fill_h)
    D_union = d_z_mid + u_y_span / (2.0 * tan_v * 0.62)
    D_w = d_z_mid + d_x_span / (2.0 * tan_h * 0.34)
    D = max(D_h, min(D_union, D_h * 1.45), D_w)

    # Base rotation looking straight along F
    rot = F.to_track_quat('-Z', 'Y').to_euler()
    cam.rotation_euler = rot
    base_pos = center + dir_n * D
    # Project dino center offset in camera plane
    # Use world_to_camera_view for exact NDC with lens shift/aspect
    cam.location = base_pos
    bpy.context.view_layer.update()
    u0, u1, v0, v1 = project_box(dino_pts)
    uc, vc = (u0 + u1) * 0.5, (v0 + v1) * 0.5
    # Shift camera position along R/U (pure translation -> same orientation)
    # Moving camera by +dR changes point's camera-x by -dR, so u changes by -dR/(2*tan_h*D)
    cam_shift_right = (uc - u_goal) * 2.0 * tan_h * D
    cam_shift_up = (v_goal - vc) * 2.0 * tan_v * D
    cam.location = base_pos + R * cam_shift_right + U * cam_shift_up
    bpy.context.view_layer.update()

    # One refinement pass for exact center
    u0, u1, v0, v1 = project_box(dino_pts)
    uc, vc = (u0 + u1) * 0.5, (v0 + v1) * 0.5
    cam.location = cam.location + R * ((uc - u_goal) * 2.0 * tan_h * D) + U * ((v_goal - vc) * 2.0 * tan_v * D)
    bpy.context.view_layer.update()

    u0, u1, v0, v1 = project_box(dino_pts)
    ob_str = "none"
    if obs_pts:
        ou0, ou1, ov0, ov1 = project_box(obs_pts)
        ob_str = f"u[{ou0:.3f},{ou1:.3f}] y_top[{ov0:.3f},{ov1:.3f}] ({best_o.name[:24]})"
    print(f"[Showcase] Framed f={f}: dino NDC u[{u0:.3f},{u1:.3f}] y_top[{v0:.3f},{v1:.3f}] | cactus {ob_str} | cam={tuple(round(v,2) for v in cam.location)}")


# Find a leap frame where dino's feet just clear the cactus top and cactus is right underneath
def find_leap(f_start, f_end, target_clear=0.45, target_dx=0.6):
    best = None
    for f in range(f_start, f_end):
        use_baked_cam(f)
        dpts = visible_world_verts(dino_parts)
        if not dpts:
            continue
        z_min = min(p.z for p in dpts)
        d_cx = (min(p.x for p in dpts) + max(p.x for p in dpts)) * 0.5
        dg = bpy.context.evaluated_depsgraph_get()
        for o in obs_roots:
            ev = o.evaluated_get(dg)
            if ev.matrix_world.to_scale().x < 0.5 or "bird" in o.name.lower():
                continue
            ox = ev.matrix_world.translation.x
            if not (-15.0 < ox < -3.0):
                continue
            meshes = [c for c in [o] + list(o.children_recursive) if c.type == 'MESH']
            opts = visible_world_verts(meshes)
            if not opts:
                continue
            z_top = max(p.z for p in opts)
            o_cx = (min(p.x for p in opts) + max(p.x for p in opts)) * 0.5
            clear = z_min - z_top
            dx_rel = d_cx - o_cx  # dino relative to cactus (negative = dino still upstream of cactus)
            if 0.05 < clear < 1.4 and -1.8 < dx_rel < 2.2:
                sc = -abs(clear - target_clear) - abs(dx_rel - target_dx) * 0.45
                if best is None or sc > best[0]:
                    best = (sc, f, round(clear, 2), round(dx_rel, 2), round(z_min, 2), round(z_top, 2))
    print(f"[Showcase] best leap in [{f_start},{f_end}): {best}")
    return best[1] if best else (f_start + f_end) // 2


f_hero = find_leap(160, 205, target_clear=0.5, target_dx=0.3)
f_action = find_leap(212, 246, target_clear=0.4, target_dx=0.9)
f_night = find_leap(355, 425, target_clear=0.45, target_dx=0.5)
print(f"[Showcase] Selected frames: hero={f_hero}, action={f_action}, night={f_night}")

shots = [
    ("hero_day", f_hero, (0.42, -0.90, 0.06), 32.0, 0.42, 0.34, 0.36, False),
    ("action_jump", f_action, (0.50, -0.86, 0.08), 32.0, 0.40, 0.34, 0.38, False),
    ("night_run", f_night, (0.36, -0.93, 0.07), 32.0, 0.42, 0.34, 0.36, False),
    ("gameplay_showcase", 60, None, None, None, None, None, True),
]

for name, f, dvec, lens, ug, vg, fh, with_hud in shots:
    use_baked_cam(f)
    hud_col.hide_render = not with_hud
    if with_hud:
        demo_mod.apply_hud_frame(hud_handles, manifest["hud_frames"][str(f)])
    if dvec is not None:
        frame_subjects(f, dvec, lens, ug, vg, fh)

    scene.render.filepath = str(OUT_DIR / f"{name}.png")
    bpy.ops.render.render(write_still=True)
    print(f"[Showcase] Saved {name}.png")
