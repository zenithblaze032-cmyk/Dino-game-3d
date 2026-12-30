"""Context-free mesh construction helpers (bmesh only, zero bpy.ops)."""

import math
import bpy
import bmesh
from mathutils import Matrix, Euler, Vector

from .config import hex_to_linear


_MAT_CACHE = {}


def get_material(name, hex_color, roughness=0.62, metallic=0.0, emission_hex=None,
                 emission_strength=0.0, specular=0.35):
    """Return cached Principled BSDF material (colors converted from sRGB hex)."""
    if name in _MAT_CACHE and _MAT_CACHE[name].name in bpy.data.materials:
        return _MAT_CACHE[name]
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    col = hex_to_linear(hex_color)
    bsdf.inputs["Base Color"].default_value = col
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    if emission_hex is not None and emission_strength > 0.0:
        bsdf.inputs["Emission Color"].default_value = hex_to_linear(emission_hex)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    elif not name.startswith(("Dino_Eye", "Dino_Pupil")):
        # Procedural noise roughness + micro-bump for all organic/rock/obstacle materials
        tc = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 9.0
        noise.inputs["Detail"].default_value = 4.0
        nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

        r_lo = max(0.05, roughness - 0.14)
        r_hi = min(1.0, roughness + 0.14)
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (r_lo, r_lo, r_lo, 1.0)
        ramp.color_ramp.elements[1].color = (r_hi, r_hi, r_hi, 1.0)
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Roughness"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.08
        bump.inputs["Distance"].default_value = 0.03
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mat.diffuse_color = col
    mat.roughness = roughness
    mat.metallic = metallic
    _MAT_CACHE[name] = mat
    return mat


def get_emission_material(name, hex_color, strength=1.0):
    """Pure emission material (for sky elements, HUD text, stars)."""
    if name in _MAT_CACHE and _MAT_CACHE[name].name in bpy.data.materials:
        return _MAT_CACHE[name]
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = hex_to_linear(hex_color)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    mat.diffuse_color = hex_to_linear(hex_color)
    _MAT_CACHE[name] = mat
    return mat


class GeoBuilder:
    """Accumulates transformed bmesh primitives into one Mesh with material slots."""

    def __init__(self):
        self.bm = bmesh.new()
        self.materials = []

    def mat_slot(self, mat):
        if mat not in self.materials:
            self.materials.append(mat)
        return self.materials.index(mat)

    def _merge(self, src, matrix, mat_index, smooth_mode="flat"):
        verts = src.verts[:]
        faces = src.faces[:]
        vmap = {}
        for v in verts:
            nv = self.bm.verts.new(matrix @ v.co)
            vmap[v.index] = nv
        for f in faces:
            nf = self.bm.faces.new([vmap[v.index] for v in f.verts])
            nf.material_index = mat_index
            if smooth_mode == "smooth":
                nf.smooth = True
            elif smooth_mode == "sides":
                nf.smooth = len(f.verts) <= 4
            else:
                nf.smooth = False
        src.free()

    def _xform(self, center, rot=None, scale=None):
        m = Matrix.Translation(Vector(center))
        if rot is not None:
            if isinstance(rot, Matrix):
                m = m @ rot.to_4x4()
            else:
                m = m @ Euler(rot, 'XYZ').to_matrix().to_4x4()
        if scale is not None:
            m = m @ Matrix.Diagonal((scale[0], scale[1], scale[2], 1.0))
        return m

    def box(self, center, size, mat, bevel=0.05, segments=2, rot=None, smooth=False):
        """Add a (optionally bevelled) box. Rotates around its own center."""
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts[:])
        if bevel and bevel > 0.0:
            max_off = min(size) * 0.45
            bmesh.ops.bevel(
                bm, geom=bm.edges[:], offset=min(bevel, max_off),
                segments=segments, affect='EDGES', clamp_overlap=True,
            )
        m = self._xform(center, rot=rot)
        self._merge(bm, m, self.mat_slot(mat), smooth_mode="smooth" if smooth else "flat")
        return self

    def cylinder(self, center, radius, depth, mat, vertices=12, r_top=None,
                 bevel=0.0, rot=None, smooth=True):
        """Cylinder / truncated cone centered at `center` along local Z."""
        bm = bmesh.new()
        r2 = radius if r_top is None else r_top
        bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=False, segments=vertices,
            radius1=radius, radius2=r2, depth=depth,
        )
        if bevel and bevel > 0.0:
            # Bevel only rim edges (edges shared by a cap n-gon and a side face)
            rim = [e for e in bm.edges if len(e.link_faces) == 2 and
                   (len(e.link_faces[0].verts) > 4) != (len(e.link_faces[1].verts) > 4)]
            if rim:
                bmesh.ops.bevel(
                    bm, geom=rim, offset=min(bevel, depth * 0.3, radius * 0.3),
                    segments=2, affect='EDGES', clamp_overlap=True,
                )
        m = self._xform(center, rot=rot)
        self._merge(bm, m, self.mat_slot(mat), smooth_mode="sides" if smooth else "flat")
        return self

    def cone(self, tip, base_center, base_radius, mat, vertices=10):
        """Cone from base_center (base disc) to tip (apex). Useful for spikes/beaks."""
        b = Vector(base_center)
        t = Vector(tip)
        vec = t - b
        length = vec.length
        mid = (b + t) * 0.5
        quat = vec.normalized().to_track_quat('Z', 'Y') if length > 1e-6 else Euler((0, 0, 0)).to_quaternion()
        bm = bmesh.new()
        bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=False, segments=vertices,
            radius1=base_radius, radius2=0.001, depth=max(length, 1e-4),
        )
        m = Matrix.Translation(mid) @ quat.to_matrix().to_4x4()
        self._merge(bm, m, self.mat_slot(mat), smooth_mode="sides")
        return self

    def sphere(self, center, radius, mat, scale=(1.0, 1.0, 1.0), segments=16, rings=10, smooth=True):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=radius)
        m = self._xform(center, scale=scale)
        self._merge(bm, m, self.mat_slot(mat), smooth_mode="smooth" if smooth else "flat")
        return self

    def wedge(self, center, size, mat, bevel=0.03, rot=None):
        """Triangular prism: full footprint at bottom, ridge along X on top (for back scutes)."""
        sx, sy, sz = size[0] * 0.5, size[1] * 0.5, size[2]
        pts = [
            (-sx, -sy, 0), (sx, -sy, 0), (sx, sy, 0), (-sx, sy, 0),
            (-sx * 0.85, 0, sz), (sx * 0.85, 0, sz),
        ]
        faces = [
            (0, 3, 2, 1), (0, 1, 5, 4), (3, 4, 5, 2), (1, 2, 5), (3, 0, 4),
        ]
        bm = bmesh.new()
        bverts = [bm.verts.new(p) for p in pts]
        for f in faces:
            bm.faces.new([bverts[i] for i in f])
        if bevel and bevel > 0:
            bmesh.ops.bevel(bm, geom=bm.edges[:], offset=bevel, segments=2, affect='EDGES', clamp_overlap=True)
        m = self._xform(center, rot=rot)
        self._merge(bm, m, self.mat_slot(mat), smooth_mode="flat")
        return self

    def build_mesh(self, name, materials=None):
        self.bm.normal_update()
        mesh = bpy.data.meshes.new(name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        mats = materials if materials is not None else self.materials
        for m in mats:
            mesh.materials.append(m)
        return mesh


def link_object(obj, collection):
    collection.objects.link(obj)
    return obj


def make_mesh_object(name, mesh, collection, location=(0, 0, 0), parent=None):
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.location = location
    if parent is not None:
        obj.parent = parent
    return obj


def make_empty(name, collection, location=(0, 0, 0), parent=None, size=0.5):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = 'PLAIN_AXES'
    obj.empty_display_size = size
    collection.objects.link(obj)
    obj.location = location
    if parent is not None:
        obj.parent = parent
    return obj


def clone_hierarchy(template, collection, name_prefix=None):
    """Duplicate an object hierarchy sharing mesh data, keeping local transforms."""
    mapping = {}

    def _copy(obj):
        cp = obj.copy()
        cp.data = obj.data  # share mesh/curve data explicitly
        if name_prefix:
            cp.name = f"{name_prefix}_{obj.name.split('__')[0]}"
        collection.objects.link(cp)
        mapping[obj] = cp
        for ch in obj.children:
            cch = _copy(ch)
            cch.parent = cp
        return cp

    root = _copy(template)
    return root, list(mapping.values())


def iter_hierarchy(root):
    yield root
    for ch in root.children:
        yield from iter_hierarchy(ch)
