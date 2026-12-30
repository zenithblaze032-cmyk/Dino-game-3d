# Chrome Dino 3D — Blender Edition

A playable, fully 3D Chrome Dino game built **inside Blender 4.5 LTS** — with a live modal game loop, procedural chiptune sound effects, 4 dinosaur skins, 3 difficulty presets, 3 camera angles, day/night cycle, a `Dino 3D` sidebar panel, a baked timeline demo, and rendered showcase images + MP4 video.

Built and tested on **Blender 4.5.17 LTS** at `D:\Apps\Blender\blender.exe`.

---

## Quick Start (Pick One)

### 1. One-click play — easiest (recommended)
Double-click **`Play_Dino_3D.bat`**.
- Opens Blender maximized with `DinoRunner3D.blend`.
- Automatically registers the game scripts and starts **live gameplay** after ~1 second.
- To stop playing and return to normal Blender editing, press **`ESC`**.
- To play again, press **`F3`** in the 3D View, type **`Play Dino 3D`** (select **Play Dino 3D (Live)**), and press Enter — or press `N` → `Dino 3D` tab → **Play Dino 3D Live**.

> **Blender is somewhere else?** Edit `Play_Dino_3D.bat` in Notepad and change the `BLENDER=` line to your `blender.exe` path (it auto-falls back to `PATH` and `C:\Program Files\Blender Foundation\Blender 4.5\`).

### 2. Open the `.blend` yourself
1. Open **`DinoRunner3D.blend`** in Blender.
2. **To play live:**
   - The `.blend` embeds `dino_autoload.py` as a register-on-load script module: if **Auto Run Python Scripts** is enabled (or you click **Allow Execution** in Blender's header warning), scripts register automatically on open.
   - Press **`N`** in the 3D Viewport to open the sidebar, click the **`Dino 3D`** tab (panel title *Chrome Dino 3D*), then click **Play Dino 3D Live**.
   - If the `Dino 3D` tab is still missing (scripts disabled), either click **Allow Execution** and reopen the file, or run `dino_game.py` once from the Text Editor: open the **Scripting** workspace → choose **`dino_game.py`** in the Text Editor's text dropdown → press **Run Script (`Alt+P`)**. This also bootstraps from the embedded scripts if external `.py` files are unavailable.
3. **To watch the 26-second autopilot demo (no scripts needed at all):**
   - Move your mouse over the **Timeline** at the bottom and press **`SPACE`** (or click the Timeline's **▶ Play** button), or scrub frames **1–780**.
   - The dino, obstacles, particles, camera moves, day/night lighting, and 3D HUD panels/positions are all baked keyframes — they play back even with Python scripts completely disabled. (Blender cannot keyframe text strings, so the 3D score digits hold their final baked value during pure script-free playback; they count up live in **Live Mode** and in the rendered MP4.)

---

## Game Controls (Live Mode)

| Key | Action |
| --- | --- |
| **`SPACE` / `W` / `↑` (`UP`) / `Z`** | **Jump** — tap for a short hop, **hold** for a higher arc (or press after a crash to restart) |
| **`↓` (`DOWN`) / `S`** | **Duck** on ground · **Fast-fall / slam** in mid-air (hold to keep ducking) |
| **`C`** | Cycle camera: **Classic Side → 3D Angle → Chase Cam** |
| **`N`** | Cycle sky mode: **AUTO (dynamic day/night) → DAY → NIGHT** |
| **`TAB`** | Toggle **Autopilot AI** (pressing Jump or Duck immediately hands control back to you) |
| **`P`** | Pause / resume |
| **`R`** | Restart run |
| **`M`** | Mute / unmute sound effects |
| **`1` / `2` / `3`** (or numpad) | Restart in **Chill / Normal / Turbo** difficulty |
| **`ESC`** | Quit live game (saves HI score, restores timeline animation & viewport) |

Notes:
- Pressing `ESC` exits the game cleanly — it does **not** close Blender.
- Clicking outside the Blender window (`WINDOW_DEACTIVATE`) auto-pauses the game and clears held keys so the dino never gets stuck jumping.
- Your best score (**HI**) is saved to **`dino_highscore.json`** next to `DinoRunner3D.blend` (so the score travels with the folder) and persists across sessions. If no `.blend` file path is set, it falls back to `dino_3d_highscore.json` in your user home folder.

---

## Skins, Difficulty & Gameplay

- **4 Skins** (change live from the `Dino 3D` sidebar → *Dino Skin*, updates even mid-game):
  - **Emerald Dino** (default green)
  - **Classic Chrome** (monochrome gray like the original Chrome dino)
  - **Amber Raptor** (orange/gold)
  - **Berry Rex** (purple)
- **3 Difficulties:**

  | Preset | Start Speed | Max Speed | Score Multiplier |
  | --- | --- | --- | --- |
  | Chill | 12.0 | 24.0 | 0.85× |
  | Normal | 14.0 | 34.0 | 1.0× |
  | Turbo | 18.0 | 42.0 | 1.25× |

- **13 Obstacle Archetypes:** 5 cactus types (small, stub, medium, large, flowering), multi-cactus clusters up to 3-wide (unlocked at higher scores), and **3 bird heights**:
  - Low bird (`JUMP!` hint at first appearance) — jump over it.
  - Mid bird (`DUCK!` hint) — duck underneath it!
  - High bird (`STAY LOW!` hint) — run underneath without jumping.
- **Game feel:** variable jump height, 0.13 s jump input buffering, fast-fall, forgiving hitboxes slightly smaller than the visual mesh, milestones every 100 points with gold `+100!` popup and chiptune fanfare, dust/landing particles, and warm night lantern lighting after dark.

---

## `Dino 3D` Sidebar Panel

Press **`N`** in the 3D Viewport → **`Dino 3D`** tab:

- **Play Dino 3D Live** — starts the game in the current 3D viewport (**Difficulty** dropdown right below).
- **Dino Skin** — pick a palette in the dropdown (applies live on change, even mid-game) or hit the **checkmark** button to re-apply.
- **Bake Demo** — bakes a fresh 26-second autopilot keyframed demo onto frames 1–780 (after clicking, press `F9` to adjust *Duration* in *Adjust Last Operation*, or run `F3` → `Bake Autopilot Timeline Demo` and edit its properties).
- **Camera icon** (next to **Bake Demo**, under *Baked Demo (No Scripts Needed)*) — snaps the 3D viewport back to the game camera in Material Preview shading (`F3` → `Frame Game Camera`).
- **Rebuild + Bake Demo** — regenerates the entire desert, dino rig, obstacles, and sky from scratch, then bakes a new demo.

All scripts are also **embedded inside `DinoRunner3D.blend`** as 11 Text datablocks (`dinogame3d/*.py`, `dino_game.py`, `dino_autoload.py` — verified byte-identical to the disk sources). Two portable paths are built in and tested:
- With **Auto Run Python Scripts** / **Allow Execution** enabled, embedded `dino_autoload.py` runs on file open and registers everything automatically.
- With scripts disabled or when copying **only `DinoRunner3D.blend`** to another folder/PC without `dinogame3d/` on disk: open the **Scripting** workspace, choose the embedded **`dino_game.py`** Text datablock, and press **`Alt+P`**. It bootstraps the entire package from the embedded texts (Python modules load from `<embedded>` paths, fonts are packed inside the `.blend`).
Keep `DinoRunner3D.blend` in its original folder and it prefers the external `.py` files on disk.

---

## Included Showcase Media & Project Files

| File | Description |
| --- | --- |
| `DinoRunner3D.blend` | Complete scene, materials, lighting, rig, baked 780-frame demo, embedded scripts |
| `Play_Dino_3D.bat` | One-click launcher (maximized window, auto-starts live game) |
| `dino_game.py` | Entry-point script (external disk or embedded Text datablock fallback) |
| `dinogame3d/` | Modular Python package (`config`, `sim`, `meshkit`, `models`, `runtime`, `demo`, `sfx`, `ui`) |
| `renders/hero_day.png` | Cycles hero still — dino mid-leap over a cactus in desert daylight (1600×900) |
| `renders/action_jump.png` | Cycles action still — tight clearance jump over a medium cactus (1600×900) |
| `renders/night_run.png` | Cycles night still — moonlit, starry sky with warm dino lantern (1600×900) |
| `renders/gameplay_showcase.png` | Cycles in-game view with the 3D HUD panels and score (1600×900) |
| `Dino3D_Gameplay.mp4` | Rendered **26-second, 30 fps, 1280×720** EEVEE gameplay video with stereo chiptune BGM + SFX |
| `demo_manifest.json` | Baked demo metadata (`hud_frames` per frame + `sfx_timeline` timestamps) |
| `build_project.py` | Rebuilds `DinoRunner3D.blend` from scratch and embeds scripts |
| `make_showcase.py` | Re-renders the 4 Cycles showcase stills (auto-detects OptiX/CUDA GPU) |
| `render_video.py` | Renders a frame range of the demo to PNGs for MP4 encoding |

### Regenerating assets (optional)

```powershell
# 1. Rebuild .blend (scene + bake + embedded scripts)
& 'D:\Apps\Blender\blender.exe' -b --factory-startup --python 'D:\Storage\MISC\DinoGame3D\build_project.py' --python-exit-code 1

# 2. Re-render the 4 Cycles showcase stills
& 'D:\Apps\Blender\blender.exe' -b 'D:\Storage\MISC\DinoGame3D\DinoRunner3D.blend' --python 'D:\Storage\MISC\DinoGame3D\make_showcase.py'

# 3. Render all 780 MP4 frames with EEVEE into renders/_frames (can split --start/--end across parallel processes)
& 'D:\Apps\Blender\blender.exe' -b 'D:\Storage\MISC\DinoGame3D\DinoRunner3D.blend' --python 'D:\Storage\MISC\DinoGame3D\render_video.py' -- --start 1 --end 780

# 4. Synthesize stereo chiptune BGM + SFX track and mux to MP4 (requires ffmpeg on PATH)
& 'D:\Apps\Blender\blender.exe' -b --factory-startup --python-expr "import sys, json; sys.path.insert(0, r'D:\Storage\MISC\DinoGame3D'); from pathlib import Path; from dinogame3d import sfx; m = json.loads(Path(r'D:\Storage\MISC\DinoGame3D\demo_manifest.json').read_text()); sfx.render_soundtrack(Path(r'D:\Storage\MISC\DinoGame3D\renders\_soundtrack.wav'), m['duration_s'], m['sfx_timeline'])"
ffmpeg -y -framerate 30 -i 'D:\Storage\MISC\DinoGame3D\renders\_frames\frame_%04d.png' -i 'D:\Storage\MISC\DinoGame3D\renders\_soundtrack.wav' -c:v libx264 -pix_fmt yuv420p -crf 19 -c:a aac -b:a 192k -ar 44100 -ac 2 -t 26 'D:\Storage\MISC\DinoGame3D\Dino3D_Gameplay.mp4'
```

Note: re-baking a demo (`Bake Demo` or `Rebuild + Bake Demo` in the sidebar) also writes a fresh `demo_manifest.json` next to the `.blend` matching the new bake. `demo_manifest.json` maps `hud_frames` (exact score strings per frame for MP4 rendering) and `sfx_timeline` (sound-effect timestamps).

---

## Troubleshooting

- **Nothing happens when I press `N` and look for `Dino 3D`:** The sidebar is hidden while playing live (`invoke` hides it for a clean view). Press `ESC` first. If the tab itself is missing, scripts aren't registered yet — run `dino_game.py` in the Text Editor (`Alt+P`) or launch via `Play_Dino_3D.bat`.
- **Viewport looks gray/unlit:** Press **`F3`** → `Frame Game Camera` (or `N` → `Dino 3D` → camera icon) to restore Camera view + Material Preview with scene lights and world enabled.
- **Live game feels choppy on integrated graphics:** Lower viewport resolution/samples in Render Properties → Sampling (`Render` samples / viewport `Viewport` samples), or switch viewport shading from Material Preview to Solid (Material color) — gameplay physics use a fixed 120 Hz step independent of frame rate.
- **Sound:** Live SFX use Blender's `aud` module (built into Blender). Audio plays through your default Windows output device; press `M` to mute/unmute.
