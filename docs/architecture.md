# Project Architecture

## Repository Layout

| Path | Purpose |
| --- | --- |
| `DinoRunner3D.blend` | Self-contained deliverable: 3D scene, materials, rig, baked 780-frame @ 30 fps autopilot demo, 11 embedded Text datablocks, and packed fonts. |
| `Play_Dino_3D.bat` | One-click Windows launcher (`-M --enable-autoexec DinoRunner3D.blend --python dino_game.py -- --dino-autostart`). |
| `dino_game.py` | Entry-point script that registers the `dinogame3d` package (from disk or embedded Text datablocks) and optionally auto-starts live gameplay. |
| `dinogame3d/` | Core Python package (9 modules). |
| `demo_manifest.json` | Per-frame HUD score strings and SFX timeline for the baked 780-frame demo (used by video/soundtrack rendering). |
| `build_project.py` | Full `.blend` rebuild + autopilot demo bake (`seed=2026`, `hi_score=260` by default). |
| `make_showcase.py` | Renders the 4 Cycles showcase stills in `renders/`. |
| `render_video.py` | Renders EEVEE frames for `Dino3D_Gameplay.mp4` (muxed with `ffmpeg`). |
| `renders/` | 4 showcase PNGs (`hero_day.png`, `action_jump.png`, `night_run.png`, `gameplay_showcase.png`). |
| `Dino3D_Gameplay.mp4` | Rendered 26.0 s gameplay showcase video (H.264 1280×720 @ 30 fps, AAC stereo 44.1 kHz). |

## `dinogame3d/` Package

- `config.py` — Game constants, difficulty presets (`Chill`, `Normal`, `Turbo`), skin palettes, camera modes, and sky settings.
- `sim.py` — Deterministic game simulation: physics, variable jump height, input buffering, fast-fall, 13 obstacle archetypes, and collision detection.
- `meshkit.py` — Procedural mesh and material helpers.
- `models.py` — 3D asset builders for the dinosaur rig, cacti, birds, desert environment, particles, and skin material application.
- `runtime.py` — Blender modal operator (`DINO_OT_play`), keyboard/window event handling, `blf` HUD rendering, and live camera/sky updates.
- `demo.py` — Deterministic autopilot AI and keyframe baking (`bake_demo_into_scene()`) for frames 1–780, plus `demo_manifest.json` export.
- `sfx.py` — Procedural chiptune sound effects synthesizer.
- `ui.py` — `Dino 3D` 3D Viewport sidebar panel (`N` key) and operator buttons.
- `__init__.py` — Package registration/unregistration for Blender operators, panels, and scene properties.

## Embedded Scripts & Script-Free Playback

`DinoRunner3D.blend` embeds all 11 Python files (`dinogame3d/*.py`, `dino_game.py`, and `dino_autoload.py` with `use_module=True`) as Text datablocks. This enables two paths:
1. **Live Mode:** Runs via `Play_Dino_3D.bat`, auto-execution on `.blend` open, or running `dino_game.py` from Blender's Text Editor.
2. **Script-Free Demo:** Timeline playback of frames 1–780 plays the baked keyframes with Python scripts completely disabled.
