"""3D Viewport N-panel sidebar (category 'Dino 3D') and scene properties."""

import bpy
from bpy.props import BoolProperty, EnumProperty

from .config import SKINS, DIFFICULTY
from . import models, runtime, demo


def _on_skin_update(self, context):
    try:
        if bpy.data.objects.get("Dino_Root") is not None:
            models.apply_skin(self.dino_skin)
            for area in context.screen.areas if context.screen else []:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except Exception:
        pass


def _register_scene_props():
    bpy.types.Scene.dino_skin = EnumProperty(
        name="Dino Skin",
        description="Color & material skin for the T-Rex",
        items=[(k, v[0], f"Use {v[0]} palette") for k, v in SKINS.items()],
        default="EMERALD",
        update=_on_skin_update,
    )
    bpy.types.Scene.dino_difficulty = EnumProperty(
        name="Difficulty",
        description="Starting speed, max speed and score multiplier for live play",
        items=[
            ("CHILL", "Chill", "Slower speeds, relaxed run"),
            ("NORMAL", "Normal", "Classic Chrome Dino pacing"),
            ("TURBO", "Turbo", "Fast start, blazing top speed"),
        ],
        default="NORMAL",
    )
    bpy.types.Scene.dino_fullscreen = BoolProperty(
        name="Fullscreen",
        description="Play live game in true fullscreen (hides Blender UI, title bar & taskbar). Toggle in-game with F11 or F",
        default=True,
    )


def _unregister_scene_props():
    for prop in ("dino_skin", "dino_difficulty", "dino_fullscreen"):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)


class DINO_OT_start_live(bpy.types.Operator):
    bl_idname = "dino.start_live"
    bl_label = "Start Live Game"
    bl_description = "Launch playable Dino 3D in fullscreen (F11 toggles, ESC quits to Blender)"
    bl_options = {'REGISTER'}

    def execute(self, context):
        if runtime.SESSION is not None:
            self.report({'INFO'}, "Game is already running. Press ESC to quit it first.")
            return {'CANCELLED'}
        if bpy.data.objects.get("Dino_Root") is None:
            models.build_all_scene(context.scene.dino_skin, context.scene.dino_difficulty)
        return runtime.start_game_in_viewport(context)


class DINO_OT_apply_skin(bpy.types.Operator):
    bl_idname = "dino.apply_skin"
    bl_label = "Apply Skin"
    bl_description = "Apply selected skin to the dino immediately (works even mid-game)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        models.apply_skin(context.scene.dino_skin)
        for area in context.screen.areas if context.screen else []:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
        self.report({'INFO'}, f"Skin applied: {SKINS[context.scene.dino_skin][0]}")
        return {'FINISHED'}


class DINO_OT_rebuild_scene(bpy.types.Operator):
    bl_idname = "dino.rebuild_scene"
    bl_label = "Rebuild 3D Scene"
    bl_description = "Regenerate desert, obstacles, dino rig and camera (clears baked timeline animation)"
    bl_options = {'REGISTER'}

    bake_demo: bpy.props.BoolProperty(
        name="Bake Autopilot Demo After Rebuild",
        description="Also bake a 26-second autopilot demo onto the timeline",
        default=True,
    )  # type: ignore[valid-type]

    def execute(self, context):
        if runtime.SESSION is not None:
            self.report({'WARNING'}, "Cannot rebuild while game is running. Press ESC first.")
            return {'CANCELLED'}
        scene = context.scene
        models.build_all_scene(scene.dino_skin, scene.dino_difficulty)
        models.ensure_collection("DINO_FX")
        scene.dino_skin = scene.dino_skin  # trigger apply
        models.apply_skin(scene.dino_skin)
        if self.bake_demo:
            demo.bake_demo_into_scene(duration_s=demo.DEFAULT_DURATION)
        else:
            scene.frame_start = 1
            scene.frame_end = 300
        self.report({'INFO'}, "Dino 3D scene rebuilt.")
        return {'FINISHED'}


class DINO_OT_bake_demo(bpy.types.Operator):
    bl_idname = "dino.bake_demo"
    bl_label = "Bake Autopilot Timeline Demo"
    bl_description = "Bake a ~26s autopilot run into keyframes (press Space in Timeline to watch, no scripts needed)"
    bl_options = {'REGISTER'}

    duration_s: bpy.props.FloatProperty(default=demo.DEFAULT_DURATION, min=5.0, max=120.0)  # type: ignore[valid-type]

    def execute(self, context):
        if runtime.SESSION is not None:
            self.report({'WARNING'}, "Cannot bake while live game is running.")
            return {'CANCELLED'}
        scene = context.scene
        demo.bake_demo_into_scene(duration_s=self.duration_s)
        scene.frame_set(1)
        for area in context.screen.areas if context.screen else []:
            if area.type == 'VIEW_3D':
                sp = area.spaces.active
                try:
                    sp.region_3d.view_perspective = 'CAMERA'
                    sp.shading.type = 'MATERIAL'
                except Exception:
                    pass
                area.tag_redraw()
        self.report({'INFO'}, "Demo baked! Press SPACE in Timeline to play.")
        return {'FINISHED'}


class DINO_OT_camera_view(bpy.types.Operator):
    bl_idname = "dino.camera_view"
    bl_label = "Frame Game Camera"
    bl_description = "Switch 3D View to the Dino game camera with full material shading"

    def execute(self, context):
        if context.area and context.area.type == 'VIEW_3D':
            sp = context.area.spaces.active
            try:
                sp.region_3d.view_perspective = 'CAMERA'
                sp.shading.type = 'MATERIAL'
            except Exception:
                pass
        return {'FINISHED'}


class DINO_PT_panel(bpy.types.Panel):
    bl_label = "Chrome Dino 3D"
    bl_idname = "DINO_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Dino 3D"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        col = layout.column(align=True)
        row = col.row()
        row.scale_y = 1.6
        row.operator("dino.start_live", text="Play Dino 3D Live", icon='PLAY')
        col.prop(scene, "dino_fullscreen", text="Fullscreen")
        col.prop(scene, "dino_difficulty", text="Difficulty")
        col.label(text="F11: Fullscreen · ESC: Quit to Blender", icon='INFO')

        layout.separator()
        box = layout.box()
        box.label(text="Dino Skin", icon='MATERIAL')
        row = box.row(align=True)
        row.prop(scene, "dino_skin", text="")
        row.operator("dino.apply_skin", text="", icon='CHECKMARK')

        box.separator()
        box.label(text=f"Saved HI Score: {runtime.load_hi_score()}", icon='SOLO_ON')

        layout.separator()
        box2 = layout.box()
        box2.label(text="Baked Demo (No Scripts Needed)", icon='RENDER_ANIMATION')
        box2.label(text=f"Timeline: frames {scene.frame_start}-{scene.frame_end} @ {scene.render.fps}fps")
        row2 = box2.row(align=True)
        row2.operator("dino.bake_demo", text="Bake Demo", icon='FILE_REFRESH')
        row2.operator("dino.camera_view", text="", icon='CAMERA_DATA')
        box2.label(text="Press SPACE in Timeline to watch.")

        layout.separator()
        box3 = layout.box()
        box3.label(text="Rebuild World", icon='LOOP_BACK')
        box3.operator("dino.rebuild_scene", text="Rebuild + Bake Demo")

        layout.separator()
        box4 = layout.box()
        box4.label(text="Controls", icon='KEYINGSET')
        for txt in (
            "SPACE / W / UP : Jump (hold higher)",
            "DOWN / S : Duck / Fast-fall",
            "C : Camera    N : Day / Night",
            "TAB : Autopilot    P : Pause",
            "R : Restart    M : Mute    F11 / F : Fullscreen",
            "1 / 2 / 3 : Difficulty    ESC : Quit to Blender",
        ):
            box4.label(text=txt)


CLASSES = (
    DINO_OT_start_live,
    DINO_OT_apply_skin,
    DINO_OT_rebuild_scene,
    DINO_OT_bake_demo,
    DINO_OT_camera_view,
    DINO_PT_panel,
)


def register():
    _register_scene_props()
    for cls in CLASSES:
        try:
            bpy.utils.register_class(cls)
        except ValueError:
            pass


def unregister():
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
    _unregister_scene_props()
