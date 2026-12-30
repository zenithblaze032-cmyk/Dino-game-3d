"""Bake an autopilot showcase run into keyframes (+ 3D HUD & soundtrack metadata).

The baked .blend timeline plays with zero scripts (press Space).
For video export, the render script calls scene.frame_set(f) and then
demo.apply_hud_frame(hud, manifest['hud_frames'][f]) before each render.
"""

import math
import random
import time
from pathlib import Path

import bpy
from mathutils import Vector

from .config import DINO_X, CAMERA_LABELS, OBSTACLE_TYPES, clamp, lerp
from . import models
from .meshkit import GeoBuilder, get_material, get_emission_material, clone_hierarchy, make_mesh_object
from .sim import SimState, step_autopilot

FPS = 30
DEFAULT_DURATION = 26.0
SUB_DT = 1.0 / 120.0
HUD_COL_NAME = "DINO_HUD_3D"


# -----------------------------------------------------------------------------
# Batched fcurve writer (writes ~1M keys in ~1 second via foreach_set)
# -----------------------------------------------------------------------------
class TrackBaker:
    """Writes keyframes directly to Blender 4.5 slotted-action channelbags.

    Stores per-key interpolation so LINEAR and CONSTANT keys can share one fcurve.
    """

    def __init__(self):
        self.tracks = {}  # (ptr, data_path, index) -> [id_block, data_path, index, co, interp_ints]

    def add(self, id_block, data_path, index, frame, value, interp='LINEAR'):
        key = (id_block.as_pointer(), data_path, index)
        tr = self.tracks.get(key)
        if tr is None:
            tr = [id_block, data_path, index, [], []]
            self.tracks[key] = tr
        tr[3].append(float(frame))
        tr[3].append(float(value))
        tr[4].append(0 if interp == 'CONSTANT' else 1)

    def add_vec(self, id_block, data_path, frame, vec, indices=(0, 1, 2), interp='LINEAR'):
        for idx in indices:
            self.add(id_block, data_path, idx, frame, vec[idx], interp)

    def write_all(self):
        t0 = time.time()
        n_keys = 0
        by_id = {}
        for key, tr in self.tracks.items():
            by_id.setdefault(key[0], []).append(tr)

        written_actions = []
        for ptr, trs in by_id.items():
            id_block = trs[0][0]
            try:
                ad = id_block.animation_data_create()
                for tr_old in list(getattr(ad, "nla_tracks", [])):
                    ad.nla_tracks.remove(tr_old)
                act = bpy.data.actions.new(name=f"{id_block.name}_BakedAction")
                ad.action = act
                slot = act.slots.new(id_type=id_block.id_type, name=id_block.name)
                ad.action_slot = slot
                layer = act.layers.new("Baked")
                strip = layer.strips.new(type='KEYFRAME')
                cb = strip.channelbag(slot, ensure=True)
            except Exception as e:
                print(f"  [TrackBaker] Could not init action on {id_block}: {e}")
                continue

            for tr in trs:
                _, data_path, index, co, interps = tr
                if not co:
                    continue
                try:
                    fc = cb.fcurves.new(data_path, index=index)
                except TypeError:
                    fc = cb.fcurves.new(data_path)
                n = len(co) // 2
                kp = fc.keyframe_points
                kp.add(n)
                kp.foreach_set("co", co)
                kp.foreach_set("interpolation", interps)
                fc.update()
                n_keys += n

        return n_keys, time.time() - t0


# -----------------------------------------------------------------------------
# Camera-relative 3D HUD (unlit emission text + slate glass backing plates)
# -----------------------------------------------------------------------------
def _hud_mat(name, hex_color, strength=1.0):
    return get_emission_material(name, hex_color, strength=strength)


def _hud_point(cam, u, v_from_top, depth=1.0, res_x=1280, res_y=720):
    half_w = (cam.data.sensor_width * 0.5) / cam.data.lens * depth
    half_h = half_w * (res_y / float(res_x))
    lx = (u - 0.5) * 2.0 * half_w
    ly = (0.5 - v_from_top) * 2.0 * half_h
    return lx, ly, -depth


def _hud_units_per_px(cam, depth=1.0, res_x=1280):
    half_w = (cam.data.sensor_width * 0.5) / cam.data.lens * depth
    return (2.0 * half_w) / float(res_x)


def build_hud_3d(cam, collection=None):
    col = bpy.data.collections.get(HUD_COL_NAME)
    if col is None:
        col = bpy.data.collections.new(HUD_COL_NAME)
        bpy.context.scene.collection.children.link(col)
    # Clean previous HUD objects
    for o in list(col.objects):
        bpy.data.objects.remove(o, do_unlink=True)

    mono_font = None
    sans_font = None
    try:
        fdir = Path(bpy.utils.resource_path('LOCAL')) / "datafiles" / "fonts"
        if (fdir / "DejaVuSansMono.woff2").exists():
            mono_font = bpy.data.fonts.load(str(fdir / "DejaVuSansMono.woff2"), check_existing=True)
            try:
                mono_font.pack()
            except Exception:
                pass
        if (fdir / "Inter.woff2").exists():
            sans_font = bpy.data.fonts.load(str(fdir / "Inter.woff2"), check_existing=True)
            try:
                sans_font.pack()
            except Exception:
                pass
    except Exception:
        pass

    m_white = _hud_mat("HUD_White", "#FFFFFF", 1.0)
    m_cream = _hud_mat("HUD_Cream", "#F2E6C8", 1.0)
    m_gold = _hud_mat("HUD_Gold", "#FFD24A", 1.0)
    m_mint = _hud_mat("HUD_Mint", "#5EF29A", 1.0)
    m_coral = _hud_mat("HUD_Coral", "#FF7360", 1.0)
    m_panel = _hud_mat("HUD_Panel", "#22334F", 1.0)

    # Unit panel mesh (1 x 1 in XY at local origin, thin Z) -> scale in local units
    gb = GeoBuilder()
    gb.box((0, 0, 0), (1.0, 1.0, 0.02), m_panel, bevel=0.0)
    panel_mesh = gb.build_mesh("HUD_PanelMesh")

    hud = {"collection": col, "cam": cam, "items": {}, "panels": {}}

    def make_text(key, body, font, mat, align_x='LEFT', base_px=20):
        cu = bpy.data.curves.new(f"HUD_Curve_{key}", type='FONT')
        cu.body = body
        cu.align_x = align_x
        cu.align_y = 'CENTER'
        cu.size = base_px  # scaled via obj.scale at runtime/bake
        cu.extrude = 0.0
        cu.bevel_depth = 0.0
        cu.resolution_u = 6
        if font is not None:
            cu.font = font
        cu.materials.append(mat)
        obj = bpy.data.objects.new(f"HUD_Txt_{key}", cu)
        col.objects.link(obj)
        obj.parent = cam
        obj.location = (0.0, 0.0, -1.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)
        try:
            obj.visible_shadow = False
            obj.visible_diffuse = False
            obj.visible_glossy = False
            obj.visible_transmission = False
        except Exception:
            pass
        obj["hud_base_px"] = float(base_px)
        hud["items"][key] = obj
        return obj

    def make_panel(key):
        obj = make_mesh_object(f"HUD_Panel_{key}", panel_mesh, col, (0.0, 0.0, -1.03), cam)
        try:
            obj.visible_shadow = False
            obj.visible_diffuse = False
            obj.visible_glossy = False
        except Exception:
            pass
        hud["panels"][key] = obj
        return obj

    make_text("hi", "HI 00260", mono_font, m_cream, 'RIGHT', 22)
    make_text("score", "00000", mono_font, m_white, 'RIGHT', 30)
    make_text("brand", "CHROME DINO 3D", sans_font, m_white, 'LEFT', 20)
    make_text("info", "NORMAL  SPD 14.0", mono_font, m_cream, 'LEFT', 12)
    make_text("center_big", "CHROME DINO 3D", sans_font, m_white, 'CENTER', 44)
    make_text("center_sub", "AUTOPILOT SHOWCASE", sans_font, m_gold, 'CENTER', 18)
    make_text("legend", "SPACE: Jump   DOWN: Duck   C: Camera   N: Day/Night   TAB: Autopilot",
              mono_font, m_cream, 'LEFT', 12)
    make_text("milestone", "+100!", sans_font, m_gold, 'RIGHT', 20)
    make_text("badge", "AUTOPILOT", mono_font, m_mint, 'RIGHT', 13)

    for pkey in ("score", "info", "center", "legend", "badge"):
        make_panel(pkey)
    return hud


def _place_text(cam, obj, x_px, y_top_px, px_height, visible=True, res_x=1280, res_y=720):
    depth = 1.0
    u = x_px / float(res_x)
    v = y_top_px / float(res_y)
    lx, ly, lz = _hud_point(cam, u, v, depth, res_x, res_y)
    upp = _hud_units_per_px(cam, depth, res_x)
    base_px = float(obj.get("hud_base_px", 20.0))
    # TextCurve size is in Blender font units; scale converts base_px units -> target px
    # Empirically glyph cap-height of default fonts is ~0.73 of `size`, so compensate slightly
    s = (px_height / base_px) * upp / 0.74
    obj.location = (lx, ly, lz)
    if visible:
        obj.scale = (s, s, s)
    else:
        obj.scale = (0.0, 0.0, 0.0)


def _place_panel(cam, obj, x_left_px, y_top_px, w_px, h_px, visible=True, res_x=1280, res_y=720):
    depth = 1.03
    cx_px = x_left_px + w_px * 0.5
    cy_px = y_top_px + h_px * 0.5
    u = cx_px / float(res_x)
    v = cy_px / float(res_y)
    lx, ly, lz = _hud_point(cam, u, v, depth, res_x, res_y)
    upp = _hud_units_per_px(cam, depth, res_x)
    obj.location = (lx, ly, lz)
    if visible and w_px > 0 and h_px > 0:
        obj.scale = (w_px * upp, h_px * upp, 1.0)
    else:
        obj.scale = (0.0, 0.0, 0.0)


def hud_state_from_sim(sim, t, autopilot=True):
    score = int(sim.score)
    hi = int(sim.hi_score)
    diff = sim.difficulty
    spd = sim.speed
    cam_lbl = CAMERA_LABELS.get(sim.camera_mode, sim.camera_mode).upper()
    day_lbl = "NIGHT" if sim.night_w > 0.55 else ("DUSK" if sim.night_w > 0.18 else "DAY")

    info = {
        "hi_str": f"HI {hi:05d}",
        "score_str": f"{score:05d}",
        "info_str": f"{diff}  SPD {spd:4.1f}  {day_lbl}",
        "center_big": "",
        "center_sub": "",
        "center_vis": False,
        "legend_vis": t < 5.8,
        "milestone_vis": sim.milestone_flash > 0.05 and sim.state == "RUNNING",
        "badge_str": "AUTOPILOT",
        "state": sim.state,
    }

    if t < 0.9:
        info["center_big"] = "CHROME DINO 3D"
        info["center_sub"] = "AUTOPILOT RUN  -  DAY TO NIGHT"
        info["center_vis"] = True
    elif sim.paused:
        info["center_big"] = "PAUSED"
        info["center_sub"] = ""
        info["center_vis"] = True
    elif sim.state == "DEAD":
        info["center_big"] = "GAME OVER"
        info["center_sub"] = f"Score {score}   Best {hi}  -  Restarting..."
        info["center_vis"] = True
    return info


def apply_hud_frame(hud, info):
    """Apply HUD text bodies & transforms (used per rendered MP4 frame)."""
    cam = hud["cam"]
    it = hud["items"]
    pn = hud["panels"]
    it["hi"].data.body = info["hi_str"]
    it["score"].data.body = info["score_str"]
    it["info"].data.body = info["info_str"]
    it["center_big"].data.body = info["center_big"]
    it["center_sub"].data.body = info["center_sub"]
    it["badge"].data.body = info.get("badge_str", "AUTOPILOT")

    _place_text(cam, it["score"], 1240, 48, 30, True)
    _place_text(cam, it["hi"], 1116, 49, 22, True)
    _place_panel(cam, pn["score"], 980, 22, 272, 50, True)

    _place_text(cam, it["brand"], 46, 38, 20, True)
    _place_text(cam, it["info"], 46, 62, 12, True)
    _place_panel(cam, pn["info"], 28, 22, 320, 56, True)

    # Small AUTOPILOT pill just under scoreboard
    _place_text(cam, it["badge"], 1236, 97, 12, True)
    _place_panel(cam, pn["badge"], 1162, 81, 90, 31, True)

    _place_panel(cam, pn["center"], 640 - 310, 720 * 0.28 - 56, 620, 112, info["center_vis"])
    _place_text(cam, it["center_big"], 640, 720 * 0.28 - 18, 44, info["center_vis"])
    _place_text(cam, it["center_sub"], 640, 720 * 0.28 + 30, 18, info["center_vis"] and bool(info["center_sub"]))

    lv = info["legend_vis"]
    _place_panel(cam, pn["legend"], 28, 662, 556, 34, lv)
    _place_text(cam, it["legend"], 44, 679, 12, lv)

    _place_text(cam, it["milestone"], 1238, 134, 22, info["milestone_vis"])


def _key_hud_transforms(tb, hud, frame):
    cam = hud["cam"]
    for obj in list(hud["items"].values()) + list(hud["panels"].values()):
        # Only keyframe local location (x, y) and uniform scale (x) -> all 3 scale comps constant ratio
        tb.add(obj, "location", 0, frame, obj.location.x, 'LINEAR')
        tb.add(obj, "location", 1, frame, obj.location.y, 'LINEAR')
        # Scale: all three indices so zero-scale truly collapses object
        for idx in (0, 1, 2):
            tb.add(obj, "scale", idx, frame, obj.scale[idx], 'LINEAR')


# -----------------------------------------------------------------------------
# Baked particle FX pool
# -----------------------------------------------------------------------------
class BakeParticles:
    def __init__(self, count=56):
        fx_col = bpy.data.collections.get("DINO_FX")
        if fx_col is None:
            fx_col = models.ensure_collection("DINO_FX")
        m_sand = get_material("FX_SandPuff", "#F2DDB8", roughness=0.95, emission_hex="#E8CFA0", emission_strength=0.08)
        m_spark = get_emission_material("FX_SparkGold", "#FFD23F", strength=2.5)
        gb = GeoBuilder()
        gb.sphere((0, 0, 0), 1.0, m_sand, segments=8, rings=6)
        puff_mesh = gb.build_mesh("FX_BakePuffMesh")
        gb2 = GeoBuilder()
        gb2.box((0, 0, 0), (1.6, 0.4, 0.4), m_spark, bevel=0.08)
        spark_mesh = gb2.build_mesh("FX_BakeSparkMesh")

        self.puffs = []
        self.sparks = []
        for i in range(count):
            o = make_mesh_object(f"FX_BakeP_{i:03d}", puff_mesh, fx_col)
            o.scale = (0, 0, 0)
            self.puffs.append({"obj": o, "active": False})
        for i in range(28):
            o = make_mesh_object(f"FX_BakeS_{i:03d}", spark_mesh, fx_col)
            o.scale = (0, 0, 0)
            self.sparks.append({"obj": o, "active": False})
        self.rng = random.Random(5150)
        self.cursor = [0, 0]

    def emit(self, events):
        r = self.rng
        for kind, x, y, z, count in events:
            for _ in range(count):
                if kind == "crash":
                    arr = self.sparks
                    idx = self.cursor[1]
                    self.cursor[1] = (idx + 1) % len(arr)
                    p = arr[idx]
                    p.update(active=True, t=0.0, life=r.uniform(0.7, 1.2),
                             vx=r.uniform(-9, 9), vy=r.uniform(-3, 3), vz=r.uniform(3, 12),
                             s0=r.uniform(0.12, 0.26), grav=22.0, sand=False)
                else:
                    arr = self.puffs
                    idx = self.cursor[0]
                    self.cursor[0] = (idx + 1) % len(arr)
                    p = arr[idx]
                    is_dust = kind == "dust"
                    ang = r.uniform(0, math.tau)
                    p.update(active=True, t=0.0, life=r.uniform(0.32, 0.6),
                             vx=(math.cos(ang) * r.uniform(1.0, 4.0) - 4.0) if not is_dust else -5.5 - r.uniform(0, 3),
                             vy=r.uniform(-1.0, 1.0), vz=r.uniform(0.8, 3.0),
                             s0=r.uniform(0.10, 0.20), grav=5.0, sand=True)
                p["obj"].location = (x + r.uniform(-0.2, 0.2), y + r.uniform(-0.2, 0.2), max(0.05, z))
                p["obj"].rotation_euler = (0.0, r.uniform(0, 3.14), 0.0)

    def step_and_record(self, dt, tb, frame, active_set):
        for p in self.puffs + self.sparks:
            o = p["obj"]
            if not p["active"]:
                if p.get("was_active", False):
                    for idx in (0, 1, 2):
                        tb.add(o, "scale", idx, frame, 0.0, 'LINEAR')
                    p["was_active"] = False
                continue
            p["was_active"] = True
            active_set.add(o.name)
            p["t"] += dt
            if p["t"] >= p["life"]:
                p["active"] = False
                for idx in (0, 1, 2):
                    tb.add(o, "scale", idx, frame, 0.0, 'LINEAR')
                continue
            u = p["t"] / p["life"]
            p["vz"] -= p["grav"] * dt
            loc = o.location
            loc.x += p["vx"] * dt
            loc.y += p["vy"] * dt
            loc.z = max(0.04, loc.z + p["vz"] * dt)
            s = p["s0"] * (max(0.0, 1.0 - u * u)) * (0.8 + 1.2 * u if p["sand"] else 1.0)
            o.scale = (s, s, s)
            tb.add_vec(o, "location", frame, loc, (0, 1, 2), 'LINEAR')
            tb.add_vec(o, "scale", frame, o.scale, (0, 1, 2), 'LINEAR')


# -----------------------------------------------------------------------------
# Main bake entry point
# -----------------------------------------------------------------------------
def bake_demo_into_scene(duration_s=DEFAULT_DURATION, seed=2026, difficulty="NORMAL",
                         hi_score=260, progress_cb=None):
    scene = bpy.context.scene
    if bpy.data.objects.get("Dino_Root") is None:
        models.build_all_scene("EMERALD", difficulty)

    # Remove any prior baked FX particles & live obstacle instances for clean bake
    fx_col = bpy.data.collections.get("DINO_FX")
    if fx_col is not None:
        for o in list(fx_col.objects):
            bpy.data.objects.remove(o, do_unlink=True)
    obs_col = bpy.data.collections["DINO_OBSTACLES"]
    for o in list(obs_col.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    # Clear material/light/world animation from prior bakes
    for block in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.worlds):
        for b in block:
            if b.animation_data:
                b.animation_data_clear()
            nt = getattr(b, "node_tree", None)
            if nt is not None and nt.animation_data:
                nt.animation_data_clear()
            data = getattr(b, "data", None)
            if data is not None and getattr(data, "animation_data", None):
                data.animation_data_clear()
    for w in bpy.data.worlds:
        if w.node_tree and w.node_tree.animation_data:
            w.node_tree.animation_data_clear()

    scene.render.fps = FPS
    scene.render.fps_base = 1.0
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100

    cam = bpy.data.objects.get("Dino_Camera") or scene.camera
    scene.camera = cam
    dino_root = bpy.data.objects.get("Dino_Root")
    rig = models.bind_rig(dino_root)

    # Collect animated rig objects explicitly
    rig_loc = [rig.get(k) for k in ("root", "body", "neck", "head", "hip_l", "hip_r")]
    rig_rot = [rig.get(k) for k in ("root", "body", "neck", "head", "jaw", "tail1", "tail2",
                                    "arm_l", "arm_r", "thigh_l", "thigh_r", "shin_l", "shin_r",
                                    "foot_l", "foot_r")]
    rig_scl = [rig.get(k) for k in ("body", "eyes_open", "eyes_dead")]
    rig_loc = [o for o in rig_loc if o is not None]
    rig_rot = [o for o in rig_rot if o is not None]
    rig_scl = [o for o in rig_scl if o is not None]

    # Obstacle pool: 7 slots per kind (more than ever simultaneously visible)
    tcol = bpy.data.collections["DINO_TEMPLATES"]
    templates = {}
    for o in tcol.objects:
        k = o.get("tmpl_kind")
        if k in OBSTACLE_TYPES and o.parent is None:
            templates[k] = o

    pool = {}
    for kind, tmpl in templates.items():
        slots = []
        for sidx in range(7):
            root_copy, _ = clone_hierarchy(tmpl, obs_col, name_prefix=f"DemoObs_{kind}_{sidx}")
            root_copy["demo_pool"] = True
            root_copy.location = (DINO_X - 40.0, 0.0, -60.0)
            root_copy.scale = (0.0, 0.0, 0.0)
            wings = []
            for ch in root_copy.children_recursive:
                if "wing_side" in ch:
                    wings.append((ch, float(ch["wing_side"])))
            slots.append({"root": root_copy, "wings": wings, "obs_id": None, "scale_on": False})
        pool[kind] = slots

    # Sim setup
    sim = SimState(difficulty=difficulty, hi_score=hi_score, seed=seed)
    sim.day_mode = "DAY"
    sim.night_w = 0.0
    sim.day_phase = 0.12
    sim.start_run()  # reset to RUNNING baseline, then put into READY intro
    sim.state = "READY"
    sim.sfx_events.clear()
    sim.obstacles = []
    sim.distance = 0.0
    sim.score = 0.0

    env_refs = {
        "sun_light": bpy.data.objects.get("Dino_SunLight"),
        "fill_light": bpy.data.objects.get("Dino_FillLight"),
        "rim_light": bpy.data.objects.get("Dino_RimLight"),
        "lamp_light": bpy.data.objects.get("Dino_LampLight"),
        "sun_disc": bpy.data.objects.get("Sky_SunDisc"),
        "moon_disc": bpy.data.objects.get("Sky_MoonDisc"),
    }
    world = scene.world
    if world and world.node_tree:
        env_refs["world_bg"] = world.node_tree.nodes.get("Background")

    scrollers = models.iter_env_scrollers()
    ai_mem = {}
    fx = BakeParticles(56)
    tb = TrackBaker()

    total_frames = int(round(duration_s * FPS))
    scene.frame_start = 1
    scene.frame_end = total_frames

    hud = build_hud_3d(cam)
    hud_frames = {}
    sfx_timeline = []
    night_val_node = None
    dusk_val_node = None
    sky_mat = bpy.data.materials.get("Dino_SkyMat")
    if sky_mat and sky_mat.node_tree:
        night_val_node = sky_mat.node_tree.nodes.get("NightVal")
        dusk_val_node = sky_mat.node_tree.nodes.get("DuskVal")
    star_val_node = None
    smat = bpy.data.materials.get("Dino_StarsMat")
    if smat and smat.node_tree:
        star_val_node = smat.node_tree.nodes.get("StarVal")

    # Seed every pooled obstacle slot with explicit hidden state at frame 1
    for kind, slots in pool.items():
        for s in slots:
            root = s["root"]
            for idx in (0, 1, 2):
                tb.add(root, "scale", idx, 1, 0.0, 'CONSTANT')
            tb.add(root, "location", 0, 1, DINO_X - 40.0, 'CONSTANT')
            tb.add(root, "location", 2, 1, -60.0, 'CONSTANT')
            for wobj, _ in s["wings"]:
                tb.add(wobj, "rotation_euler", 0, 1, 0.0, 'LINEAR')

    # Seed all FX particles hidden at frame 1
    for p in fx.puffs + fx.sparks:
        for idx in (0, 1, 2):
            tb.add(p["obj"], "scale", idx, 1, 0.0, 'CONSTANT')

    started = False
    max_score = 0
    jump_count = 0
    duck_frames = 0
    milestones = 0
    prev_score_bucket = 0

    t_start = time.time()
    for f in range(1, total_frames + 1):
        t = (f - 1) / float(FPS)

        # Scripted showcase schedule
        if t < 7.0:
            cam_mode = "SIDE"
        elif t < 12.5:
            cam_mode = "THREE_Q"
        elif t < 19.0:
            cam_mode = "SIDE"
        elif t < 22.5:
            cam_mode = "THREE_Q"
        else:
            cam_mode = "SIDE"
        sim.camera_mode = cam_mode

        if t < 8.2:
            sim.day_mode = "DAY"
        elif t < 20.2:
            sim.day_mode = "NIGHT"
        else:
            sim.day_mode = "DAY"

        frame_sfx = []
        for sub in range(int(round((1.0 / FPS) / SUB_DT))):
            st = t + sub * SUB_DT
            if st < 0.9:
                sim.step(SUB_DT)
            else:
                if not started:
                    started = True
                    sim.start_run()
                    sim.press_jump()  # initial leap into action
                    frame_sfx.extend(sim.sfx_events)
                    sim.sfx_events.clear()
                step_autopilot(sim, ai_mem, SUB_DT)
                frame_sfx.extend(sim.sfx_events)
                sim.sfx_events.clear()
                sim.land_impact = max(0.0, sim.land_impact - SUB_DT * 4.5)

        for ev in frame_sfx:
            sfx_timeline.append((round(t, 5), ev))
            if ev == "jump":
                jump_count += 1
            elif ev == "milestone":
                milestones += 1
        if sim.ducking:
            duck_frames += 1
        max_score = max(max_score, int(sim.score))

        # FX events
        fx.emit(sim.fx_events)
        sim.fx_events.clear()
        fx.step_and_record(1.0 / FPS, tb, f, set())

        # Dino pose
        models.pose_dino(
            rig, sim.state, sim.dino_z, sim.dino_vz, sim.on_ground,
            sim.ducking, sim.anim_phase, sim.speed, sim.death_timer, sim.death_z,
            duck_blend=1.0 if sim.ducking else 0.0,
            land_impact=sim.land_impact if sim.on_ground else 0.0,
        )
        for o in rig_loc:
            tb.add_vec(o, "location", f, o.location, (0, 1, 2), 'LINEAR')
        for o in rig_rot:
            tb.add_vec(o, "rotation_euler", f, o.rotation_euler, (0, 1, 2), 'LINEAR')
        for o in rig_scl:
            tb.add_vec(o, "scale", f, o.scale, (0, 1, 2), 'CONSTANT' if o.get("dino_part") in ("eyes_open", "eyes_dead") else 'LINEAR')

        # Obstacle pool assignment (stable per obstacle id)
        used_slot_ids = set()
        # Keep existing assignments whose obstacle is still alive
        alive_by_id = {o["id"]: o for o in sim.obstacles}
        for kind, slots in pool.items():
            for s in slots:
                if s["obs_id"] is not None and s["obs_id"] not in alive_by_id:
                    s["obs_id"] = None
            # Assign new obstacles
            kind_obs = [o for o in sim.obstacles if o["kind"] == kind]
            assigned = {s["obs_id"] for s in slots if s["obs_id"] is not None}
            free = [s for s in slots if s["obs_id"] is None]
            for o in kind_obs:
                if o["id"] not in assigned and free:
                    s = free.pop(0)
                    s["obs_id"] = o["id"]
                    assigned.add(o["id"])
                    s["just_spawned"] = True

            for s in slots:
                root = s["root"]
                oid = s["obs_id"]
                if oid is not None and oid in alive_by_id:
                    o = alive_by_id[oid]
                    root.location = (o["x"], 0.0, o["z"])
                    root.scale = (1.0, 1.0, 1.0)
                    s["scale_on"] = True
                    flap = math.sin(o["flap_phase"]) * 0.78 if o["is_bird"] else 0.0
                    for wobj, sy in s["wings"]:
                        wobj.rotation_euler.x = sy * flap
                    # Position x & z on active frames, plus z fixed; scale CONSTANT on transitions
                    tb.add(root, "location", 0, f, root.location.x, 'LINEAR')
                    tb.add(root, "location", 2, f, root.location.z, 'LINEAR')
                    for idx in (0, 1, 2):
                        tb.add(root, "scale", idx, f, 1.0, 'CONSTANT')
                    for wobj, _ in s["wings"]:
                        tb.add(wobj, "rotation_euler", 0, f, wobj.rotation_euler.x, 'LINEAR')
                    used_slot_ids.add(root.as_pointer())
                else:
                    s["obs_id"] = None
                    if s["scale_on"]:
                        root.location = (DINO_X - 40.0, 0.0, -60.0)
                        for idx in (0, 1, 2):
                            tb.add(root, "scale", idx, f, 0.0, 'CONSTANT')
                        # Also key location at this boundary so next spawn interpolation doesn't slide on-screen
                        tb.add(root, "location", 0, f, root.location.x, 'CONSTANT')
                        tb.add(root, "location", 2, f, root.location.z, 'CONSTANT')
                        s["scale_on"] = False

        # Ensure hidden slots have explicit location keys right before re-activation so LINEAR
        # location keys never slide a visible object across screen (scale CONSTANT=0 hides mid-frames,
        # and at activation frame f scale becomes 1 at exact spawn x).

        # Scrollers (location X every frame -> exact at all rendered integer frames)
        models.update_scrollers(scrollers, sim.distance, sim.run_time)
        for o in scrollers:
            tb.add(o, "location", 0, f, o.location.x, 'LINEAR')

        # Camera pose & shake
        sh = sim.shake
        shake = (math.sin(t * 67.0) * 0.28 * sh, 0.0, math.cos(t * 53.0) * 0.28 * sh)
        models.apply_camera_pose(cam, mode=cam_mode, shake=shake, focus_z=sim.dino_z)
        tb.add_vec(cam, "location", f, cam.location, (0, 1, 2), 'LINEAR')
        tb.add_vec(cam, "rotation_euler", f, cam.rotation_euler, (0, 1, 2), 'LINEAR')
        tb.add(cam.data, "lens", 0, f, cam.data.lens, 'CONSTANT')

        # Atmosphere (every 2 frames is plenty for smooth sky/light blend)
        models.apply_atmosphere(env_refs, sim.night_w)
        if f % 2 == 1 or f == total_frames:
            sun = env_refs["sun_light"]
            if sun:
                tb.add(sun.data, "energy", 0, f, sun.data.energy, 'LINEAR')
                tb.add_vec(sun.data, "color", f, sun.data.color, (0, 1, 2), 'LINEAR')
                tb.add_vec(sun, "rotation_euler", f, sun.rotation_euler, (0, 1, 2), 'LINEAR')
            fill = env_refs["fill_light"]
            if fill:
                tb.add(fill.data, "energy", 0, f, fill.data.energy, 'LINEAR')
                tb.add_vec(fill.data, "color", f, fill.data.color, (0, 1, 2), 'LINEAR')
            rim = env_refs["rim_light"]
            if rim:
                tb.add(rim.data, "energy", 0, f, rim.data.energy, 'LINEAR')
                tb.add_vec(rim.data, "color", f, rim.data.color, (0, 1, 2), 'LINEAR')
            lamp = env_refs.get("lamp_light")
            if lamp:
                tb.add(lamp.data, "energy", 0, f, lamp.data.energy, 'LINEAR')
            bg = env_refs.get("world_bg")
            if bg is not None and world and world.node_tree:
                col_sock = bg.inputs["Color"]
                dp = col_sock.path_from_id("default_value")
                val = col_sock.default_value
                for idx in (0, 1, 2):
                    tb.add(world.node_tree, dp, idx, f, val[idx], 'LINEAR')
                s_sock = bg.inputs["Strength"]
                tb.add(world.node_tree, s_sock.path_from_id("default_value"), 0, f, s_sock.default_value, 'LINEAR')
            sd = env_refs.get("sun_disc")
            if sd:
                tb.add_vec(sd, "location", f, sd.location, (0, 1, 2), 'LINEAR')
                tb.add_vec(sd, "scale", f, sd.scale, (0, 1, 2), 'LINEAR')
                tb.add(sd, "hide_render", 0, f, 1.0 if sd.hide_render else 0.0, 'CONSTANT')
            md = env_refs.get("moon_disc")
            if md:
                tb.add_vec(md, "location", f, md.location, (0, 1, 2), 'LINEAR')
                tb.add(md, "hide_render", 0, f, 1.0 if md.hide_render else 0.0, 'CONSTANT')
            if night_val_node is not None and sky_mat and sky_mat.node_tree:
                sock = night_val_node.outputs[0]
                tb.add(sky_mat.node_tree, sock.path_from_id("default_value"), 0, f, sock.default_value, 'LINEAR')
            if dusk_val_node is not None and sky_mat and sky_mat.node_tree:
                sock = dusk_val_node.outputs[0]
                tb.add(sky_mat.node_tree, sock.path_from_id("default_value"), 0, f, sock.default_value, 'LINEAR')
            if star_val_node is not None and smat and smat.node_tree:
                sock = star_val_node.outputs[0]
                tb.add(smat.node_tree, sock.path_from_id("default_value"), 0, f, sock.default_value, 'LINEAR')

        # HUD (text bodies for MP4 via apply_hud_frame; transforms keyframed for timeline)
        apply_hud_frame(hud, hud_state_from_sim(sim, t, autopilot=True))
        h_info = hud_state_from_sim(sim, t, autopilot=True)
        hud_frames[str(f)] = h_info
        _key_hud_transforms(tb, hud, f)

        if progress_cb and (f % 60 == 0 or f == total_frames):
            progress_cb(f, total_frames)

    n_keys, write_s = tb.write_all()
    scene.frame_set(1)
    bake_s = time.time() - t_start

    # Leave pool objects at frame 1 state (hidden except active)
    manifest = {
        "fps": FPS,
        "frame_start": 1,
        "frame_end": total_frames,
        "duration_s": duration_s,
        "hi_score_start": hi_score,
        "max_score": max_score,
        "jumps": jump_count,
        "duck_frames": duck_frames,
        "milestones": milestones,
        "crashes": sum(1 for _, ev in sfx_timeline if ev == "crash"),
        "sfx_timeline": sfx_timeline,
        "hud_frames": hud_frames,
    }

    # Save manifest to JSON for parallel video render processes
    out_dir = Path(bpy.path.abspath("//")) if bpy.data.filepath else Path("D:/Storage/MISC/DinoGame3D")
    try:
        import json
        (out_dir / "demo_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    except Exception as e:
        print("Warning: could not write demo_manifest.json:", e)

    print(f"[Dino3D] Baked {total_frames} frames in {bake_s:.2f}s "
          f"({n_keys} keys written in {write_s:.2f}s, {len(tb.tracks)} fcurves). "
          f"Score={max_score}, jumps={jump_count}, duck_frames={duck_frames}, crashes={manifest['crashes']}, "
          f"milestones={milestones}, night_w_end={sim.night_w:.2f}")
    return manifest


def load_manifest(path):
    import json
    return json.loads(Path(path).read_text(encoding="utf-8"))
