"""Vocabulario canónico del dominio de generación."""

from __future__ import annotations


# Los publicadores de ControlNet no usan un nombre único. El dominio conserva
# una taxonomía canónica y los adaptadores resuelven nombres de artefactos.
CONTROLNET_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "canny": ("canny",),
    "depth": ("depth", "midas", "zoe"),
    "openpose": ("openpose", "open_pose", "open-pose", "dwpose", "dw_pose", "pose"),
    "scribble": ("scribble", "sketch"),
    "lineart": ("lineart", "line_art", "line-art"),
    "softedge": ("softedge", "soft_edge", "hed", "pidinet"),
    "normal": ("normalbae", "normal_bae", "normalmap", "normal_map"),
    "seg": ("seg", "segmentation"),
    "tile": ("tile",),
    "mlsd": ("mlsd",),
}

CONTROLNET_TYPE_BY_ALIAS: dict[str, str] = {
    alias: type_name
    for type_name, aliases in CONTROLNET_TYPE_ALIASES.items()
    for alias in (type_name, *aliases)
}
