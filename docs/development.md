# Development & Testing

## Environment

- **Blender:** 4.5.17 LTS (`D:\Apps\Blender\blender.exe`)
- **Video/Audio:** `ffmpeg` on `PATH` (required for muxing `Dino3D_Gameplay.mp4`)

## Key Invariants

1. **Embedded Text Sync:** The 11 embedded Text datablocks inside `DinoRunner3D.blend` must remain byte-identical to the `.py` files on disk. After editing `dino_game.py` or any file in `dinogame3d/`, reload `DinoRunner3D.blend`, update the corresponding `bpy.data.texts` datablocks from disk, and save the `.blend`. Only `dino_autoload.py` should have `use_module=True`.
2. **Demo Manifest Sync:** Calling `demo.bake_demo_into_scene()` overwrites `demo_manifest.json` next to `DinoRunner3D.blend`. Only bake when regenerating the demo, and verify that the manifest and keyframes match.
3. **Script-Free Playback:** Timeline playback of frames 1–780 must continue to work with Python scripts disabled.

## Running Checks & Tests

### Headless Check
```powershell
& 'D:\Apps\Blender\blender.exe' -b DinoRunner3D.blend --python check.py
```

### Live-Game GUI Test (with key simulation)
```powershell
& 'D:\Apps\Blender\blender.exe' -M --enable-event-simulate DinoRunner3D.blend --python test.py
```
- `--enable-event-simulate` is required for `win.event_simulate()` keyboard events.
- `--enable-autoexec` is required if testing embedded autoload registration.
- Start the modal game operator with `bpy.ops.dino.play('INVOKE_DEFAULT')`.

## Regenerating Assets

- **Rebuild `.blend` + bake demo:** `build_project.py`
- **Render showcase stills:** `make_showcase.py`
- **Render gameplay video frames:** `render_video.py` (followed by `ffmpeg` mux)
