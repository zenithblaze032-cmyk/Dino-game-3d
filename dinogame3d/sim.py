"""Pure-Python game simulation & MPC autopilot (no Blender imports -> easy to test).

The same simulation drives:
  * the live playable modal operator,
  * the autopilot that bakes the showcase animation into the .blend file,
  * automated headless balance / fairness tests.
"""

import math
import random

from .config import (
    DINO_X, SPAWN_X, DESPAWN_X, TRACK_Y,
    GRAVITY_HOLD, GRAVITY_RELEASE, GRAVITY_FALL, GRAVITY_FAST_FALL,
    JUMP_VEL, FAST_FALL_KICK, JUMP_BUFFER_TIME,
    STAND_BOXES, DUCK_BOXES, DIFFICULTY, OBSTACLE_TYPES,
    CAMERA_MODES, CAMERA_MODES_CYCLE_DAY,
    lerp, clamp,
)


def dino_boxes(ducking):
    return DUCK_BOXES if ducking else STAND_BOXES


def boxes_overlap(ax0, ax1, az0, az1, bx0, bx1, bz0, bz1):
    return ax0 < bx1 and ax1 > bx0 and az0 < bz1 and az1 > bz0


class SimState:
    """Serializable game state (obstacles hold plain data only)."""

    def __init__(self, difficulty="NORMAL", hi_score=0, seed=None):
        self.rng = random.Random(seed)
        self.difficulty = difficulty
        self.base_speed, self.max_speed, self.score_mult = DIFFICULTY.get(
            difficulty, DIFFICULTY["NORMAL"]
        )
        self.hi_score = int(hi_score)
        self.camera_mode = "SIDE"
        self.day_mode = "AUTO"          # AUTO / DAY / NIGHT
        self.day_phase = 0.12           # 0=day, 0.5=night; advances slowly in AUTO
        self.night_w = 0.0              # smoothed 0..1 night blend
        self.muted = False
        self.reset(to_ready=True)

    def reset(self, to_ready=True):
        self.state = "READY" if to_ready else "RUNNING"
        self.paused = False
        self.score = 0.0
        self.distance = 0.0
        self.speed = self.base_speed
        self.dino_z = 0.0
        self.dino_vz = 0.0
        self.on_ground = True
        self.ducking = False
        self.jump_held = False
        self.duck_held = False
        self.jump_buffer = 0.0
        self.run_time = 0.0
        self.anim_phase = 0.0
        self.death_timer = 0.0
        self.death_vz = 0.0
        self.death_z = 0.0
        self.shake = 0.0
        self.milestone_flash = 0.0
        self.near_miss_flash = 0.0
        self.next_milestone = 100
        self.new_best = False
        self.land_impact = 0.0
        self.obstacles = []
        self._next_oid = 1
        self.sfx_events = []             # drained each frame by the host
        self.fx_events = []              # ('dust', x, y, z, count) / ('crash', ...) / ('land', ...)
        self._dust_accum = 0.0
        self._seed_initial_scenery_obstacle()

    def _seed_initial_scenery_obstacle(self):
        # First run starts with a welcoming single cactus a comfortable way ahead.
        self.spawn_obstacle("s1", x=DINO_X + 30.0)

    # ------------------------------------------------------------------
    def press_jump(self):
        if self.paused:
            return
        if self.state == "READY":
            self.start_run()
            self.jump_buffer = JUMP_BUFFER_TIME
            return
        if self.state == "DEAD":
            if self.death_timer > 0.35:
                self.start_run()
            return
        self.jump_held = True
        self.jump_buffer = JUMP_BUFFER_TIME
        self._try_consume_jump()

    def release_jump(self):
        self.jump_held = False

    def press_duck(self):
        self.duck_held = True
        if self.state == "RUNNING" and not self.paused:
            if self.on_ground:
                if not self.ducking:
                    self.sfx_events.append("duck")
                self.ducking = True
            else:
                self.dino_vz = min(self.dino_vz, -FAST_FALL_KICK)

    def release_duck(self):
        self.duck_held = False
        if not self.duck_held and self.on_ground:
            self.ducking = False

    def start_run(self):
        hi = self.hi_score
        rng = self.rng
        self.reset(to_ready=False)
        self.hi_score = hi
        self.rng = rng
        self.sfx_events.append("start")

    def toggle_pause(self):
        if self.state == "RUNNING":
            self.paused = not self.paused
            self.sfx_events.append("ui")

    def cycle_camera(self):
        idx = (CAMERA_MODES.index(self.camera_mode) + 1) % len(CAMERA_MODES)
        self.camera_mode = CAMERA_MODES[idx]
        self.sfx_events.append("ui")

    def cycle_day_mode(self):
        idx = (CAMERA_MODES_CYCLE_DAY.index(self.day_mode) + 1) % len(CAMERA_MODES_CYCLE_DAY)
        self.day_mode = CAMERA_MODES_CYCLE_DAY[idx]
        self.sfx_events.append("ui")

    def _try_consume_jump(self):
        if self.jump_buffer > 0.0 and self.on_ground and self.state == "RUNNING":
            self.dino_vz = JUMP_VEL
            self.on_ground = False
            self.ducking = False
            self.jump_buffer = 0.0
            self.sfx_events.append("jump")
            self.fx_events.append(("jump_dust", DINO_X - 0.3, TRACK_Y, 0.05, 5))

    # ------------------------------------------------------------------
    def spawn_obstacle(self, kind, x=SPAWN_X):
        spec = OBSTACLE_TYPES[kind]
        obs = {
            "id": self._next_oid,
            "kind": kind,
            "x": float(x),
            "z": float(spec["z"]),
            "is_bird": spec["is_bird"],
            "boxes": spec["boxes"],
            "span": spec["span"],
            "flap_phase": self.rng.uniform(0.0, math.tau),
            "scale": 1.0,
        }
        self._next_oid += 1
        self.obstacles.append(obs)
        return obs

    def _maybe_spawn(self):
        rightmost_edge = None
        for obs in self.obstacles:
            edge = obs["x"] + obs["span"][1]
            if rightmost_edge is None or edge > rightmost_edge:
                rightmost_edge = edge
        if rightmost_edge is not None and rightmost_edge > SPAWN_X + 5.0:
            return

        # Choose kind from unlocked pool
        sc = self.score
        pool = []
        weights = []
        for kind, spec in OBSTACLE_TYPES.items():
            if sc < spec["min_score"]:
                continue
            w = float(spec["weight"])
            if spec["is_bird"]:
                # Ramp bird frequency gently once unlocked
                unlock_span = max(120.0, spec["min_score"] * 0.8 + 150.0)
                ramp = clamp((sc - spec["min_score"]) / unlock_span + 0.45, 0.35, 1.0)
                w *= ramp
            pool.append(kind)
            weights.append(w)
        kind = self.rng.choices(pool, weights=weights, k=1)[0]
        spec = OBSTACLE_TYPES[kind]

        # Guaranteed-fair horizontal separation from previous obstacle's right edge.
        # Full-hold jump airtime is ~0.56s; min time gap of 0.80s guarantees landing first.
        min_gap = max(11.5, self.speed * 0.80) + self.rng.uniform(0.0, max(3.0, self.speed * 0.38))
        if kind in ("mix3", "l3"):
            min_gap += 1.8
        threshold = SPAWN_X + spec["span"][0] - min_gap
        if rightmost_edge is None or rightmost_edge <= threshold:
            self.spawn_obstacle(kind, SPAWN_X + self.rng.uniform(0.0, 1.5))

    # ------------------------------------------------------------------
    def step(self, dt):
        """Advance simulation by dt seconds. Returns True if a crash happened this step."""
        if self.paused:
            return False

        self._update_day_night(dt)

        if self.state == "READY":
            self.run_time += dt
            self.anim_phase += dt * 6.0
            return False

        if self.state == "DEAD":
            self.death_timer += dt
            self.shake = max(0.0, self.shake - dt * 1.8)
            if self.death_z > 0.0 or self.death_vz > 0.0:
                self.death_vz -= GRAVITY_FALL * dt
                self.death_z += self.death_vz * dt
                if self.death_z <= 0.0:
                    self.death_z = 0.0
                    self.death_vz = 0.0
                    self.land_impact = 0.5
                    self.fx_events.append(("land", DINO_X, 0.0, 0.05, 10))
            return False

        # RUNNING -------------------------------------------------------
        self.run_time += dt
        self.speed = min(self.max_speed, self.base_speed + self.score * 0.011)
        self.distance += self.speed * dt
        self.score += self.speed * dt * 1.05 * self.score_mult
        self.anim_phase += dt * (10.0 + self.speed * 0.85)
        self.milestone_flash = max(0.0, self.milestone_flash - dt)
        self.near_miss_flash = max(0.0, self.near_miss_flash - dt)

        if self.score >= self.next_milestone:
            self.score = max(self.score, float(self.next_milestone))
            self.next_milestone += 100
            self.milestone_flash = 1.2
            self.sfx_events.append("milestone")

        if self.score > self.hi_score:
            self.hi_score = int(self.score)
            self.new_best = True

        # Jump buffer & duck state
        self.jump_buffer = max(0.0, self.jump_buffer - dt)
        if self.on_ground:
            self.ducking = self.duck_held
        self._try_consume_jump()

        # Vertical physics
        if not self.on_ground:
            if self.duck_held and self.dino_vz < 4.0:
                g = GRAVITY_FAST_FALL
            elif self.dino_vz > 0.0:
                g = GRAVITY_HOLD if self.jump_held else GRAVITY_RELEASE
            else:
                g = GRAVITY_FALL
            self.dino_vz -= g * dt
            self.dino_z += self.dino_vz * dt
            if self.dino_z <= 0.0:
                impact = min(1.0, abs(self.dino_vz) / 32.0)
                self.dino_z = 0.0
                self.dino_vz = 0.0
                self.on_ground = True
                self.ducking = self.duck_held
                self.land_impact = impact
                self.fx_events.append(("land", DINO_X, 0.0, 0.05, int(4 + impact * 8)))
                self.sfx_events.append("land")
                # Buffered jump fires immediately on touchdown
                self._try_consume_jump()

        # Running dust trail
        if self.on_ground:
            self._dust_accum += dt * (14.0 + self.speed * 0.9)
            while self._dust_accum >= 1.0:
                self._dust_accum -= 1.0
                self.fx_events.append(("dust", DINO_X - 0.9, self.rng.uniform(-0.5, 0.5), 0.08, 1))

        # Obstacles
        move = self.speed * dt
        for obs in self.obstacles:
            obs["x"] -= move
            if obs["is_bird"]:
                obs["flap_phase"] += dt * 16.0

        self._maybe_spawn()

        # Collision check (forgiving AABBs)
        boxes = dino_boxes(self.ducking)
        dz = self.dino_z
        crashed = False
        for obs in self.obstacles:
            ox = obs["x"]
            oz = obs["z"]
            # Broad phase
            if ox + obs["span"][1] < DINO_X - 3.5 or ox + obs["span"][0] > DINO_X + 3.5:
                continue
            for ax0, ax1, az0, az1 in boxes:
                hit = False
                for bx0, bx1, bz0, bz1 in obs["boxes"]:
                    if boxes_overlap(
                        DINO_X + ax0, DINO_X + ax1, dz + az0, dz + az1,
                        ox + bx0, ox + bx1, oz + bz0, oz + bz1,
                    ):
                        hit = True
                        break
                if hit:
                    crashed = True
                    break
            if crashed:
                break

        # Remove off-screen obstacles (also safe for death freeze)
        self.obstacles = [o for o in self.obstacles if o["x"] + o["span"][1] > DESPAWN_X]

        if crashed:
            self.state = "DEAD"
            self.death_timer = 0.0
            self.ducking = False
            self.duck_held = False
            self.jump_held = False
            self.death_z = self.dino_z
            self.death_vz = 11.0 if self.dino_z < 0.5 else 6.0
            self.shake = 1.0
            self.land_impact = 1.0
            self.sfx_events.append("crash")
            self.fx_events.append(("crash", DINO_X + 0.8, 0.0, self.dino_z + 1.4, 18))
            if self.new_best and self.hi_score > 0:
                pass
            return True

        return False

    def _update_day_night(self, dt):
        if self.day_mode == "DAY":
            target = 0.0
        elif self.day_mode == "NIGHT":
            target = 1.0
        else:
            # Auto cycle: ~75s full day -> dusk -> night -> dawn loop
            self.day_phase = (self.day_phase + dt / 75.0) % 1.0
            # Smooth periodic curve: day most of the cycle, night around phase 0.5
            target = clamp((math.cos(math.tau * (self.day_phase - 0.5)) + 0.25) / 1.25, 0.0, 1.0)
            target = target * target * (3.0 - 2.0 * target)
        rate = 1.0 - math.exp(-dt * 0.55)
        self.night_w += (target - self.night_w) * rate

    # ------------------------------------------------------------------
    def clone_light(self):
        """Fast pure-data clone for AI lookahead rollouts (no lists shared)."""
        s = SimState.__new__(SimState)
        s.rng = random.Random(0)
        s.difficulty = self.difficulty
        s.base_speed, s.max_speed, s.score_mult = self.base_speed, self.max_speed, self.score_mult
        s.hi_score = self.hi_score
        s.camera_mode = self.camera_mode
        s.day_mode = self.day_mode
        s.day_phase = self.day_phase
        s.night_w = self.night_w
        s.muted = True
        s.state = self.state
        s.paused = self.paused
        s.score = self.score
        s.distance = self.distance
        s.speed = self.speed
        s.dino_z = self.dino_z
        s.dino_vz = self.dino_vz
        s.on_ground = self.on_ground
        s.ducking = self.ducking
        s.jump_held = self.jump_held
        s.duck_held = self.duck_held
        s.jump_buffer = self.jump_buffer
        s.run_time = self.run_time
        s.anim_phase = self.anim_phase
        s.death_timer = self.death_timer
        s.death_vz = self.death_vz
        s.death_z = self.death_z
        s.shake = 0.0
        s.milestone_flash = 0.0
        s.next_milestone = self.next_milestone
        s.new_best = False
        s.land_impact = 0.0
        s.obstacles = [
            {
                "id": o["id"], "kind": o["kind"], "x": o["x"], "z": o["z"],
                "is_bird": o["is_bird"], "boxes": o["boxes"], "span": o["span"],
                "flap_phase": o["flap_phase"], "scale": 1.0,
            }
            for o in self.obstacles
        ]
        s._next_oid = self._next_oid
        s.sfx_events = []
        s.fx_events = []
        s._dust_accum = 0.0
        return s


# -----------------------------------------------------------------------------
# Model-Predictive-Control Autopilot (for demo animation + balance verification)
# -----------------------------------------------------------------------------
# Pre-unpacked stand/duck bounds relative to DINO_X and feet_z for tight loops:
# (stand_x0a, stand_x1a, stand_z0a, stand_z1a, stand_x0b, stand_x1b, stand_z0b, stand_z1b)
_SA = (STAND_BOXES[0][0], STAND_BOXES[0][1], STAND_BOXES[0][2], STAND_BOXES[0][3],
       STAND_BOXES[1][0], STAND_BOXES[1][1], STAND_BOXES[1][2], STAND_BOXES[1][3])
_DA = (DUCK_BOXES[0][0], DUCK_BOXES[0][1], DUCK_BOXES[0][2], DUCK_BOXES[0][3],
       DUCK_BOXES[1][0], DUCK_BOXES[1][1], DUCK_BOXES[1][2], DUCK_BOXES[1][3])


def _fast_rollout(z0, vz0, on_ground0, ducking0, speed, flat_boxes, mode,
                  param=0.0, delay=0.0, horizon=0.98, step_dt=1.0 / 60.0, bird_windows=()):
    """Fast ballistic rollout with flat AABB lists and local scalars.

    flat_boxes: list of (xmin_at_t0_rel_dino, xmax_at_t0_rel_dino, zmin_abs, zmax_abs).
    At rollout time t_next, world box X bounds shift by -speed * t_next relative to
    DINO_X. Step_dt = 1/60s gives max horizontal step ~0.7u << smallest overlap window
    (1.87u) and max vertical step ~0.75u << smallest overlap band (3.4u), so tunneling
    is mathematically impossible while matching the 120Hz simulation closely.
    """
    z = z0
    vz = vz0
    on_ground = on_ground0
    ducking = ducking0
    n_steps = int(horizon / step_dt)
    jumped = False
    is_duck_mode = mode in ("duck", "duck_win")
    ax0, ax1, az0, az1, bx0, bx1, bz0, bz1 = _DA if ducking else _SA

    for i in range(n_steps):
        t = i * step_dt
        if mode in ("jump", "air"):
            jh = (delay <= t < delay + param) if mode == "jump" else (t < param)
            dh = False
            if mode == "jump" and not jumped and on_ground and t >= delay - 1e-9:
                vz = JUMP_VEL
                on_ground = False
                ducking = False
                jumped = True
        elif is_duck_mode:
            jh = False
            if mode == "duck":
                dh = t < param
            else:
                dh = False
                for w0, w1 in bird_windows:
                    if w0 - param <= t < w1 + 0.04:
                        dh = True
                        break
            if not on_ground and dh and vz > -FAST_FALL_KICK:
                vz = -FAST_FALL_KICK
        else:
            jh = False
            dh = False

        if on_ground:
            ducking = dh if is_duck_mode else False
        else:
            if dh and vz < 4.0:
                g = GRAVITY_FAST_FALL
            elif vz > 0.0:
                g = GRAVITY_HOLD if jh else GRAVITY_RELEASE
            else:
                g = GRAVITY_FALL
            vz -= g * step_dt
            z += vz * step_dt
            if z <= 0.0:
                z = 0.0
                vz = 0.0
                on_ground = True
                ducking = dh if is_duck_mode else False

        if mode == "duck_keep":
            ducking = True

        if ducking:
            ax0, ax1, az0, az1, bx0, bx1, bz0, bz1 = _DA
        else:
            ax0, ax1, az0, az1, bx0, bx1, bz0, bz1 = _SA

        dz0a, dz1a = z + az0, z + az1
        dz0b, dz1b = z + bz0, z + bz1
        # Check both 1/120s sub-positions so a 1/60s rollout can never skip the
        # exact mid-step instant where SimState (at 1/120s) would collide.
        for sub in (0.5, 1.0):
            off = -speed * (t + step_dt * sub)
            for fx0, fx1, fz0, fz1 in flat_boxes:
                ox0 = fx0 + off
                ox1 = fx1 + off
                if ox1 > ax0 and ox0 < ax1 and dz0a < fz1 and dz1a > fz0:
                    return t
                if ox1 > bx0 and ox0 < bx1 and dz0b < fz1 and dz1b > fz0:
                    return t
    return horizon


def autopilot_controls(sim):
    """Returns (want_jump_hold, want_duck_hold) computed via short-horizon MPC."""
    if sim.state == "READY":
        return True, False

    reach = sim.speed * 1.05 + 4.0
    flat_boxes = []
    bird_windows = []
    has_near = False
    for o in sim.obstacles:
        x0 = o["x"]
        sl, sr = o["span"]
        if x0 + sr < DINO_X - 2.8:
            continue
        if x0 + sl > DINO_X + reach:
            continue
        has_near = True
        if o.get("is_bird"):
            t_enter = (x0 + sl - (DINO_X + 2.05)) / sim.speed
            t_exit = (x0 + sr - (DINO_X - 0.78)) / sim.speed
            bird_windows.append((t_enter, t_exit))
        oz = o["z"]
        base_x = x0 - DINO_X
        for bx0, bx1, bz0, bz1 in o["boxes"]:
            flat_boxes.append((base_x + bx0, base_x + bx1, oz + bz0, oz + bz1))

    # Fast path: nothing close and not currently ducked -> just run normally
    if not has_near and not sim.ducking and not sim.duck_held:
        return False, False

    horizon = 0.98
    args = (sim.dino_z, sim.dino_vz, sim.on_ground, sim.ducking, sim.speed, flat_boxes)
    candidates = []

    if not sim.on_ground:
        cur_hold = bool(sim.jump_held)
        air_cands = []
        for h in (0.0, 0.10, 0.24):
            surv = _fast_rollout(*args, "air", param=h, horizon=horizon)
            switch_pen = 0.0 if ((h > 0.0) == cur_hold) else 0.025
            air_cands.append((surv, switch_pen, ("air", h)))
        if any(s >= horizon - 1e-6 for s, _, _ in air_cands):
            _, _, tag = max(air_cands, key=lambda it: (it[0] - it[1]))
            val = tag[1]
            return (val > 0.0 if sim.dino_vz > 0.0 else cur_hold), False
        candidates = list(air_cands)
        for dur in (0.35, 0.8):
            surv = _fast_rollout(*args, "duck", param=dur, horizon=horizon)
            candidates.append((surv, 0.04, ("air_duck", dur)))
    else:
        candidates.append((_fast_rollout(*args, "coast", horizon=horizon), 0.0, ("coast", 0.0)))
        for delay in (0.0, 0.05, 0.10, 0.18):
            for hold_j in (0.14, 0.24, 0.34):
                surv = _fast_rollout(*args, "jump", param=hold_j, delay=delay, horizon=horizon)
                pen = (0.010 if delay == 0.0 else 0.015) + (0.035 - 0.025 * hold_j) * 0.2
                candidates.append((surv, pen, ("jump_at", (delay, hold_j))))
        for lead in (0.08, 0.20):
            surv = _fast_rollout(*args, "duck_win", param=lead, horizon=horizon, bird_windows=bird_windows)
            candidates.append((surv, 0.006, ("duck_win", lead)))

    best_score = -1e9
    best_mode = ("coast", 0.0)
    for surv, pen, tag in candidates:
        clean_bonus = 10.0 if surv >= horizon - 1e-6 else 0.0
        sc = surv + clean_bonus - pen
        if sc > best_score + 1e-9:
            best_score = sc
            best_mode = tag

    kind, val = best_mode
    if kind == "jump_at":
        return (val[0] < 1e-6), False
    if kind == "air":
        return (val > 0.0 if sim.dino_vz > 0.0 else sim.jump_held), False
    if kind in ("duck_win", "air_duck"):
        return False, True

    # Coast or delayed jump chosen while grounded: preserve duck under overhead bird
    if sim.ducking or sim.duck_held:
        surv_stand = _fast_rollout(*args, "coast", horizon=0.24)
        if surv_stand < 0.24 - 1e-6:
            surv_keep = _fast_rollout(*args, "duck_keep", horizon=0.24)
            if surv_keep > surv_stand:
                return False, True
    return False, False


def step_autopilot(sim, mem, dt):
    """Advance sim by dt using the MPC autopilot. mem is a small dict kept by host.

    Decisions refresh at 20Hz while physics runs at fixed 120Hz substeps.
    """
    mem["dec_timer"] = mem.get("dec_timer", 0.0) - dt
    if mem["dec_timer"] <= 0.0 or "want_jump" not in mem:
        mem["want_jump"], mem["want_duck"] = autopilot_controls(sim)
        mem["dec_timer"] = 1.0 / 20.0

    want_jump = mem["want_jump"]
    want_duck = mem["want_duck"]

    if want_jump and sim.on_ground and (not mem.get("prev_want_jump", False) or not sim.jump_held):
        sim.press_jump()
    sim.jump_held = bool(want_jump)
    if not want_jump:
        sim.release_jump()
    mem["prev_want_jump"] = bool(want_jump)

    if want_duck and not sim.duck_held:
        sim.press_duck()
    elif not want_duck and sim.duck_held:
        sim.release_duck()
    return sim.step(dt)
