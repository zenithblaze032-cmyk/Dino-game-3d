"""Chrome Dino 3D package for Blender 4.5+.

Importable from disk (folder next to dino_game.py) or entirely from Text datablocks
embedded inside DinoRunner3D.blend (see bootstrap_embedded()).
"""

import sys
import types

import bpy

_SUBMODULES = ("config", "meshkit", "sfx", "sim", "models", "runtime", "demo", "ui")

_registered = False


def _load_from_embedded_texts():
    """Populate sys.modules['dinogame3d.*'] from Text datablocks inside the .blend."""
    if "dinogame3d" in sys.modules and hasattr(sys.modules["dinogame3d"], "register"):
        return sys.modules["dinogame3d"]

    pkg_text = bpy.data.texts.get("dinogame3d/__init__.py")
    if pkg_text is None:
        raise RuntimeError("Embedded text 'dinogame3d/__init__.py' not found in this .blend")

    pkg = types.ModuleType("dinogame3d")
    pkg.__file__ = "<embedded>/dinogame3d/__init__.py"
    pkg.__package__ = "dinogame3d"
    pkg.__path__ = []
    sys.modules["dinogame3d"] = pkg

    def _exec_text(mod_name, full_name, is_pkg=False):
        txt = bpy.data.texts.get(f"dinogame3d/{mod_name}.py")
        if txt is None:
            raise RuntimeError(f"Embedded text 'dinogame3d/{mod_name}.py' missing")
        m = types.ModuleType(full_name)
        m.__file__ = f"<embedded>/dinogame3d/{mod_name}.py"
        m.__package__ = full_name if is_pkg else "dinogame3d"
        if is_pkg:
            m.__path__ = []
        sys.modules[full_name] = m
        code = compile(txt.as_string(), m.__file__, "exec")
        exec(code, m.__dict__)
        return m

    # Execute __init__ body in pkg namespace (it defines register/unregister/bootstrap)
    exec(compile(pkg_text.as_string(), pkg.__file__, "exec"), pkg.__dict__)

    for sub in _SUBMODULES:
        if f"dinogame3d.{sub}" not in sys.modules:
            m = _exec_text(sub, f"dinogame3d.{sub}")
        else:
            m = sys.modules[f"dinogame3d.{sub}"]
        setattr(pkg, sub, m)

    return pkg


def register():
    global _registered
    from . import runtime, ui
    if _registered:
        return
    try:
        runtime.register()
    except ValueError:
        pass
    ui.register()
    _registered = True


def unregister():
    global _registered
    from . import runtime, ui
    try:
        ui.unregister()
    except Exception:
        pass
    try:
        bpy.utils.unregister_class(runtime.DINO_OT_play)
    except Exception:
        pass
    _registered = False


if __name__ == "__main__":
    register()
