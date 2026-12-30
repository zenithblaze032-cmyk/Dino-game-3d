"""Game balance constants, palettes, and obstacle definitions (pure Python, no bpy)."""

# World layout ---------------------------------------------------------------
DINO_X = -10.0                 # Dino stays at this world X; the desert scrolls past
SPAWN_X = DINO_X + 60.0        # Obstacles spawn far off-screen to the right
DESPAWN_X = DINO_X - 30.0      # Obstacles are removed far off-screen to the left
TRACK_Y = 0.0

# Jump & gravity tuning (units / seconds) -------------------------------------
GRAVITY_HOLD = 100.0           # Holding jump while rising -> higher arc
GRAVITY_RELEASE = 170.0        # Releasing jump early -> snappy short hop
GRAVITY_FALL = 132.0           # Normal fall gravity
GRAVITY_FAST_FALL = 340.0      # Pressing DOWN in mid-air
JUMP_VEL = 30.0                # Initial upward velocity (max jump apex ~4.5 units)
FAST_FALL_KICK = 32.0          # Instant downward speed on air-DOWN
JUMP_BUFFER_TIME = 0.13        # Jump input buffering before landing

# Collision boxes relative to (dino_x, feet_z): (xmin, xmax, zmin, zmax) -------
# Deliberately slightly smaller than the visual silhouette (fair like Chrome Dino).
STAND_BOXES = [
    (-0.52, 0.95, 0.28, 2.28),   # torso + legs
    (0.72, 1.78, 1.78, 2.62),    # head / snout
]
DUCK_BOXES = [
    (-0.62, 1.30, 0.16, 1.52),   # lowered body
    (1.05, 1.92, 0.55, 1.52),    # forward head
]

# Difficulty presets: start_speed, max_speed, score_multiplier ---------------
DIFFICULTY = {
    "CHILL": (12.0, 24.0, 0.85),
    "NORMAL": (14.0, 34.0, 1.0),
    "TURBO": (18.0, 42.0, 1.25),
}

# Dino skins (hex sRGB): main body, dark scutes, belly ------------------------
SKINS = {
    "EMERALD": ("Emerald Dino", "#4FB85A", "#2C7A3B", "#D9F0B2"),
    "CLASSIC": ("Classic Chrome", "#6E757C", "#43484E", "#C9D1D9"),
    "AMBER": ("Amber Raptor", "#F29F3D", "#B85D19", "#FFE6B3"),
    "BERRY": ("Berry Rex", "#B565D8", "#6E3294", "#F3D1FF"),
}

# Cactus template variants: collision pieces relative to each cactus trunk base
CACTUS_VARIANTS = {
    "small": {
        "height": 1.46,
        "boxes": [(-0.23, 0.23, 0.0, 1.42), (-0.38, 0.38, 0.62, 1.0)],
        "span": (-0.40, 0.40),
    },
    "stub": {
        "height": 1.16,
        "boxes": [(-0.25, 0.25, 0.0, 1.12), (-0.40, 0.40, 0.48, 0.86)],
        "span": (-0.42, 0.42),
    },
    "medium": {
        "height": 2.06,
        "boxes": [(-0.27, 0.27, 0.0, 2.0), (-0.50, 0.50, 0.70, 1.48)],
        "span": (-0.52, 0.52),
    },
    "large": {
        "height": 2.62,
        "boxes": [(-0.30, 0.30, 0.0, 2.56), (-0.62, 0.62, 0.78, 1.92)],
        "span": (-0.64, 0.64),
    },
    "flower": {
        "height": 2.38,
        "boxes": [(-0.28, 0.28, 0.0, 2.32), (-0.56, 0.56, 0.75, 1.72)],
        "span": (-0.58, 0.58),
    },
}

# Obstacle archetypes. Ground clusters list (variant, offset_x) pieces.
# Birds list z_center and boxes relative to the bird's body center.
_RAW_OBSTACLES = {
    "s1": {"pieces": [("small", 0.0)], "min_score": 0, "weight": 24},
    "stub1": {"pieces": [("stub", 0.0)], "min_score": 0, "weight": 12},
    "m1": {"pieces": [("medium", 0.0)], "min_score": 0, "weight": 20},
    "l1": {"pieces": [("large", 0.0)], "min_score": 35, "weight": 20},
    "fl1": {"pieces": [("flower", 0.0)], "min_score": 120, "weight": 10},
    "s2": {"pieces": [("small", -0.62), ("stub", 0.58)], "min_score": 55, "weight": 14},
    "m2": {"pieces": [("medium", -0.68), ("medium", 0.68)], "min_score": 140, "weight": 12},
    "l2": {"pieces": [("large", -0.70), ("large", 0.70)], "min_score": 210, "weight": 10},
    "mix3": {
        "pieces": [("medium", -1.25), ("large", 0.0), ("small", 1.25)],
        "min_score": 320, "weight": 8,
    },
    "l3": {
        "pieces": [("large", -1.18), ("large", 0.0), ("large", 1.18)],
        "min_score": 520, "weight": 5,
    },
    "bird_low": {
        "bird": True, "z": 2.12,
        "boxes": [(-0.80, 1.00, -0.80, 0.78)],
        "min_score": 90, "weight": 13, "hint": "JUMP!",
    },
    "bird_mid": {
        "bird": True, "z": 2.95,
        "boxes": [(-0.80, 1.00, -0.86, 0.78)],
        "min_score": 160, "weight": 13, "hint": "DUCK!",
    },
    "bird_high": {
        "bird": True, "z": 4.88,
        "boxes": [(-0.80, 1.00, -0.83, 0.80)],
        "min_score": 240, "weight": 7, "hint": "STAY LOW!",
    },
}


def _build_obstacle_table():
    table = {}
    for kind, raw in _RAW_OBSTACLES.items():
        entry = dict(raw)
        if entry.get("bird"):
            entry["is_bird"] = True
            entry["span"] = (entry["boxes"][0][0], entry["boxes"][0][1])
        else:
            entry["is_bird"] = False
            entry["z"] = 0.0
            boxes = []
            left, right = 1e9, -1e9
            for variant, dx in entry["pieces"]:
                v = CACTUS_VARIANTS[variant]
                for x0, x1, z0, z1 in v["boxes"]:
                    boxes.append((x0 + dx, x1 + dx, z0, z1))
                left = min(left, v["span"][0] + dx)
                right = max(right, v["span"][1] + dx)
            entry["boxes"] = boxes
            entry["span"] = (left, right)
        entry["kind"] = kind
        table[kind] = entry
    return table


OBSTACLE_TYPES = _build_obstacle_table()

# Camera presets -------------------------------------------------------------
CAMERA_MODES = ["SIDE", "THREE_Q", "CHASE"]
CAMERA_LABELS = {
    "SIDE": "Classic Side",
    "THREE_Q": "3D Angle",
    "CHASE": "Chase Cam",
}
CAMERA_MODES_CYCLE_DAY = ["AUTO", "DAY", "NIGHT"]


# Color helpers (pure python) ------------------------------------------------
def srgb_channel_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_srgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def hex_to_linear(h, alpha=1.0):
    r, g, b = hex_to_srgb(h)
    return (srgb_channel_to_linear(r), srgb_channel_to_linear(g), srgb_channel_to_linear(b), alpha)


def lerp(a, b, t):
    return a + (b - a) * t


def lerp_color(c1, c2, t):
    return tuple(lerp(a, b, t) for a, b in zip(c1, c2))


def clamp(v, lo, hi):
    return max(lo, min(hi, v))
