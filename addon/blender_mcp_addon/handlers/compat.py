"""
Blender version compatibility helpers.

Provides portable detection of engine names and other identifiers
that changed across Blender versions.
"""

import bpy


def get_eevee_engine() -> str:
    """Return the correct EEVEE render-engine identifier for the running Blender.

    * Blender 4.2 - 4.x (< 5.0):  ``"BLENDER_EEVEE_NEXT"``
    * Blender < 4.2 and >= 5.0:    ``"BLENDER_EEVEE"``
    """
    if (4, 2, 0) <= tuple(bpy.app.version) < (5, 0, 0):
        return "BLENDER_EEVEE_NEXT"
    return "BLENDER_EEVEE"


def normalize_engine_name(engine: str) -> str:
    """Translate an engine name so it is valid for the running Blender.

    Accepts both ``BLENDER_EEVEE`` and ``BLENDER_EEVEE_NEXT`` and converts
    to whichever one the current Blender actually supports.  Non-EEVEE
    engine names are returned unchanged.
    """
    if engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        return get_eevee_engine()
    return engine


def is_eevee_engine(engine: str) -> bool:
    """Return True if *engine* refers to any variant of the EEVEE renderer."""
    return engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")


def ensure_object_mode() -> None:
    """Force OBJECT mode if Blender is in any edit/pose/sculpt mode.

    Guarded heavily: ``bpy.ops.object.mode_set`` can hard-crash Blender when
    invoked from the addon server context without a valid active object, so we
    only call it when there is an active object and we are confident a switch
    is required.
    """
    try:
        if bpy.context.mode == "OBJECT":
            return
        active = bpy.context.view_layer.objects.active
        if active is None:
            return
        bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:
        pass


def select_only(obj: "bpy.types.Object") -> bool:
    """Deselect everything and select+activate *obj* (Blender 5.x safe).

    Links *obj* to the scene master collection if it is not in the active view
    layer, deselects all via the data API (no bpy.ops), then selects and
    activates *obj*. Every bpy call is guarded so a single bad object can never
    take down the whole operation.

    Returns True on success, False if the object could not be made selectable.
    """
    try:
        view_layer = bpy.context.view_layer
    except Exception:
        return False

    # Ensure the object is actually in the active view layer; if not, link it
    # to the scene master collection (always part of the view layer).
    if obj.name not in view_layer.objects:
        try:
            bpy.context.scene.collection.objects.link(obj)
        except Exception:
            return False
        if obj.name not in view_layer.objects:
            return False

    # Deselect everything via the data API (context-independent).
    try:
        for o in view_layer.objects:
            if o.select_get():
                o.select_set(False)
    except Exception:
        pass

    try:
        obj.select_set(True)
        view_layer.objects.active = obj
    except Exception:
        return False
    return True


# ---------------------------------------------------------------------------
# Version-compatibility helpers (Blender 3.x - 5.x)
# ---------------------------------------------------------------------------

_BSDF_ALIASES = {
    "Transmission": ("Transmission Weight", "Transmission"),
    "Specular": ("Specular IOR Level", "Specular"),
    "Emission": ("Emission Color", "Emission"),
    "Subsurface": ("Subsurface Weight", "Subsurface"),
}


def set_bsdf_input(bsdf, name: str, value) -> bool:
    """Set a Principled BSDF input, trying old/new socket names.

    Returns True if a socket was found and set, False otherwise.
    """
    candidates = []
    for key, alts in _BSDF_ALIASES.items():
        if name == key or name in alts:
            candidates = list(alts)
            break
    if not candidates:
        candidates = [name]
    for cand in candidates:
        sock = bsdf.inputs.get(cand)
        if sock is None:
            continue
        try:
            sock.default_value = value
            return True
        except Exception:
            # e.g. colour socket given a scalar: expand to RGBA
            try:
                if isinstance(value, (int, float)):
                    sock.default_value = (value, value, value, 1.0)
                    return True
            except Exception:
                pass
    return False


def get_vse_strips(seq_editor):
    """Return the strip collection (5.x ``strips`` / legacy ``sequences``)."""
    if seq_editor is None:
        return []
    if hasattr(seq_editor, "strips"):
        return seq_editor.strips
    return seq_editor.sequences


def get_vse_strips_all(seq_editor):
    """Like :func:`get_vse_strips` but includes strips inside meta strips."""
    if seq_editor is None:
        return []
    if hasattr(seq_editor, "strips_all"):
        return seq_editor.strips_all
    return getattr(seq_editor, "sequences_all", get_vse_strips(seq_editor))


def get_compositor_node_tree(scene, create: bool = False):
    """Return the scene compositor node tree (5.x node group / legacy tree)."""
    if hasattr(scene, "compositing_node_group"):
        tree = scene.compositing_node_group
        if tree is None and create:
            try:
                tree = bpy.data.node_groups.new("Compositing", "CompositorNodeTree")
                scene.compositing_node_group = tree
            except Exception:
                tree = None
        return tree
    if create:
        try:
            scene.use_nodes = True
        except Exception:
            pass
    return getattr(scene, "node_tree", None)


def get_action_fcurves(action, create_for=None):
    """Return a list of F-Curves of *action* on any Blender version.

    Blender 5.x uses layered actions (layers -> strips -> channelbags);
    older versions expose ``action.fcurves`` directly.
    """
    if action is None:
        return []
    if hasattr(action, "layers"):
        curves = []
        try:
            for layer in action.layers:
                for strip in layer.strips:
                    for bag in getattr(strip, "channelbags", []):
                        curves.extend(list(bag.fcurves))
        except Exception:
            pass
        if curves or not hasattr(action, "fcurves"):
            return curves
    return list(getattr(action, "fcurves", []))


def get_edge_crease_layer(bm):
    """Return a bmesh edge float layer for crease on any Blender version.

    Blender 4.x and earlier: ``bm.edges.layers.crease`` (verify()).
    Blender 5.x: stored as the generic float attribute ``crease_edge``.
    """
    layers = bm.edges.layers
    legacy = getattr(layers, "crease", None)
    if legacy is not None:
        try:
            return legacy.verify()
        except Exception:
            pass
    return layers.float.get("crease_edge") or layers.float.new("crease_edge")


def find_action_fcurve(action, data_path: str, index: int = 0):
    """Find an F-Curve by data path/index on any Blender version."""
    for fc in get_action_fcurves(action):
        if fc.data_path == data_path and fc.array_index == index:
            return fc
    return None


def new_action_fcurve(action, data_path: str, index: int = 0, id_type: str = "OBJECT"):
    """Create an F-Curve on *action* (legacy ``fcurves.new`` or layered channelbag)."""
    legacy = getattr(action, "fcurves", None)
    if legacy is not None and not hasattr(action, "layers"):
        return legacy.new(data_path=data_path, index=index)
    if legacy is not None:
        try:
            return legacy.new(data_path=data_path, index=index)
        except Exception:
            pass
    # Blender 4.4+/5.x layered actions
    slot = action.slots[0] if len(action.slots) else action.slots.new(id_type, "Slot")
    layer = action.layers[0] if len(action.layers) else action.layers.new("Layer")
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    return bag.fcurves.new(data_path, index=index)


def assign_action(anim_owner, action) -> None:
    """Assign *action* to an object's animation data (and its slot on 4.4+/5.x)."""
    if anim_owner.animation_data is None:
        anim_owner.animation_data_create()
    ad = anim_owner.animation_data
    ad.action = action
    slots = getattr(action, "slots", None)
    if slots is not None and len(slots) and hasattr(ad, "action_slot"):
        try:
            if ad.action_slot is None:
                ad.action_slot = slots[0]
        except Exception:
            pass
