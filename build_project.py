"""Build DinoRunner3D.blend: scene + baked 26s autopilot demo + embedded scripts."""

import sys
import time
from pathlib import Path

import bpy

ROOT = Path(r"D:\Storage\MISC\DinoGame3D")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dinogame3d  # noqa: E402
from dinogame3d import models, demo, ui, runtime  # noqa: E402


AUTOLOAD_SRC = '''# Chrome Dino 3D auto-loader (embedded, runs when "Allow Execution" is enabled)
import bpy

if not bpy.app.background and not bpy.app.driver_namespace.get("_dino_autoloaded"):
    bpy.app.driver_namespace["_dino_autoloaded"] = True
    _txt = bpy.data.texts.get("dino_game.py")
    if _txt is not None:
        _g = {"__name__": "dino_autoload", "__file__": bpy.data.filepath or "dino_game.py"}
        exec(compile(_txt.as_string(), "dino_game.py", "exec"), _g)
'''


def embed_scripts():
    # Clear existing embedded texts
    for t in list(bpy.data.texts):
        bpy.data.texts.remove(t)

    pkg_dir = ROOT / "dinogame3d"
    for py in sorted(pkg_dir.glob("*.py")):
        txt = bpy.data.texts.new(f"dinogame3d/{py.name}")
        txt.write(py.read_text(encoding="utf-8"))
        txt.use_module = False

    t_main = bpy.data.texts.new("dino_game.py")
    t_main.write((ROOT / "dino_game.py").read_text(encoding="utf-8"))
    t_main.use_module = False

    t_boot = bpy.data.texts.new("dino_autoload.py")
    t_boot.write(AUTOLOAD_SRC)
    t_boot.use_module = True
    print("[Dino3D] Embedded scripts:", [t.name for t in bpy.data.texts])


def configure_viewports_and_render(scene):
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.fps = 30
    scene.render.fps_base = 1.0
    scene.render.use_motion_blur = False
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.film_transparent = False

    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        for attr, val in (("taa_render_samples", 16), ("taa_samples", 16), ("use_raytracing", False)):
            if hasattr(eevee, attr):
                try:
                    setattr(eevee, attr, val)
                except Exception:
                    pass

    scene.view_settings.view_transform = 'Khronos PBR Neutral'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0.0
    scene.sync_mode = 'FRAME_DROP'

    cam = bpy.data.objects.get("Dino_Camera")
    if cam:
        scene.camera = cam
        cam.data.passepartout_alpha = 0.92

    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                sp = area.spaces.active
                try:
                    sp.region_3d.view_perspective = 'CAMERA'
                    sp.shading.type = 'MATERIAL'
                    if hasattr(sp.shading, "use_scene_lights"):
                        sp.shading.use_scene_lights = True
                    if hasattr(sp.shading, "use_scene_world"):
                        sp.shading.use_scene_world = True
                    sp.shading.show_shadows = True
                    sp.shading.show_cavity = False
                    sp.overlay.show_overlays = False
                    sp.show_region_ui = False
                    sp.show_region_toolbar = False
                    sp.clip_end = 1000.0
                except Exception as e:
                    print("Viewport config warning:", e)

    # Open the Dino 3D tab active if sidebar is opened by user
    scene.frame_start = 1
    scene.frame_set(1)


def main():
    t0 = time.time()
    # Factory clean (also wipes registrations -> register after this)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    dinogame3d.register()
    scene = bpy.context.scene

    print("[Dino3D] Building scene...")
    models.build_all_scene("EMERALD", "NORMAL")
    models.ensure_collection("DINO_FX")
    models.apply_skin("EMERALD")
    scene.dino_skin = "EMERALD"
    scene.dino_difficulty = "NORMAL"

    print("[Dino3D] Baking 26s autopilot demo...")
    manifest = demo.bake_demo_into_scene(duration_s=demo.DEFAULT_DURATION)

    print("[Dino3D] Embedding scripts & configuring viewports...")
    embed_scripts()
    configure_viewports_and_render(scene)

    # Sanity check baked animation at several frames
    dino_root = bpy.data.objects.get("Dino_Root")
    samples = {}
    for f in (1, 60, 180, 300, 450, 600, 720):
        scene.frame_set(f)
        samples[f] = (
            round(dino_root.location.z, 3),
            round(dino_root.rotation_euler.y, 3),
        )
    scene.frame_set(1)
    print("[Dino3D] Dino root baked (z, rot_y) at sample frames:", samples)

    out = ROOT / "DinoRunner3D.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    print(f"[Dino3D] Saved {out} ({out.stat().st_size / 1024 / 1024:.2f} MB) in {time.time() - t0:.1f}s")
    print(f"[Dino3D] Manifest summary: max_score={manifest['max_score']}, jumps={manifest['jumps']}, "
          f"duck_frames={manifest['duck_frames']}, crashes={manifest['crashes']}, milestones={manifest['milestones']}")


if __name__ == "__main__":
    main()
