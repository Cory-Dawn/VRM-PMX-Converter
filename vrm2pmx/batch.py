"""Input metadata and output folder selection shared by the GUI and CLI."""
from __future__ import annotations

import os

from .glb import read_glb


def vrm_meta(path: str) -> tuple[str, str]:
    if path.lower().endswith(".pmx"):
        return "", ""
    try:
        ext = read_glb(path, json_only=True).gltf.get("extensions", {}).get("VRM", {})
        meta = ext.get("meta", {})
        return str(meta.get("title") or ""), str(meta.get("author") or "")
    except (OSError, ValueError, TypeError, AttributeError):
        return "", ""


def safe_name(name: str, fallback: str) -> str:
    """Always keep a model title within one Windows directory component."""
    for text in (name, fallback):
        clean = "".join(c for c in text if c >= " " and c not in '\\/:*?"<>|').strip().rstrip(". ")
        if clean and not getattr(os.path, "isreserved", lambda _: False)(clean):
            return clean
    return "Model"


def model_name_for_file(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    return safe_name(vrm_meta(path)[0], stem)


def folder_key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def available_name(base: str, root: str, reserved: set[str]) -> str:
    """Find a new folder, avoiding both input folders and other planned jobs."""
    i = 0
    while True:
        name = f"{base}({i})" if i else base
        folder = os.path.join(root, name)
        if folder_key(folder) not in reserved and not os.path.exists(folder):
            return name
        i += 1
