"""
Convert one Jedi Academy (id Tech 3 / RBSP) .bsp map file to .fbx,
including all textures used by the map.

This script runs *inside* Blender, driven by Convert_BSP_naar_FBX.bat
(one Blender process per .bsp file - see that .bat for why). It relies on
SomaZ's "Blender BSP Importer" add-on (import_bsp) already being installed
for the targeted Blender version - that add-on knows how to parse RBSP
files and build the shader/material graph; this script just drives it and
then exports the result to FBX with textures embedded.

Note: this must NOT be run with Blender's --background flag. The add-on
compiles a GPU shader (for the sky preview) as soon as it's imported, and
that GPU call raises a SystemError when there is no GPU context, which is
exactly what --background gives you. Running without --background means
a Blender window briefly opens; the script closes it itself when done.

Many JKA maps only ship their own custom textures and reuse stock textures
from the base game (assets0/1/2/3.pk3). To resolve those, pass the game's
GameData/base folder with --gamebase; it is searched with lower priority
than the mod's own folder, so mod-specific overrides still win.

By default, lit/glowing surfaces (lamps, console screens, light-beam haze,
...) get their glow wired up so they actually light up in Unreal - good
for a normal level walkthrough, but not always wanted for cinematics
where you're lighting the shot yourself and don't want every window and
lamp to glow on its own. Pass --no-glow to skip that (textures, cutout
transparency, etc. are unaffected - only the self-illumination is left
out).

Usage (called by the .bat, not normally run by hand):
    blender.exe --python blender_bsp_to_fbx.py -- \
        [--outdir DIR] [--gamebase DIR] [--no-glow] file.bsp
"""

import os
import re
import sys
import bpy
import addon_utils

ADDON_NAME = "import_bsp"


def log(msg):
    print(f"[bsp2fbx] {msg}", flush=True)


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []

    outdir = None
    gamebase = None
    enable_glow = True
    bsp_files = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--outdir":
            i += 1
            outdir = argv[i]
        elif arg == "--gamebase":
            i += 1
            gamebase = argv[i]
        elif arg == "--no-glow":
            enable_glow = False
        else:
            bsp_files.append(arg)
        i += 1
    return bsp_files, outdir, gamebase, enable_glow


def guess_mod_root(bsp_path):
    """A JKA mod root is the folder that directly contains maps/, textures/,
    scripts/, models/, etc. The .bsp always lives in <mod_root>/maps/."""
    fixed = bsp_path.replace("\\", "/")
    marker = "/maps/"
    idx = fixed.lower().rfind(marker)
    if idx == -1:
        return None
    return fixed[:idx + 1]


def prepare_clean_gamebase(gamebase):
    """The VFS indexes every .pk3 sitting directly in a base folder. A real
    JKA install's base/ folder usually also has a pile of cosmetic/map/
    model mod pk3s installed alongside the stock assetsN.pk3 - and props
    referenced by a map (lamps, crystals, trees, ...) are often shipped in
    exactly those extra pk3s, not in the stock assets, so just scanning the
    4 stock files misses a lot of real content. The catch: some pk3s out
    there are malformed zips (seen here: backslash vs forward-slash path
    separators mismatched between a zip entry's directory record and its
    local header), which makes Python's zipfile raise and aborts the whole
    import the moment the VFS tries to read anything from them. So: probe
    every .pk3, hardlink only the ones that actually open cleanly into a
    staging folder on the same drive (hardlinks are instant and use no
    extra disk space - the originals are untouched), and scan that instead
    of the raw base folder."""
    gamebase = os.path.abspath(gamebase).replace("\\", "/").rstrip("/")
    pk3_names = [f for f in os.listdir(gamebase) if f.lower().endswith(".pk3")]
    if not pk3_names:
        return gamebase + "/"

    import zipfile
    good_names = []
    for name in pk3_names:
        full_path = os.path.join(gamebase, name)
        try:
            with zipfile.ZipFile(full_path) as z:
                infos = z.infolist()
                if infos:
                    z.read(infos[0].filename)
            good_names.append(name)
        except Exception as e:
            log(f"SKIP malformed pk3 '{name}': {e}")

    drive = os.path.splitdrive(gamebase)[0] or "C:"
    staging = drive + "/_bsp2fbx_clean_gamebase"
    os.makedirs(staging, exist_ok=True)
    wanted = set(good_names)
    for stale in set(os.listdir(staging)) - wanted:
        try:
            os.remove(os.path.join(staging, stale))
        except OSError:
            pass
    for name in good_names:
        dst = os.path.join(staging, name)
        if not os.path.exists(dst):
            os.link(os.path.join(gamebase, name), dst)
    return staging.replace("\\", "/") + "/"


def ensure_addon_enabled():
    is_loaded, is_enabled = addon_utils.check(ADDON_NAME)
    if not is_enabled:
        addon_utils.enable(ADDON_NAME, default_set=True, persistent=False)
        log(f"enabled add-on '{ADDON_NAME}'")


def pick_gamepack_filename():
    """Name of the gamepack .json the add-on should use - same selection
    logic as load_entity_dict() used to apply, just returning the filename
    instead of loading it, since the operator (see convert()) loads it
    itself from the 'gamepack' add-on preference."""
    gamepack_dir = bpy.utils.script_paths(
        subdir="addons/import_bsp/gamepacks/")[0]
    candidates = [f for f in os.listdir(gamepack_dir) if f.endswith(".json")]
    jka_packs = [f for f in candidates if "jedi academy" in f.lower()]
    chosen = (jka_packs or candidates)[0] if candidates else None
    if chosen is None:
        log("WARNING: no gamepack json found, entities will be skipped")
    return chosen


def add_principled_for_emission_transparent_materials(enable_emission=True):
    """A handful of "common" utility shaders (shared across nearly every
    JKA map - dust/light-beam haze, glass, ...) aren't built around a
    Principled BSDF at all: it's a bare Emission shader added to a
    Transparent BSDF (Add Shader node), wired straight into the output.
    That's a perfectly fine way to preview a soft additive glow inside
    Blender, but Blender's FBX exporter only knows how to translate a
    Principled BSDF into the legacy FBX material - with none present, it
    falls back to a blank default material, which is exactly the flat
    opaque white shape these show up as once reimported (e.g. light-beam
    dust effects, glass). All three relink_* fixes above also depend on
    finding a Principled BSDF, so none of them did anything for these
    either. Build one that approximates the same look - mostly see-through
    (low Alpha) with whatever fed the Emission node as its glow, when that
    traces cleanly back to a real, non-environment-mapped image - and
    re-point Output.Surface at it so the relink_* fixes can take it from
    there."""
    fixed = 0
    for mat in bpy.data.materials:
        if not mat.use_nodes or not mat.node_tree:
            continue
        if any(n.type == 'BSDF_PRINCIPLED' for n in mat.node_tree.nodes):
            continue
        output = next((n for n in mat.node_tree.nodes
                        if n.type == 'OUTPUT_MATERIAL'), None)
        emission_node = next((n for n in mat.node_tree.nodes
                               if n.type == 'EMISSION'), None)
        if output is None or emission_node is None:
            continue

        principled = mat.node_tree.nodes.new(type='ShaderNodeBsdfPrincipled')
        principled.name = "Out_Principled"
        principled.inputs['Base Color'].default_value = (0.0, 0.0, 0.0, 1.0)
        principled.inputs['Alpha'].default_value = 0.2

        if enable_emission:
            emission_color = emission_node.inputs.get('Color')
            source_image = None
            if emission_color is not None and emission_color.is_linked:
                from_node = emission_color.links[0].from_node
                source_input = from_node.inputs.get('SourceColor')
                if source_input is not None and source_input.is_linked:
                    candidate = source_input.links[0].from_node
                    if candidate.type == 'TEX_IMAGE':
                        vec = candidate.inputs.get('Vector')
                        is_env = (vec is not None and vec.is_linked and
                                  vec.links[0].from_node.name.startswith('tcEnvironment'))
                        if not is_env:
                            source_image = candidate
            if source_image is not None:
                mat.node_tree.links.new(source_image.outputs['Color'],
                                         principled.inputs['Emission Color'])
                principled.inputs['Emission Strength'].default_value = 1.5

        mat.node_tree.links.new(principled.outputs['BSDF'],
                                 output.inputs['Surface'])
        fixed += 1
    return fixed


def dedupe_image_names_for_fbx_export():
    """Blender enforces globally-unique image datablock names, so when two
    genuinely different texture files happen to share the same filename -
    common across this mod ecosystem, e.g. two different mods each shipping
    their own "tree09a.png" - the second one gets auto-renamed to
    "tree09a.png.001" inside Blender. The FBX exporter strips that
    disambiguator back off when writing the embedded media's filename, so
    both end up exported under the identical name "tree09a.png". Unreal's
    importer then logs a "texture name clash" and patches it up with a
    "_ncl1_1" suffix - but warns that can wrongly reassign the pixel data
    on a later reimport. Fold the disambiguator into the filename itself
    (tree09a.png.001 -> tree09a_001.png) so every image stays unique all
    the way through export."""
    pattern = re.compile(r"^(.*)\.(\d{3,})$")
    renamed = 0
    for img in bpy.data.images:
        m = pattern.match(img.name)
        if not m:
            continue
        stem_ext, suffix = m.groups()
        base, ext = os.path.splitext(stem_ext)
        if not ext:
            continue
        new_name = f"{base}_{suffix}{ext}"
        if new_name in bpy.data.images:
            continue
        img.name = new_name
        renamed += 1
    return renamed


def relink_diffuse_for_fbx_export():
    """The importer wires each material's diffuse Image Texture into the
    Principled BSDF's Base Color through a "Mix (Legacy)" node (to blend in
    vertex colors / a lightmap pass). Blender's FBX exporter only embeds a
    texture when it is *directly* linked to Base Color, one hop, no node in
    between - so with the Mix node in the way it silently exports zero
    textures. FBX cannot represent that blending anyway, so just point
    Base Color straight at the diffuse texture for export purposes.

    Which TEX_IMAGE node holds the diffuse varies: for vertex-lit materials
    it's the only/first one named "Image Texture"; for properly lightmapped
    materials the *lightmap* ($lightmap, a generated image, not a file) can
    be created first instead, with the real diffuse as "Image Texture.001"
    afterward - so node-name order alone picked the lightmap there and that
    showed up in Unreal as a noisy checkerboard instead of the real wall
    texture. Generated images all have names starting with "$" (e.g.
    $lightmap, $lightgrid_ambient1), so excluding those and taking whatever
    real, file-backed image comes first is reliable across both cases.

    A second, separate trap: shaders with a `tcGen environment` stage (cheap
    reflections on glass/chrome/metal) often reuse a sky-like texture (e.g.
    textures/float/skyenvmap1) as that reflection map. It's a real, named
    file - not "$"-prefixed - so it still looked like a valid diffuse
    candidate, which is why a "sky" texture could show up flatly painted
    on ordinary props/windows instead of the real surface texture. The
    importer feeds such a stage's Vector input from a node named
    "tcEnvironment", so that's used to recognize and skip it too."""
    def is_env_mapped(node):
        vec = node.inputs.get('Vector')
        return (vec is not None and vec.is_linked and
                vec.links[0].from_node.name.startswith('tcEnvironment'))

    fixed = 0
    for mat in bpy.data.materials:
        if not mat.use_nodes or not mat.node_tree:
            continue
        principled = next((n for n in mat.node_tree.nodes
                            if n.type == 'BSDF_PRINCIPLED'), None)
        if principled is None:
            continue
        base_color = principled.inputs.get('Base Color')
        if base_color is None:
            continue
        if base_color.is_linked and base_color.links[0].from_node.type == 'TEX_IMAGE':
            from_node = base_color.links[0].from_node
            from_image = from_node.image
            if (from_image and not from_image.name.startswith('$')
                    and not is_env_mapped(from_node)):
                continue
        candidates = [n for n in mat.node_tree.nodes
                      if n.type == 'TEX_IMAGE' and n.image
                      and not n.image.name.startswith('$')
                      and not is_env_mapped(n)]
        if not candidates:
            continue
        diffuse_node = candidates[0]
        mat.node_tree.links.new(diffuse_node.outputs['Color'], base_color)
        fixed += 1
    return fixed


def relink_emission_for_fbx_export():
    """Lit/glowing surfaces (lamps, console screens, glowing signs, ...)
    ship as a base diffuse image (e.g. lightpost.jpg) plus a second,
    dedicated glow mask (lightpost_glow.jpg) that's additively blended on
    top - the importer wires that through a group node named after the
    shader's blendFunc (e.g. "gl_one gl_one" for GL_ONE GL_ONE, i.e. plain
    additive) into Emission Color. Same FBX-exporter limitation as Base
    Color: it can't trace through that node, so the glow never makes it
    into the export and lit fixtures come out as flat, non-glowing shapes.
    Point Emission Color straight at the dedicated glow image - found by
    name (*glow*/*glw*) among the material's real images - so just the
    parts meant to glow actually do."""
    fixed = 0
    for mat in bpy.data.materials:
        if not mat.use_nodes or not mat.node_tree:
            continue
        principled = next((n for n in mat.node_tree.nodes
                            if n.type == 'BSDF_PRINCIPLED'), None)
        if principled is None:
            continue
        emission = principled.inputs.get('Emission Color')
        if emission is None:
            continue
        if emission.is_linked and emission.links[0].from_node.type == 'TEX_IMAGE':
            continue
        glow_node = next(
            (n for n in mat.node_tree.nodes
             if n.type == 'TEX_IMAGE' and n.image
             and not n.image.name.startswith('$')
             and ('glow' in n.image.name.lower() or 'glw' in n.image.name.lower())),
            None)
        if glow_node is None:
            continue
        mat.node_tree.links.new(glow_node.outputs['Color'], emission)
        strength = principled.inputs.get('Emission Strength')
        if strength is not None and not strength.is_linked:
            strength.default_value = max(strength.default_value, 1.0)
        fixed += 1
    return fixed


def relink_alpha_for_fbx_export():
    """Cutout foliage (tree leaves, vines, ...) computes Alpha via a Math
    (Greater Than 0.5) node reading the diffuse image's own Alpha output -
    the classic Quake alphaFunc GE128 cutout. Same FBX-exporter limitation
    again: Alpha is only recognized when a TEX_IMAGE feeds it directly, so
    routed through that Math node the cutout silently disappears on export
    and foliage comes out as solid opaque cards. Link Alpha straight from
    the same diffuse image's Alpha output instead (already chosen by
    relink_diffuse_for_fbx_export, so this must run after it) - a smooth
    alpha rather than a hard 0/1 cutoff, but visually equivalent once the
    surface is set to Masked/Translucent in Unreal."""
    fixed = 0
    for mat in bpy.data.materials:
        if not mat.use_nodes or not mat.node_tree:
            continue
        principled = next((n for n in mat.node_tree.nodes
                            if n.type == 'BSDF_PRINCIPLED'), None)
        if principled is None:
            continue
        alpha = principled.inputs.get('Alpha')
        if alpha is None or not alpha.is_linked:
            continue
        if alpha.links[0].from_node.type == 'TEX_IMAGE':
            continue
        base_color = principled.inputs.get('Base Color')
        if (base_color is None or not base_color.is_linked
                or base_color.links[0].from_node.type != 'TEX_IMAGE'):
            continue
        diffuse_node = base_color.links[0].from_node
        mat.node_tree.links.new(diffuse_node.outputs['Alpha'], alpha)
        fixed += 1
    return fixed


def convert(bsp_path, outdir, gamebase, gamepack_name, enable_glow=True):
    bsp_path = os.path.abspath(bsp_path).replace("\\", "/")
    mod_root = guess_mod_root(bsp_path)
    if mod_root is None:
        log(f"SKIP {bsp_path}: not inside a 'maps' folder, "
            f"can't locate textures/scripts root")
        return False
    log(f"mod root: {mod_root}")

    clean_gamebase = ""
    if gamebase:
        clean_gamebase = prepare_clean_gamebase(gamebase)
        log(f"game base (stock assets only): {clean_gamebase}")

    # Drive the add-on's own import *operator* rather than calling its
    # internal import_bsp_file() function directly. They run the exact
    # same importer code, but secbase.bsp (many trigger-volume entities)
    # reliably crashed Blender outright (EXCEPTION_ACCESS_VIOLATION) when
    # called directly, while importing it by hand through Blender's UI
    # never did. The operator call path does extra context setup/
    # validation that a bare function call skips, and going through it
    # avoids the crash entirely - confirmed by testing secbase.bsp both
    # ways. Base paths and the gamepack are add-on *preferences* here
    # instead of direct arguments, since that's what the operator reads.
    addon_name = ADDON_NAME
    prefs = bpy.context.preferences.addons[addon_name].preferences
    prefs.mod_path_0 = mod_root
    prefs.mod_path_1 = ""
    prefs.base_path = clean_gamebase
    if gamepack_name:
        prefs.gamepack = gamepack_name
    prefs.normal_map_option = 'DIRECTX'

    log(f"importing {bsp_path} ...")
    bpy.ops.import_scene.id3_bsp(
        filepath=bsp_path,
        preset='PREVIEW',
        subdivisions=2,
        min_atlas_size='512',
        vert_map_packing='Primitive',
    )

    fixed_no_principled = add_principled_for_emission_transparent_materials(
        enable_emission=enable_glow)
    log(f"added a Principled BSDF to {fixed_no_principled} emission/transparent-only "
        f"materials (e.g. dust/glass effects) so they can be exported at all")
    deduped = dedupe_image_names_for_fbx_export()
    log(f"renamed {deduped} colliding image names so FBX export doesn't clash them")
    relinked = relink_diffuse_for_fbx_export()
    log(f"relinked {relinked} materials so FBX export can see their texture")
    if enable_glow:
        relinked_glow = relink_emission_for_fbx_export()
        log(f"relinked {relinked_glow} materials' glow/emission for FBX export")
    else:
        log("skipped glow/emission relinking (--no-glow)")
    relinked_alpha = relink_alpha_for_fbx_export()
    log(f"relinked {relinked_alpha} materials' cutout alpha for FBX export")

    if outdir is None:
        out_folder = os.path.join(mod_root, "fbx_export")
    else:
        out_folder = outdir
    os.makedirs(out_folder, exist_ok=True)
    map_name = os.path.splitext(os.path.basename(bsp_path))[0]
    fbx_path = os.path.join(out_folder, map_name + ".fbx")

    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.export_scene.fbx(
        filepath=fbx_path,
        use_selection=False,
        object_types={'MESH', 'EMPTY', 'LIGHT'},
        global_scale=1.0,
        apply_unit_scale=True,
        bake_anim=False,
        path_mode='COPY',
        embed_textures=True,
        mesh_smooth_type='FACE',
        use_mesh_modifiers=True,
        axis_forward='-Z',
        axis_up='Y',
    )
    log(f"wrote {fbx_path}")
    return True


def main():
    bsp_files, outdir, gamebase, enable_glow = parse_args()
    if len(bsp_files) != 1:
        log(f"expected exactly 1 .bsp file, got {len(bsp_files)}")
        os._exit(1)
    bsp_path = bsp_files[0]

    ensure_addon_enabled()
    gamepack_name = pick_gamepack_filename()
    if gamepack_name:
        log(f"using gamepack '{gamepack_name}'")

    ok = False
    if not bsp_path.lower().endswith(".bsp"):
        log(f"SKIP {bsp_path}: not a .bsp file")
    else:
        try:
            ok = convert(bsp_path, outdir, gamebase, gamepack_name, enable_glow)
        except Exception as e:
            log(f"FAILED {bsp_path}: {e}")
            import traceback
            traceback.print_exc()

    log("done: converted" if ok else "done: FAILED")
    # Not running with --background, so Blender would otherwise sit in its
    # UI event loop forever; force-quit now that the work is done.
    os._exit(0 if ok else 1)


# Running a --python script (without --background) executes it while
# Blender is still starting up, before any window is bound to bpy.context.
# The BSP importer assumes a full UI context (context.object,
# context.active_object, ...), so defer with a timer until Blender has
# entered its main loop and that context actually exists.
bpy.app.timers.register(main, first_interval=0.1)
