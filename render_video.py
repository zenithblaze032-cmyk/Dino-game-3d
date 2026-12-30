"""Render a range of the baked demo to PNG frames with EEVEE (for MP4 encoding).

Usage:
  blender.exe -b DinoRunner3D.blend --python render_video.py -- --start 1 --end 780
"""
import json
import sys
import time
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from dinogame3d import demo as demo_mod

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
opts = {"start": 1, "end": 780, "step": 1, "out": str(ROOT / "renders" / "_frames")}
i = 0
while i < len(argv):
    key = argv[i].lstrip("-")
    if key in opts and i + 1 < len(argv):
        opts[key] = argv[i + 1] if key == "out" else int(argv[i + 1])
        i += 2
    else:
        i += 1

start, end, step = int(opts["start"]), int(opts["end"]), int(opts["step"])
out_dir = Path(opts["out"])
out_dir.mkdir(parents=True, exist_ok=True)

manifest = json.loads((ROOT / "demo_manifest.json").read_text(encoding="utf-8"))
hud_frames = manifest["hud_frames"]

scene = bpy.context.scene
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
scene.render.film_transparent = False
scene.render.use_compositing = True

eevee = getattr(scene, "eevee", None)
if eevee is not None:
    for attr, val in (("taa_render_samples", 16), ("taa_samples", 16), ("use_raytracing", False)):
        if hasattr(eevee, attr):
            try:
                setattr(eevee, attr, val)
            except Exception:
                pass

scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.render.image_settings.color_depth = '8'
scene.render.image_settings.compression = 20

hud_col = bpy.data.collections["DINO_HUD_3D"]
hud_col.hide_render = False
hud_col.hide_viewport = False

items = {o.name[len("HUD_Txt_"):]: o for o in hud_col.objects if o.name.startswith("HUD_Txt_")}
panels = {o.name[len("HUD_Panel_"):]: o for o in hud_col.objects if o.name.startswith("HUD_Panel_")}
hud = {"cam": scene.camera, "items": items, "panels": panels}

t0 = time.time()
count = 0
for f in range(start, end + 1, step):
    fp = out_dir / f"frame_{f:04d}.png"
    scene.frame_set(f)
    demo_mod.apply_hud_frame(hud, hud_frames[str(f)])
    scene.render.filepath = str(fp)
    bpy.ops.render.render(write_still=True)
    count += 1
    if count == 1 or count % 25 == 0 or f == end:
        el = time.time() - t0
        print(f"[RenderVid {start}-{end}] frame {f} ({count} done, {el:.1f}s elapsed, {el/max(1,count):.3f}s/frame)", flush=True)

print(f"[RenderVid {start}-{end}] COMPLETE {count} frames in {time.time()-t0:.1f}s", flush=True)
