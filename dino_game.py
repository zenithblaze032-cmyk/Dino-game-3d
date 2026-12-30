"""Entry point for Chrome Dino 3D.

Usage inside Blender Scripting workspace:
    Open this file in the Text Editor and press Run Script (Alt+P).

Usage from command line (auto-starts live gameplay):
    blender.exe -M --enable-autoexec DinoRunner3D.blend --python dino_game.py -- --dino-autostart

Fallback when external .py files are absent (moved .blend):
    Reads the embedded 'dinogame3d/*.py' Text datablocks stored inside the .blend.
"""

import sys
import types
from pathlib import Path

import bpy

_DEFAULT_DIR = Path(r"D:\Storage\MISC\DinoGame3D")
_SUBMODULES = ("config", "meshkit", "sfx", "sim", "models", "runtime", "demo", "ui")


def _find_external_root():
    candidates = []
    try:
        if "__file__" in globals() and __file__ and not __file__.startswith("<"):
            candidates.append(Path(__file__).resolve().parent)
    except Exception:
        pass
    try:
        txt = bpy.context.space_data.text if getattr(bpy.context, "space_data", None) else None
        if txt and txt.filepath:
            candidates.append(Path(bpy.path.abspath(txt.filepath)).resolve().parent)
    except Exception:
        pass
    try:
        if bpy.data.filepath:
            candidates.append(Path(bpy.data.filepath).resolve().parent)
    except Exception:
        pass
    candidates.append(_DEFAULT_DIR)

    for c in candidates:
        try:
            if (c / "dinogame3d" / "models.py").is_file():
                return c
        except Exception:
            continue
    return None


def ensure_registered():
    root = _find_external_root()
    if root is not None:
        root_s = str(root)
        if root_s not in sys.path:
            sys.path.insert(0, root_s)
        import dinogame3d
        dinogame3d.register()
        return dinogame3d

    # Pure embedded fallback: bootstrap package and submodules from Text datablocks
    pkg = sys.modules.get("dinogame3d")
    if pkg is None or not hasattr(pkg, "register"):
        pkg = types.ModuleType("dinogame3d")
        pkg.__file__ = "<embedded>/dinogame3d/__init__.py"
        pkg.__package__ = "dinogame3d"
        pkg.__path__ = []
        sys.modules["dinogame3d"] = pkg
        t_init = bpy.data.texts.get("dinogame3d/__init__.py")
        if t_init is not None:
            exec(compile(t_init.as_string(), pkg.__file__, "exec"), pkg.__dict__)

    for sub in _SUBMODULES:
        full = f"dinogame3d.{sub}"
        if full not in sys.modules:
            t = bpy.data.texts.get(f"dinogame3d/{sub}.py")
            if t is None:
                raise RuntimeError(f"Missing embedded module text: {full}")
            m = types.ModuleType(full)
            m.__file__ = f"<embedded>/dinogame3d/{sub}.py"
            m.__package__ = "dinogame3d"
            sys.modules[full] = m
            exec(compile(t.as_string(), m.__file__, "exec"), m.__dict__)
            setattr(pkg, sub, m)
        else:
            setattr(pkg, sub, sys.modules[full])
    pkg.register()
    return pkg


def _setup_viewport(area):
    try:
        sp = area.spaces.active
        sp.region_3d.view_perspective = 'CAMERA'
        sp.shading.type = 'MATERIAL'
        if hasattr(sp.shading, "use_scene_lights"):
            sp.shading.use_scene_lights = True
        if hasattr(sp.shading, "use_scene_world"):
            sp.shading.use_scene_world = True
    except Exception:
        pass


def start_live_with_autopilot(delay=1.0):
    """Schedule live game start on Blender's main-thread timer (post UI load)."""
    ns = bpy.app.driver_namespace
    if ns.get("_dino_autostart_scheduled"):
        return
    ns["_dino_autostart_scheduled"] = True
    state = {"done": False}

    def _cb():
        if state["done"]:
            return None
        wm = bpy.context.window_manager
        win = wm.windows[0] if wm.windows else None
        if win is None or win.screen is None:
            return 0.25
        area = next((a for a in win.screen.areas if a.type == 'VIEW_3D'), None)
        if area is None:
            return 0.25
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        state["done"] = True
        _setup_viewport(area)
        try:
            with bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region):
                bpy.ops.dino.play('INVOKE_DEFAULT')
            print("[Dino3D] Live game started! SPACE=jump, DOWN=duck, TAB=autopilot, ESC=quit.")
        except Exception as e:
            print("[Dino3D] Autostart error:", e)
            import traceback
            traceback.print_exc()
        return None

    bpy.app.timers.register(_cb, first_interval=delay, persistent=True)


_pkg = ensure_registered()

if "--dino-autostart" in sys.argv and not bpy.app.background:
    start_live_with_autopilot(delay=1.0)
