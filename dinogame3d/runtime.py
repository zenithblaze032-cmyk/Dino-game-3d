"""Live playable runtime inside Blender's 3D Viewport (modal operator + blf HUD)."""

import json
import math
import os
import random
import time
import traceback
from pathlib import Path

import bpy
import blf
from mathutils import Vector

from .config import DIFFICULTY, OBSTACLE_TYPES, DINO_X, CAMERA_LABELS, clamp, lerp
from . import models, sfx
from .meshkit import GeoBuilder, get_material, get_emission_material, clone_hierarchy
from .sim import SimState, step_autopilot

STEP_DT = 1.0 / 120.0
JUMP_KEYS = {'SPACE', 'W', 'UP_ARROW', 'UP', 'Z'}
DUCK_KEYS = {'DOWN_ARROW', 'DOWN', 'S'}

SESSION = None  # Active session during modal play (used by draw handler & tests)


# -----------------------------------------------------------------------------
# High-score persistence
# -----------------------------------------------------------------------------
def _score_file():
    try:
        if bpy.data.filepath:
            return Path(bpy.path.abspath("//dino_highscore.json"))
        return Path.home() / "dino_3d_highscore.json"
    except Exception:
        return Path.home() / "dino_3d_highscore.json"


def load_hi_score():
    try:
        p = _score_file()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return int(data.get("hi_score", 0))
    except Exception:
        pass
    return 0


def save_hi_score(score):
    try:
        p = _score_file()
        best = max(int(score), load_hi_score())
        p.write_text(json.dumps({"hi_score": best}, indent=2), encoding="utf-8")
        return best
    except Exception:
        return int(score)


# -----------------------------------------------------------------------------
# Temporarily silence baked keyframes so live play owns every property
# -----------------------------------------------------------------------------
def mute_all_animation(scene):
    saved = []
    seen = set()

    def _visit(id_block):
        if id_block is None:
            return
        key = id_block.as_pointer() if hasattr(id_block, "as_pointer") else id(id_block)
        if key in seen:
            return
        seen.add(key)
        ad = getattr(id_block, "animation_data", None)
        if ad is not None:
            nla = [(tr, tr.mute) for tr in getattr(ad, "nla_tracks", [])]
            slot = getattr(ad, "action_slot", None)
            saved.append((id_block, ad.action, slot, nla))
            ad.action = None
            for tr in getattr(ad, "nla_tracks", []):
                tr.mute = True

    _visit(scene)
    for col_name in ("objects", "materials", "lights", "cameras", "worlds", "node_groups"):
        for block in getattr(bpy.data, col_name, []):
            _visit(block)
            data = getattr(block, "data", None)
            _visit(data)
            nt = getattr(block, "node_tree", None)
            _visit(nt)
    return saved


def restore_all_animation(saved, scene):
    for id_block, action, slot, nla in saved:
        try:
            ad = id_block.animation_data
            if ad is None:
                continue
            ad.action = action
            if slot is not None and hasattr(ad, "action_slot"):
                try:
                    ad.action_slot = slot
                except Exception:
                    pass
            for tr, mute in nla:
                tr.mute = mute
        except Exception:
            pass
    try:
        scene.frame_set(scene.frame_current)
    except Exception:
        pass


# -----------------------------------------------------------------------------
# Game Session: binds simulation state to Blender objects
# -----------------------------------------------------------------------------
class GameSession:
    def __init__(self, scene, difficulty="NORMAL", hi_score=None, seed=None):
        self.scene = scene
        if difficulty not in DIFFICULTY:
            difficulty = "NORMAL"
        self.rig_root = bpy.data.objects.get("Dino_Root")
        self.rig = models.bind_rig(self.rig_root)
        self.camera = bpy.data.objects.get("Dino_Camera") or scene.camera

        # Templates map kind -> root object in DINO_TEMPLATES
        self.templates = {}
        tcol = bpy.data.collections.get("DINO_TEMPLATES")
        if tcol is not None:
            for o in tcol.objects:
                k = o.get("tmpl_kind")
                if k in OBSTACLE_TYPES and o.parent is None:
                    self.templates[k] = o

        self.obs_col = bpy.data.collections.get("DINO_OBSTACLES")
        if self.obs_col is None:
            self.obs_col = models.ensure_collection("DINO_OBSTACLES")
            wcol = bpy.data.collections.get("DINO_WORLD")
            if wcol is not None and self.obs_col.name not in wcol.children:
                try:
                    self.scene.collection.children.unlink(self.obs_col)
                    wcol.children.link(self.obs_col)
                except Exception:
                    pass

        self.obs_map = {}     # obs["id"] -> (root_obj, [(wing_obj, side_sign), ...])
        self.scrollers = models.iter_env_scrollers()

        self.env_refs = {
            "sun_light": bpy.data.objects.get("Dino_SunLight"),
            "fill_light": bpy.data.objects.get("Dino_FillLight"),
            "rim_light": bpy.data.objects.get("Dino_RimLight"),
            "lamp_light": bpy.data.objects.get("Dino_LampLight"),
            "sun_disc": bpy.data.objects.get("Sky_SunDisc"),
            "moon_disc": bpy.data.objects.get("Sky_MoonDisc"),
            "sky": bpy.data.objects.get("Sky_Backdrop"),
            "stars": bpy.data.objects.get("Sky_Stars"),
        }
        if scene.world and scene.world.node_tree:
            self.env_refs["world_bg"] = scene.world.node_tree.nodes.get("Background")

        if hi_score is None:
            hi_score = load_hi_score()
        # Hide baked demo pool obstacles while live-playing (their keyframes are muted;
        # restoring animation + frame_set on exit brings them right back).
        self._baked_pool = []
        for o in list(self.obs_col.objects):
            if o.parent is None:
                self._baked_pool.append(o)
                o.scale = (0.0, 0.0, 0.0)

        self.sim = SimState(difficulty=difficulty, hi_score=hi_score, seed=seed)
        self.time = 0.0
        self._rng = random.Random(9182 if seed is None else (seed + 77))
        self._init_particles()

    # ------------------------------------------------------------------
    def _init_particles(self):
        fx_col = bpy.data.collections.get("DINO_FX")
        if fx_col is None:
            fx_col = models.ensure_collection("DINO_FX")
        # Hide any baked demo FX meshes (restored by animation on exit)
        for o in list(fx_col.objects):
            if not o.name.startswith("FX_P_"):
                o.scale = (0.0, 0.0, 0.0)
        m_sand = get_material("FX_SandPuff", "#F2DDB8", roughness=0.95, emission_hex="#E8CFA0", emission_strength=0.08)
        m_spark = get_emission_material("FX_SparkGold", "#FFD23F", strength=2.5)
        m_red = get_material("FX_CrashRed", "#FF5D47", roughness=0.4, emission_hex="#FF4A30", emission_strength=1.2)
        m_star = get_material("FX_StarWhite", "#FFF8DC", roughness=0.3, emission_hex="#FFE98A", emission_strength=1.6)

        gp = GeoBuilder()
        gp.sphere((0, 0, 0), 1.0, m_sand, segments=8, rings=6)
        puff_mesh = gp.build_mesh("FX_PuffMesh")

        gs = GeoBuilder()
        gs.box((0, 0, 0), (1.5, 0.45, 0.45), m_spark, bevel=0.1)
        spark_mesh = gs.build_mesh("FX_SparkMesh")

        gr = GeoBuilder()
        gr.box((0, 0, 0), (1.0, 1.0, 1.0), m_red, bevel=0.18)
        red_mesh = gr.build_mesh("FX_RedMesh")

        gt = GeoBuilder()
        gt.wedge((0, 0, 0), (1.6, 1.2, 1.6), m_star, bevel=0.08)
        star_mesh = gt.build_mesh("FX_StarMesh")

        self.fx_pool = []
        self.fx_meshes = {
            "dust": puff_mesh, "land": puff_mesh, "jump_dust": puff_mesh,
            "crash": spark_mesh, "crash_red": red_mesh, "crash_star": star_mesh,
        }
        from .meshkit import make_mesh_object
        for i in range(110):
            obj = make_mesh_object(f"FX_P_{i:03d}", puff_mesh, fx_col)
            obj.scale = (0.0, 0.0, 0.0)
            try:
                obj.visible_shadow = False
            except Exception:
                pass
            self.fx_pool.append({
                "obj": obj, "active": False, "t": 0.0, "life": 1.0,
                "vx": 0.0, "vy": 0.0, "vz": 0.0, "s0": 0.1, "grav": 0.0,
                "spin": 0.0, "kind": "dust",
            })
        self._fx_cursor = 0

    def _emit_particles(self, events):
        for ev in events:
            kind, x, y, z, count = ev
            for _ in range(count):
                slot = self.fx_pool[self._fx_cursor]
                self._fx_cursor = (self._fx_cursor + 1) % len(self.fx_pool)
                r = self._rng
                slot["active"] = True
                slot["t"] = 0.0
                slot["kind"] = kind
                if kind == "dust":
                    slot["obj"].data = self.fx_meshes["dust"]
                    slot["life"] = r.uniform(0.35, 0.65)
                    slot["vx"] = -self.sim.speed * 0.22 - r.uniform(0.5, 2.5)
                    slot["vy"] = r.uniform(-0.6, 0.6)
                    slot["vz"] = r.uniform(0.5, 1.8)
                    slot["s0"] = r.uniform(0.10, 0.20)
                    slot["grav"] = 1.5
                elif kind in ("land", "jump_dust"):
                    slot["obj"].data = self.fx_meshes["land"]
                    slot["life"] = r.uniform(0.38, 0.62)
                    side = -1.0 if r.random() < 0.5 else 1.0
                    slot["vx"] = side * r.uniform(1.2, 4.5)
                    slot["vy"] = r.uniform(-1.4, 1.4)
                    slot["vz"] = r.uniform(1.0, 3.6)
                    slot["s0"] = r.uniform(0.12, 0.24)
                    slot["grav"] = 6.0
                else:  # crash confetti/sparks
                    mk = r.choice(("crash", "crash_red", "crash_star"))
                    slot["obj"].data = self.fx_meshes[mk]
                    slot["life"] = r.uniform(0.85, 1.35)
                    ang = r.uniform(0, math.tau)
                    spd = r.uniform(2.5, 9.5)
                    slot["vx"] = math.cos(ang) * spd
                    slot["vy"] = r.uniform(-3.5, 3.5)
                    slot["vz"] = abs(math.sin(ang)) * spd + r.uniform(2.0, 6.0)
                    slot["s0"] = r.uniform(0.12, 0.26)
                    slot["grav"] = 20.0
                slot["spin"] = r.uniform(-8.0, 8.0)
                slot["obj"].location = (x, y + r.uniform(-0.2, 0.2), z)
                slot["obj"].rotation_euler = (0.0, 0.0, r.uniform(0, math.tau))

    def _update_particles(self, dt):
        for p in self.fx_pool:
            if not p["active"]:
                continue
            if dt <= 0.0:
                continue
            p["t"] += dt
            if p["t"] >= p["life"]:
                p["active"] = False
                p["obj"].scale = (0.0, 0.0, 0.0)
                continue
            u = p["t"] / p["life"]
            p["vz"] -= p["grav"] * dt
            loc = p["obj"].location
            loc.x += p["vx"] * dt
            loc.y += p["vy"] * dt
            loc.z += p["vz"] * dt
            if loc.z < 0.04:
                loc.z = 0.04
            obj = p["obj"]
            if p["kind"] in ("dust", "land", "jump_dust"):
                s = p["s0"] * (0.6 + 1.6 * u) * max(0.0, 1.0 - u * u)
            else:
                s = p["s0"] * (1.0 - u * u)
            obj.scale = (s, s, s)
            obj.rotation_euler.y += p["spin"] * dt

    # ------------------------------------------------------------------
    def _find_wings(self, root):
        out = []
        stack = list(root.children)
        while stack:
            ch = stack.pop()
            if "wing_side" in ch:
                out.append((ch, float(ch["wing_side"])))
            stack.extend(ch.children)
        return out

    def sync_obstacles(self):
        live_ids = set()
        for obs in self.sim.obstacles:
            oid = obs["id"]
            live_ids.add(oid)
            if oid not in self.obs_map:
                tmpl = self.templates.get(obs["kind"])
                if tmpl is None:
                    continue
                root, _ = clone_hierarchy(tmpl, self.obs_col, name_prefix=f"Obs_{oid}")
                root.location = (obs["x"], 0.0, obs["z"])
                root.rotation_euler = (0.0, 0.0, 0.0)
                root.scale = (1.0, 1.0, 1.0)
                # Live instances must not be hidden even though template col is excluded
                self.obs_map[oid] = (root, self._find_wings(root))

            root, wings = self.obs_map[oid]
            root.location = (obs["x"], 0.0, obs["z"])
            if obs["is_bird"] and wings:
                flap = math.sin(obs["flap_phase"]) * 0.78
                for wobj, sy in wings:
                    wobj.rotation_euler.x = sy * flap

        dead_ids = [k for k in self.obs_map if k not in live_ids]
        for k in dead_ids:
            root, _ = self.obs_map.pop(k)
            for ch in list(root.children_recursive):
                bpy.data.objects.remove(ch, do_unlink=True)
            bpy.data.objects.remove(root, do_unlink=True)

    def clear_obstacles(self):
        for root, _ in list(self.obs_map.values()):
            for ch in list(root.children_recursive):
                bpy.data.objects.remove(ch, do_unlink=True)
            try:
                bpy.data.objects.remove(root, do_unlink=True)
            except Exception:
                pass
        self.obs_map.clear()
        for p in self.fx_pool:
            p["active"] = False
            p["obj"].scale = (0.0, 0.0, 0.0)

    # ------------------------------------------------------------------
    def apply(self, dt, play_audio=True):
        sim = self.sim
        if not sim.paused:
            self.time += dt
            sim.land_impact = max(0.0, sim.land_impact - dt * 4.5)

        fx = list(sim.fx_events)
        sim.fx_events.clear()
        if not sim.paused:
            self._emit_particles(fx)

        # Pose dino
        if self.rig:
            models.pose_dino(
                self.rig, sim.state, sim.dino_z, sim.dino_vz, sim.on_ground,
                sim.ducking, sim.anim_phase, sim.speed, sim.death_timer, sim.death_z,
                duck_blend=1.0 if sim.ducking else 0.0,
                land_impact=sim.land_impact if sim.on_ground else 0.0,
            )

        self.sync_obstacles()
        self._update_particles(0.0 if sim.paused else dt)
        models.update_scrollers(self.scrollers, sim.distance, sim.run_time)
        models.apply_atmosphere(self.env_refs, sim.night_w)

        # Camera with deterministic shake
        sh = sim.shake
        shake = (0.0, 0.0, 0.0)
        if sh > 0.001:
            t = self.time * 65.0
            shake = (math.sin(t * 1.1) * 0.28 * sh, math.sin(t * 0.7) * 0.12 * sh, math.cos(t * 1.3) * 0.28 * sh)
        if self.camera is not None:
            models.apply_camera_pose(self.camera, mode=sim.camera_mode, shake=shake, focus_z=sim.dino_z)
            self.camera.data.lens = self.camera.data.lens  # keep evaluated

        if play_audio:
            evs = list(sim.sfx_events)
            sim.sfx_events.clear()
            if not sim.paused or "ui" in evs:
                sfx.play_sfx(evs, muted=sim.muted)
        else:
            sim.sfx_events.clear()

    def restart(self, difficulty=None):
        sim = self.sim
        hi = save_hi_score(sim.hi_score)
        diff = difficulty or sim.difficulty
        cam_mode = sim.camera_mode
        day_mode = sim.day_mode
        muted = sim.muted
        self.clear_obstacles()
        self.sim = SimState(difficulty=diff, hi_score=hi, seed=int(time.time() * 1000) & 0xFFFF)
        self.sim.camera_mode = cam_mode
        self.sim.day_mode = day_mode
        self.sim.muted = muted
        self.sim.start_run()


# -----------------------------------------------------------------------------
# Live blf HUD
# -----------------------------------------------------------------------------
_FONT_CACHE = {}


def _get_font(kind):
    if kind in _FONT_CACHE:
        return _FONT_CACHE[kind]
    fid = 0
    try:
        base = Path(bpy.utils.resource_path('LOCAL')) / "datafiles" / "fonts"
        fname = "DejaVuSansMono.woff2" if kind == "mono" else "Inter.woff2"
        p = base / fname
        if p.exists():
            fid = blf.load(str(p))
    except Exception:
        fid = 0
    _FONT_CACHE[kind] = fid
    return fid


def _draw_text(font, text, x, y, size, rgba, align='LEFT', shadow=True):
    blf.size(font, max(8, int(size)))
    w, h = blf.dimensions(font, text)
    if align == 'RIGHT':
        x -= w
    elif align == 'CENTER':
        x -= w * 0.5
    if shadow:
        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 3, 0.0, 0.0, 0.0, min(0.85, rgba[3] * 0.8))
        blf.shadow_offset(font, 2, -2)
    blf.color(font, rgba[0], rgba[1], rgba[2], rgba[3])
    blf.position(font, float(x), float(y), 0.0)
    blf.draw(font, text)
    if shadow:
        blf.disable(font, blf.SHADOW)


def _draw_hud_handler(session):
    try:
        region = bpy.context.region
        w = region.width if region is not None else 1280
        h = region.height if region is not None else 720
        sim = session.sim
        s = clamp(h / 900.0, 0.72, 1.45)
        mono = _get_font("mono")
        sans = _get_font("sans")
        white = (1.0, 0.99, 0.96, 1.0)
        cream = (0.98, 0.90, 0.70, 1.0)
        gold = (1.0, 0.80, 0.22, 1.0)
        mint = (0.45, 1.0, 0.68, 1.0)
        coral = (1.0, 0.48, 0.38, 1.0)

        # --- Top-right HI / score ---
        score_txt = f"{int(sim.score):05d}"
        hi_txt = f"HI {int(sim.hi_score):05d}"
        y_top = h - 46 * s
        if sim.milestone_flash > 0.0 and int(sim.milestone_flash * 12) % 2 == 0:
            _draw_text(mono, score_txt, w - 26 * s, y_top, 30 * s, gold, align='RIGHT')
        else:
            _draw_text(mono, score_txt, w - 26 * s, y_top, 30 * s, white, align='RIGHT')
        _draw_text(mono, hi_txt, w - 150 * s, y_top + 2 * s, 24 * s, cream, align='RIGHT')

        # --- Top-left title + telemetry ---
        _draw_text(sans, "CHROME DINO 3D", 26 * s, h - 42 * s, 22 * s, white)
        info = f"{sim.difficulty}  SPD {sim.speed:4.1f}  CAM {CAMERA_LABELS.get(sim.camera_mode, sim.camera_mode).upper()}"
        _draw_text(mono, info, 26 * s, h - 66 * s, 13 * s, cream)

        badges = []
        if getattr(session, "autopilot", False):
            badges.append("AUTOPILOT ON")
        badges.append(f"SKY: {sim.day_mode}")
        if sim.muted:
            badges.append("MUTED")
        if badges:
            _draw_text(mono, "   ".join(badges), 26 * s, h - 88 * s, 12 * s, mint if getattr(session, "autopilot", False) else cream)

        # --- Milestone toast ---
        if sim.milestone_flash > 0.0 and sim.state == "RUNNING":
            a = clamp(sim.milestone_flash, 0.0, 1.0)
            _draw_text(sans, f"+100  NICE!", w * 0.5, h - 68 * s, 26 * s,
                       (1.0, 0.82, 0.25, a), align='CENTER')

        # --- Near-miss toast ---
        if getattr(sim, "near_miss_flash", 0.0) > 0.0 and sim.state == "RUNNING":
            a = clamp(sim.near_miss_flash, 0.0, 1.0)
            _draw_text(sans, "CLOSE! +15", w * 0.5, h - 100 * s, 20 * s,
                       (0.38, 0.95, 0.90, a), align='CENTER')

        # --- Bottom controls legend (wrapped on narrow viewports) ---
        y1 = 48 * s
        y2 = 26 * s
        line1 = "SPACE/UP: Jump    DOWN/S: Duck    C: Camera    N: Day/Night"
        line2 = "TAB: Autopilot  P: Pause  R: Restart  F11: Fullscreen  1/2/3: Diff  M: Mute  ESC: Quit"
        _draw_text(mono, line1, 26 * s, y1, 13 * s, white)
        _draw_text(mono, line2, 26 * s, y2, 13 * s, white)

        # --- Center state cards ---
        if sim.paused:
            _draw_text(sans, "PAUSED", w * 0.5, h * 0.58, 48 * s, white, align='CENTER')
            _draw_text(mono, "Press P to Resume", w * 0.5, h * 0.58 - 38 * s, 20 * s, cream, align='CENTER')
        elif sim.state == "READY":
            _draw_text(sans, "READY TO RUN?", w * 0.5, h * 0.75, 44 * s, white, align='CENTER')
            _draw_text(sans, "Press SPACE or UP to Start", w * 0.5, h * 0.75 - 44 * s, 24 * s, gold, align='CENTER')
            _draw_text(mono, "Jump cacti. Duck or jump pterodactyls. Chase the HI score!", w * 0.5, h * 0.75 - 82 * s, 15 * s, white, align='CENTER')
        elif sim.state == "DEAD":
            _draw_text(sans, "GAME OVER", w * 0.5, h * 0.68, 50 * s, coral, align='CENTER')
            _draw_text(mono, f"Score {int(sim.score)}     Best {int(sim.hi_score)}", w * 0.5, h * 0.68 - 48 * s, 24 * s, white, align='CENTER')
            y_off = h * 0.68 - 88 * s
            if sim.new_best and sim.hi_score > 0:
                _draw_text(sans, "NEW HIGH SCORE!", w * 0.5, y_off, 24 * s, gold, align='CENTER')
                y_off -= 34 * s
            pulse = 0.65 + 0.35 * math.sin(session.time * 5.5)
            if session.autopilot:
                msg = "Autopilot restarting..."
            else:
                msg = "Press SPACE or R to Play Again"
            _draw_text(sans, msg, w * 0.5, y_off, 21 * s, (1.0, 0.95, 0.80, pulse), align='CENTER')
    except Exception:
        # Never let HUD drawing spam/crash Blender
        pass


# -----------------------------------------------------------------------------
# Modal play operator
# -----------------------------------------------------------------------------
class DINO_OT_play(bpy.types.Operator):
    bl_idname = "dino.play"
    bl_label = "Play Dino 3D (Live)"
    bl_description = "Start live playable Chrome Dino 3D in fullscreen (F11 toggles fullscreen, ESC quits to Blender)"

    @classmethod
    def poll(cls, context):
        return True

    def invoke(self, context, event):
        global SESSION
        # Initialize per-session instance state here (never in Operator.__init__, whose
        # temporary wrapper in Blender 4.5 has no bound self.properties).
        self._timer = None
        self._handler = None
        self._saved_anim = None
        self._saved_vp = None
        self._last_time = 0.0
        self._acc = 0.0
        self._keys_held = set()
        self._area = None
        self._window = None
        self.session = None
        self._fs_enabled = False
        self._fs_win_active = False
        self._fs_area_active = False
        self._fs_pending_area = False
        self._fs_not_before = 0.0
        self._fs_deadline = 0.0
        self._fs_win = None
        self._fs_orig_screen = None
        self._fs_orig_screen_ptr = 0
        self._fs_saved_space = None

        if SESSION is not None:
            self.report({'WARNING'}, "Dino 3D game is already running in this window (ESC to quit).")
            return {'CANCELLED'}

        scene = context.scene
        # If scene hasn't got our characters (e.g. empty startup), build it
        if bpy.data.objects.get("Dino_Root") is None or bpy.data.collections.get("DINO_TEMPLATES") is None:
            models.build_all_scene(getattr(scene, "dino_skin", "EMERALD"), getattr(scene, "dino_difficulty", "NORMAL"))

        # Stop timeline playback so it doesn't fight live sim
        try:
            screen = context.window.screen if context.window else context.screen
            if screen and screen.is_animation_playing:
                with context.temp_override(screen=screen, window=context.window):
                    bpy.ops.screen.animation_cancel(restore_frame=False)
        except Exception:
            pass

        self._area = context.area if context.area and context.area.type == 'VIEW_3D' else next(
            (a for a in context.screen.areas if a.type == 'VIEW_3D'), None
        )
        self._window = context.window

        # Configure viewport for crisp game visuals (remember original chrome to restore on ESC)
        if self._area is not None:
            sp = self._area.spaces.active
            self._saved_vp = sp.region_3d.view_perspective
            self._fs_saved_space = {}
            for key, getter in (
                ("header", lambda: sp.show_region_header),
                ("tool_header", lambda: getattr(sp, "show_region_tool_header", True)),
                ("ui", lambda: sp.show_region_ui),
                ("toolbar", lambda: sp.show_region_toolbar),
                ("hud", lambda: getattr(sp, "show_region_hud", True)),
                ("asset_shelf", lambda: getattr(sp, "show_region_asset_shelf", False)),
                ("gizmo", lambda: sp.show_gizmo),
                ("overlays", lambda: sp.overlay.show_overlays),
            ):
                try:
                    self._fs_saved_space[key] = bool(getter())
                except Exception:
                    pass
            try:
                sp.shading.type = 'MATERIAL'
                if hasattr(sp.shading, "use_scene_lights"):
                    sp.shading.use_scene_lights = True
                if hasattr(sp.shading, "use_scene_world"):
                    sp.shading.use_scene_world = True
            except Exception:
                pass
            try:
                sp.region_3d.view_perspective = 'CAMERA'
                sp.region_3d.view_camera_offset = (0.0, 0.0)
                sp.region_3d.view_camera_zoom = 0.0
            except Exception:
                pass
            cam = scene.camera
            self._saved_passepartout = cam.data.show_passepartout if cam and cam.data else None
            if cam and cam.data:
                cam.data.show_passepartout = False
            try:
                sp.show_region_ui = False
            except Exception:
                pass

        # Mute all baked keyframes while live-playing
        self._saved_anim = mute_all_animation(scene)
        hud_col = bpy.data.collections.get("DINO_HUD_3D")
        self._saved_hud_hide = hud_col.hide_viewport if hud_col is not None else None
        if hud_col is not None:
            hud_col.hide_viewport = True

        diff = getattr(scene, "dino_difficulty", "NORMAL")
        self.session = GameSession(scene, difficulty=diff)
        self.session.autopilot = False
        self.session.sim.start_run()
        # Start in RUNNING state right away (instant fun) — press P for READY style pause
        self.session.sim.state = "RUNNING"
        self.session.apply(0.0, play_audio=True)

        SESSION = self.session
        SESSION._operator = self

        self._last_time = time.perf_counter()
        self._acc = 0.0

        wm = context.window_manager
        self._timer = wm.event_timer_add(1.0 / 60.0, window=self._window or context.window)
        self._handler = bpy.types.SpaceView3D.draw_handler_add(
            _draw_hud_handler, (self.session,), 'WINDOW', 'POST_PIXEL'
        )
        wm.modal_handler_add(self)
        if self._area is not None:
            self._area.tag_redraw()

        # Enter true fullscreen by default (covers title bar & taskbar, hides all Blender UI).
        # Area maximize runs on the next TIMER tick once the OS window resize settles.
        try:
            self._fs_win = self._window or context.window
            scr = self._fs_win.screen if self._fs_win is not None else context.screen
            self._fs_orig_screen = scr
            self._fs_orig_screen_ptr = scr.as_pointer() if scr is not None else 0
            if bool(getattr(scene, "dino_fullscreen", True)):
                self.enter_fullscreen(context)
        except Exception:
            traceback.print_exc()
        return {'RUNNING_MODAL'}

    # --- True fullscreen management (OS window fullscreen + maximized clean area) ---
    def _fs_window(self):
        win = getattr(self, "_fs_win", None) or getattr(self, "_window", None)
        if win is None:
            try:
                wins = bpy.context.window_manager.windows
                win = wins[0] if wins else None
            except Exception:
                win = None
        return win

    def _fs_in_area_full(self):
        win = self._fs_window()
        orig_ptr = getattr(self, "_fs_orig_screen_ptr", 0)
        if win is None or win.screen is None or not orig_ptr:
            return False
        try:
            return win.screen.as_pointer() != orig_ptr
        except Exception:
            return False

    def _fs_clean_visible_space(self):
        win = self._fs_window()
        if win is None or win.screen is None:
            return
        for a in win.screen.areas:
            if a.type != 'VIEW_3D':
                continue
            sp = a.spaces.active
            for attr, val in (
                ("show_region_header", False),
                ("show_region_tool_header", False),
                ("show_region_ui", False),
                ("show_region_toolbar", False),
                ("show_region_hud", False),
                ("show_region_asset_shelf", False),
                ("show_gizmo", False),
            ):
                try:
                    if hasattr(sp, attr):
                        setattr(sp, attr, val)
                except Exception:
                    pass
            try:
                sp.overlay.show_overlays = False
                if sp.region_3d is not None and sp.region_3d.view_perspective != 'CAMERA':
                    sp.region_3d.view_perspective = 'CAMERA'
            except Exception:
                pass
            a.tag_redraw()
            for r in a.regions:
                try:
                    r.tag_redraw()
                except Exception:
                    pass

    def _fs_enter_window_full(self, context):
        if getattr(self, "_fs_win_active", False):
            return True
        win = self._fs_window()
        if win is None:
            return False
        ov = {"window": win}
        if win.screen is not None:
            a = next((x for x in win.screen.areas if x.type == 'VIEW_3D'), None)
            if a is not None:
                ov["area"] = a
        with context.temp_override(**ov):
            r = bpy.ops.wm.window_fullscreen_toggle()
        if r and 'FINISHED' in r:
            self._fs_win_active = True
            return True
        return False

    def _fs_exit_window_full(self, context):
        if not getattr(self, "_fs_win_active", False):
            return True
        win = self._fs_window()
        self._fs_win_active = False
        if win is None:
            return False
        try:
            with context.temp_override(window=win):
                bpy.ops.wm.window_fullscreen_toggle()
        except Exception:
            traceback.print_exc()
        return True

    def _fs_enter_area_full(self, context):
        if self._fs_in_area_full():
            self._fs_area_active = True
            self._fs_pending_area = False
            self._fs_clean_visible_space()
            return True
        win = self._fs_window()
        if win is None or win.screen is None:
            return False
        scr = win.screen
        orig_area = getattr(self, "_area", None)
        area = None
        if orig_area is not None:
            area = next((a for a in scr.areas if a.type == 'VIEW_3D' and a.as_pointer() == orig_area.as_pointer()), None)
        if area is None:
            area = next((a for a in scr.areas if a.type == 'VIEW_3D'), None)
        if area is None:
            return False
        reg = next((r for r in area.regions if r.type == 'WINDOW'), None)
        ov = {"window": win, "screen": scr, "area": area}
        if reg is not None:
            ov["region"] = reg
        try:
            with context.temp_override(**ov):
                if bpy.ops.screen.screen_full_area.poll():
                    bpy.ops.screen.screen_full_area(use_hide_panels=True)
        except Exception:
            traceback.print_exc()
        ok = self._fs_in_area_full()
        self._fs_area_active = ok
        self._fs_pending_area = not ok
        if ok:
            self._fs_clean_visible_space()
        return ok

    def _fs_exit_area_full(self, context):
        if not self._fs_in_area_full():
            self._fs_area_active = False
            return True
        win = self._fs_window()
        if win is None or win.screen is None:
            self._fs_area_active = False
            return False
        scr = win.screen
        cur_area = next((a for a in scr.areas if a.type == 'VIEW_3D'), None)
        if cur_area is None:
            self._fs_area_active = False
            return False
        reg = next((r for r in cur_area.regions if r.type == 'WINDOW'), None)
        # Blender requires use_hide_panels=True on exit as well when entered with True
        # (otherwise screen_maximize_area_exec checks for SCREENMAXIMIZED and CANCELs).
        attempts = []
        ov1 = {"window": win, "screen": scr, "area": cur_area}
        if reg is not None:
            ov1["region"] = reg
        attempts.append((ov1, 'EXEC_DEFAULT'))
        attempts.append(({"window": win, "area": cur_area}, 'EXEC_DEFAULT'))
        attempts.append((ov1, 'INVOKE_DEFAULT'))
        for ov, mode in attempts:
            if not self._fs_in_area_full():
                break
            try:
                with context.temp_override(**ov):
                    if bpy.ops.screen.screen_full_area.poll():
                        bpy.ops.screen.screen_full_area(mode, use_hide_panels=True)
            except Exception:
                pass
        ok = not self._fs_in_area_full()
        self._fs_area_active = not ok
        return ok

    def _fs_restore_space_props(self):
        area = getattr(self, "_area", None)
        saved = getattr(self, "_fs_saved_space", None)
        if area is None or not saved:
            return
        try:
            sp = area.spaces.active
            for key, attr in (
                ("header", "show_region_header"),
                ("tool_header", "show_region_tool_header"),
                ("ui", "show_region_ui"),
                ("toolbar", "show_region_toolbar"),
                ("hud", "show_region_hud"),
                ("asset_shelf", "show_region_asset_shelf"),
                ("gizmo", "show_gizmo"),
            ):
                if key in saved and hasattr(sp, attr):
                    try:
                        setattr(sp, attr, saved[key])
                    except Exception:
                        pass
            if "overlays" in saved:
                sp.overlay.show_overlays = saved["overlays"]
        except Exception:
            pass
        try:
            area.tag_redraw()
        except Exception:
            pass

    def enter_fullscreen(self, context):
        self._fs_enabled = True
        self._fs_enter_window_full(context)
        self._fs_pending_area = True
        now = time.perf_counter()
        self._fs_not_before = now + 0.03
        self._fs_deadline = now + 2.5

    def exit_fullscreen(self, context):
        self._fs_enabled = False
        self._fs_pending_area = False
        self._fs_exit_area_full(context)
        self._fs_exit_window_full(context)
        self._fs_restore_space_props()
        win = self._fs_window()
        if win is not None and win.screen is not None:
            for a in win.screen.areas:
                try:
                    a.tag_redraw()
                except Exception:
                    pass

    def toggle_fullscreen(self, context):
        currently_full = bool(getattr(self, "_fs_win_active", False)) or self._fs_in_area_full()
        if currently_full:
            self.exit_fullscreen(context)
            want = False
        else:
            self.enter_fullscreen(context)
            want = True
        try:
            if hasattr(context.scene, "dino_fullscreen"):
                context.scene.dino_fullscreen = want
        except Exception:
            pass

    def _fs_cleanup(self, context):
        self._fs_enabled = False
        self._fs_pending_area = False
        try:
            self._fs_exit_area_full(context)
        except Exception:
            traceback.print_exc()
        try:
            self._fs_exit_window_full(context)
        except Exception:
            traceback.print_exc()
        try:
            self._fs_restore_space_props()
        except Exception:
            pass

    def _finish(self, context):
        global SESSION
        self._fs_cleanup(context)
        try:
            timer = getattr(self, "_timer", None)
            if timer is not None:
                context.window_manager.event_timer_remove(timer)
            self._timer = None
        except Exception:
            pass
        try:
            handler = getattr(self, "_handler", None)
            if handler is not None:
                bpy.types.SpaceView3D.draw_handler_remove(handler, 'WINDOW')
            self._handler = None
        except Exception:
            pass
        try:
            sess = getattr(self, "session", None)
            if sess is not None:
                hi = sess.sim.hi_score
                save_hi_score(hi)
                sess.clear_obstacles()
        except Exception:
            pass
        saved_anim = getattr(self, "_saved_anim", None)
        if saved_anim is not None:
            try:
                restore_all_animation(saved_anim, context.scene)
            except Exception:
                pass
            self._saved_anim = None
        hud_col = bpy.data.collections.get("DINO_HUD_3D")
        if hud_col is not None and getattr(self, "_saved_hud_hide", None) is not None:
            try:
                hud_col.hide_viewport = self._saved_hud_hide
            except Exception:
                pass
            self._saved_hud_hide = None
        cam = context.scene.camera if context and context.scene else None
        if cam and cam.data and getattr(self, "_saved_passepartout", None) is not None:
            try:
                cam.data.show_passepartout = self._saved_passepartout
            except Exception:
                pass
            self._saved_passepartout = None
        area = getattr(self, "_area", None)
        saved_vp = getattr(self, "_saved_vp", None)
        if area is not None and saved_vp is not None:
            try:
                area.spaces.active.region_3d.view_perspective = saved_vp
            except Exception:
                pass
            area.tag_redraw()
        win = self._fs_window()
        if win is not None and win.screen is not None:
            for a in win.screen.areas:
                try:
                    a.tag_redraw()
                except Exception:
                    pass
        self.session = None
        SESSION = None

    def cancel(self, context):
        self._finish(context)

    def modal(self, context, event):
        try:
            if event is None or getattr(event, "type", "NONE") == 'NONE':
                return {'RUNNING_MODAL'}
            if getattr(self, "session", None) is None:
                return {'CANCELLED'}
            sim = self.session.sim

            if event.type == 'WINDOW_DEACTIVATE':
                sim.paused = True
                self._keys_held.clear()
                sim.jump_held = False
                sim.duck_held = False
                sim.ducking = False
                self.session.apply(0.0)
                return {'RUNNING_MODAL'}

            if event.type == 'ESC' and event.value == 'PRESS':
                self._finish(context)
                return {'CANCELLED'}

            if event.type == 'TIMER':
                now = time.perf_counter()
                dt = min(0.1, max(0.0, now - self._last_time))
                self._last_time = now
                self._acc += dt
                max_steps = 14
                steps = 0
                while self._acc >= STEP_DT and steps < max_steps:
                    self._acc -= STEP_DT
                    steps += 1
                    if self.session.autopilot:
                        step_autopilot(sim, self.session.__dict__.setdefault("_ai_mem", {}), STEP_DT)
                        # Attract-mode convenience: auto restart after crash in autopilot
                        if sim.state == "DEAD" and sim.death_timer > 1.4:
                            self.session.restart()
                            self.session.autopilot = True
                    else:
                        sim.step(STEP_DT)
                if steps >= max_steps:
                    self._acc = 0.0
                self.session.apply(dt, play_audio=True)
                # Deferred area-maximize entry (after OS window fullscreen settles)
                if getattr(self, "_fs_pending_area", False):
                    t_now = time.perf_counter()
                    if t_now >= getattr(self, "_fs_not_before", 0.0):
                        if self._fs_enter_area_full(context):
                            self._fs_pending_area = False
                        elif t_now > getattr(self, "_fs_deadline", 0.0):
                            self._fs_pending_area = False
                # Redraw the actually visible viewport (area swaps screens in fullscreen)
                win = self._fs_window()
                if win is not None and win.screen is not None:
                    for a in win.screen.areas:
                        if a.type == 'VIEW_3D':
                            a.tag_redraw()
                elif self._area is not None:
                    self._area.tag_redraw()
                return {'RUNNING_MODAL'}

            if event.type in ('MOUSEMOVE', 'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE',
                              'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE',
                              'TRACKPADPAN', 'TRACKPADZOOM', 'NDOF_MOTION', 'INBETWEEN_MOUSEMOVE'):
                return {'RUNNING_MODAL', 'PASS_THROUGH'}

            # Keyboard presses & releases
            et = event.type
            if event.value == 'PRESS':
                if et in JUMP_KEYS:
                    self.session.autopilot = False
                    fresh = not any(k in self._keys_held for k in JUMP_KEYS)
                    self._keys_held.add(et)
                    if sim.state == "DEAD" or sim.paused:
                        if sim.state == "DEAD" and sim.death_timer > 0.35:
                            self.session.restart()
                        elif sim.paused:
                            sim.paused = False
                    else:
                        if fresh:
                            sim.press_jump()
                        sim.jump_held = True
                    return {'RUNNING_MODAL'}

                if et in DUCK_KEYS:
                    self.session.autopilot = False
                    self._keys_held.add(et)
                    sim.press_duck()
                    return {'RUNNING_MODAL'}

                if et not in self._keys_held:
                    self._keys_held.add(et)
                    if et == 'C':
                        sim.cycle_camera()
                    elif et == 'N':
                        sim.cycle_day_mode()
                    elif et == 'P':
                        sim.toggle_pause()
                    elif et == 'TAB':
                        self.session.autopilot = not self.session.autopilot
                        if self.session.autopilot and sim.state != "RUNNING":
                            self.session.restart()
                    elif et == 'M':
                        sim.muted = not sim.muted
                    elif et in ('F11', 'F'):
                        self.toggle_fullscreen(context)
                    elif et == 'R':
                        self.session.restart()
                    elif et in ('ONE', 'NUMPAD_1', 'TWO', 'NUMPAD_2', 'THREE', 'NUMPAD_3'):
                        mapping = {'ONE': "CHILL", 'NUMPAD_1': "CHILL",
                                   'TWO': "NORMAL", 'NUMPAD_2': "NORMAL",
                                   'THREE': "TURBO", 'NUMPAD_3': "TURBO"}
                        self.session.restart(mapping[et])
                        try:
                            context.scene.dino_difficulty = mapping[et]
                        except Exception:
                            pass
                return {'RUNNING_MODAL'}

            if event.value == 'RELEASE':
                self._keys_held.discard(et)
                if et in JUMP_KEYS and not any(k in self._keys_held for k in JUMP_KEYS):
                    sim.release_jump()
                    return {'RUNNING_MODAL'}
                if et in DUCK_KEYS and not any(k in self._keys_held for k in DUCK_KEYS):
                    sim.release_duck()
                    return {'RUNNING_MODAL'}

            # Keep modal alive while letting mouse navigation pass through harmlessly.
            # (Bare PASS_THROUGH on the initial synthetic event cancels modal registration!)
            return {'RUNNING_MODAL', 'PASS_THROUGH'}
        except Exception:
            traceback.print_exc()
            self._finish(context)
            return {'CANCELLED'}


def start_game_in_viewport(context):
    """Invoke dino.play with a valid VIEW_3D override (safe from buttons & timers)."""
    win = context.window or (context.window_manager.windows[0] if context.window_manager.windows else None)
    if win is None:
        return {'CANCELLED'}
    area = None
    if context.area is not None and context.area.type == 'VIEW_3D':
        area = context.area
    else:
        for a in win.screen.areas:
            if a.type == 'VIEW_3D':
                area = a
                break
    if area is None:
        return {'CANCELLED'}
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    with context.temp_override(window=win, screen=win.screen, area=area, region=region):
        return bpy.ops.dino.play('INVOKE_DEFAULT')


def register():
    bpy.utils.register_class(DINO_OT_play)


def unregister():
    bpy.utils.unregister_class(DINO_OT_play)
