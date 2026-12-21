# -*- coding: utf-8 -*-
"""BlendShape → PMX morph.

Vertex morph deltas are copied 1:1 (scaled) from the glTF morph target; the
reference models confirm the vertex sets match exactly (14385 / 11081 / 4002).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .material import animated_alpha_materials, has_outline
from .pmx import PMXMorph

PANEL_RESERVED = 0
PANEL_BROW = 1
PANEL_EYE = 2
PANEL_MOUTH = 3
PANEL_OTHER = 4

PANEL_NAMES = {PANEL_BROW: "眉", PANEL_EYE: "眼", PANEL_MOUTH: "口", PANEL_OTHER: "其他"}

# exact names observed in the reference models (highest confidence)
EXACT_PANEL: dict[str, int] = {
    # 眉
    "にこり": PANEL_BROW, "上": PANEL_BROW, "下": PANEL_BROW,
    "真面目": PANEL_BROW, "困る": PANEL_BROW, "怒り": PANEL_BROW,
    # 眼
    "まばたき": PANEL_EYE, "ｳｨﾝｸ２右": PANEL_EYE, "ウィンク２": PANEL_EYE,
    "なごみ": PANEL_EYE, "笑い": PANEL_EYE, "ウィンク右": PANEL_EYE,
    "ウィンク": PANEL_EYE, "じと目": PANEL_EYE, "はぅ": PANEL_EYE,
    "ｷﾘｯ": PANEL_EYE, "びっくり": PANEL_EYE, "にやり目": PANEL_EYE,
    "怒目": PANEL_EYE, "困目": PANEL_EYE, "高光隠し": PANEL_EYE,
    "白目": PANEL_EYE, "瞳小": PANEL_EYE, "ハイライト大": PANEL_EYE,
    "はぁと": PANEL_EYE, "星目": PANEL_EYE, "涙": PANEL_EYE,
    "涙目": PANEL_EYE, "ぐるぐる目": PANEL_EYE, "照れ": PANEL_EYE,
    # 口
    "にやり": PANEL_MOUTH, "にやり２": PANEL_MOUTH, "口角上げ": PANEL_MOUTH,
    "口角下げ": PANEL_MOUTH, "口横広げ": PANEL_MOUTH, "口縦狭め": PANEL_MOUTH,
    "∧": PANEL_MOUTH, "ぺろっ": PANEL_MOUTH,
    "あ": PANEL_MOUTH, "い": PANEL_MOUTH, "う": PANEL_MOUTH,
    "え": PANEL_MOUTH, "お": PANEL_MOUTH,
}

EYE_KEYS = ("まばたき", "ウィンク", "ｳｨﾝｸ", "目", "瞳", "涙", "照れ", "ハイライト",
            "高光", "なごみ", "はぅ", "ｷﾘｯ", "びっくり", "じと", "笑い", "はぁと", "星")
MOUTH_KEYS = ("口", "あ", "い", "う", "え", "お", "にやり", "∧", "舌", "ぺろ")
BROW_KEYS = ("眉", "真面目", "困る", "怒り", "にこり")
# Accessories must be checked before face-part keywords. "护目镜" contains
# "目" and would otherwise be classified as an eye morph.
ACCESSORY_KEYS = ("护目镜", "眼镜", "墨镜", "耳麦", "手环", "帽子", "发饰", "头饰",
                  "项圈", "项链", "耳环", "戒指", "领带", "蝴蝶结", "铃铛",
                  "配件", "饰品")

# glTF / ARKit style names always land in "其他" in the reference models
LATIN_ONLY = re.compile(r"^[A-Za-z][A-Za-z0-9_\.\+]*$")


def classify_panel(name: str) -> int:
    if name in EXACT_PANEL:
        return EXACT_PANEL[name]
    if LATIN_ONLY.match(name):
        return PANEL_OTHER
    # Accessories win over face keywords ("护目镜" contains "目").
    if any(k in name for k in ACCESSORY_KEYS):
        return PANEL_OTHER
    if any(k in name for k in BROW_KEYS):
        return PANEL_BROW
    if any(k in name for k in MOUTH_KEYS):
        return PANEL_MOUTH
    if any(k in name for k in EYE_KEYS):
        return PANEL_EYE
    return PANEL_OTHER


@dataclass
class MorphResult:
    morphs: list[PMXMorph] = field(default_factory=list)
    panels: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    audit: list[tuple[int, int, str, int | None, str]] = field(default_factory=list)


class MorphConverter:
    def __init__(self, vrm, scale: float, material_name_map: dict[str, int],
                 vertex_rot: dict[int, np.ndarray] | None = None):
        self.vrm = vrm
        self.scale = scale
        self.material_name_map = material_name_map  # VRM material name -> PMX material index
        self.vertex_rot = vertex_rot or {}
        self.meshes = {mesh.index: mesh for mesh in getattr(vrm, "meshes", [])}

    def convert(self, auto_morphs: bool = True) -> MorphResult:
        res = MorphResult()
        v = self.vrm

        self.alpha_animated = animated_alpha_materials(v)
        direct = {}
        names = {g.get("name", "").strip() for g in v.blendshapes}
        for group in v.blendshapes:
            name = group.get("name", "").strip()
            if not name:
                continue
            binds = group.get("binds", []) or []
            mat_values = group.get("materialValues", []) or []
            mat = self._material_offsets(mat_values) if mat_values else []
            verts = self._vertex_offsets(binds) if binds else []
            panel = classify_panel(name)
            if binds and mat and verts:
                # A single PMX slider must drive both the mesh and its material.
                # Reserved helpers are intentionally omitted from display frames.
                first = len(res.morphs)
                for kind, offsets in ((1, verts), (8, mat)):
                    helper = f"__mix_{first}_{kind}"
                    while helper in names:
                        helper += "_"
                    names.add(helper)
                    res.morphs.append(PMXMorph(name=helper, panel=PANEL_RESERVED,
                                              type=kind, offsets=offsets))
                mo = PMXMorph(name=name, panel=panel, type=0,
                              offsets=[(first, 1.), (first + 1, 1.)])
            elif mat:
                mo = PMXMorph(name=name, panel=panel, type=8, offsets=mat)
            elif binds:
                if len(binds) == 1 and float(binds[0].get("weight", 100)) == 100:
                    b = binds[0]
                    key = (int(b.get("mesh", -1)), int(b.get("index", -1)))
                    direct.setdefault(key, {})[name] = len(res.morphs)
                # Keep named silent slots such as vrc.v_sil for VMD compatibility.
                mo = PMXMorph(name=name, panel=panel, type=1, offsets=verts)
            else:
                continue
            res.morphs.append(mo)
            res.panels[name] = panel

        if auto_morphs:
            self._add_unbound(res, direct)
        return res

    def _target_name(self, mi, ti):
        mesh = self.vrm.gltf["meshes"][mi]
        for source in [mesh, *mesh["primitives"]]:
            names = (source.get("extras") or {}).get("targetNames") or []
            if isinstance(names, list) and ti < len(names) and isinstance(names[ti], str) and names[ti].strip():
                return names[ti].strip()
        for prim in mesh["primitives"]:
            targets = prim.get("targets") or []
            if ti < len(targets) and "POSITION" in targets[ti]:
                acc = self.vrm.gltf["accessors"][targets[ti]["POSITION"]]
                if isinstance(acc.get("name"), str) and acc["name"].strip():
                    return acc["name"].strip()
        return ""

    @staticmethod
    def _same_offsets(morph, offsets):
        # Compare at PMX float32 precision and keep distinct VMD aliases.
        return (morph.type == 1 and len(morph.offsets) == len(offsets)
                and all(i == j and np.array_equal(a.astype(np.float32), b.astype(np.float32))
                        for (i, a), (j, b) in zip(morph.offsets, offsets)))

    def _add_unbound(self, res, direct):
        # Preserve original names as VMD aliases. Group membership alone is
        # insufficient: a clip can rename, combine, or attenuate any raw key.
        by_name = {}
        for idx, mo in enumerate(res.morphs):
            by_name.setdefault(mo.name, []).append(idx)
        added = renamed = 0
        empty = {}
        for mi, mesh in self.meshes.items():
            count = max((len(targets) for _, targets in mesh.morph_chunks), default=0)
            for ti in range(count):
                base = f"Morph_{mi}_{ti}"
                try:
                    raw = self._target_name(mi, ti)
                    base = raw or base
                    clips = direct.get((mi, ti), {})
                    if base in clips or (not raw and clips):
                        idx = clips[base] if raw else next(iter(clips.values()))
                        res.audit.append((mi, ti, base, idx, "已登记"))
                        continue
                    if not any(ti < len(ids) and ids[ti] is not None for _, ids in mesh.morph_chunks):
                        res.audit.append((mi, ti, base, None, "无 POSITION，不能转为顶点表情"))
                        continue
                    offsets = self._vertex_offsets([dict(mesh=mi, index=ti)])
                except (IndexError, KeyError, TypeError, ValueError, OverflowError) as exc:
                    res.audit.append((mi, ti, base, None, f"数据异常：{exc}"))
                    continue
                if not offsets:
                    # Delay empty slots so a placeholder on hair/clothing can
                    # never claim the name of a moving key on the face.
                    if raw:
                        empty.setdefault(base, []).append((mi, ti))
                    else:
                        res.audit.append((mi, ti, base, None, "无名空项"))
                    continue
                match = next((idx for idx in by_name.get(base, [])
                              if self._same_offsets(res.morphs[idx], offsets)), None)
                if match is not None:
                    res.audit.append((mi, ti, base, match, "同名同位移"))
                    continue
                name = base
                n = 1
                while name in by_name:
                    name = f"{base}.{n:03}"
                    n += 1
                renamed += name != base
                idx = len(res.morphs)
                res.morphs.append(PMXMorph(name=name, panel=classify_panel(base), type=1, offsets=offsets))
                res.panels[name] = classify_panel(base)
                by_name.setdefault(base, []).append(idx)
                if name != base:
                    by_name[name] = [idx]
                res.audit.append((mi, ti, base, idx, "原始形态键"))
                added += 1
        slots = 0
        for base, sources in empty.items():
            if base not in by_name:
                by_name[base] = [len(res.morphs)]
                res.morphs.append(PMXMorph(name=base, panel=classify_panel(base), type=1))
                res.panels[base] = classify_panel(base)
                slots += 1
            for mi, ti in sources:
                res.audit.append((mi, ti, base, by_name[base][0], "源位移为零，按名称保留一次"))
        skipped = sum(row[3] is None for row in res.audit)
        if res.audit:
            res.warnings.append(f"核对 {len(res.audit)} 个网格形态键，补全 {added} 个有位移的原键"
                                f"（同名加序号 {renamed} 个），另保留 {slots} 个空槽，无法转换 {skipped} 个")

    def _vertex_offsets(self, binds) -> list:
        v = self.vrm
        merged: dict[int, np.ndarray] = {}
        for bind in binds:
            mi = int(bind.get("mesh", -1))
            ti = int(bind.get("index", -1))
            weight = float(bind.get("weight", 100.0)) / 100.0
            mesh = self.meshes.get(mi)
            if mesh is None or ti < 0:
                continue
            start = 0
            for vao, targets in mesh.morph_chunks:
                accessor = targets[ti] if ti < len(targets) else None
                count = v.gltf["accessors"][vao]["count"]
                if accessor is not None:
                    delta = v.glb.accessor(accessor).astype(np.float64)
                    if delta.shape != (count, 3) or not np.isfinite(delta).all():
                        raise ValueError("形态键顶点数量或位移数据异常")
                    if getattr(v, "mirrored", False):
                        delta[:, 0] *= -1.0
                    delta *= self.scale * weight
                    rot = self.vertex_rot.get(mi)
                    if rot is not None:
                        delta = np.einsum("nij,nj->ni", rot[start:start+count], delta)
                    for i in np.flatnonzero(np.abs(delta).sum(axis=1) >= 1e-9):
                        gi = mesh.vertex_offset + start + int(i)
                        if gi in merged:
                            merged[gi] = merged[gi] + delta[i]
                        else:
                            merged[gi] = delta[i].copy()
                start += count
        return sorted(merged.items())

    # ---------------------------------------------------------------- material
    def _material_offsets(self, mat_values) -> list:
        v = self.vrm
        # One PMX material morph entry per material. Multiple VRM properties
        # for the same material must be merged, otherwise MMD only applies the
        # last offset.
        acc: dict[int, dict] = {}
        cache: dict[int, dict] = {}
        for mv in mat_values:
            mat_name = mv.get("materialName", "")
            prop = mv.get("propertyName", "_Color")
            target = mv.get("targetValue", [1, 1, 1, 1])
            pmx_idx = self.material_name_map.get(mat_name)
            if pmx_idx is None:
                continue
            if pmx_idx not in cache:
                cache[pmx_idx] = self._base_values(v, mat_name)
            base = cache[pmx_idx]
            tgt = np.array([float(x) for x in target], dtype=np.float64)
            if tgt.size < 4:
                tgt = np.pad(tgt, (0, 4 - tgt.size), constant_values=0.0)

            a = acc.setdefault(pmx_idx, {
                "diffuse": np.zeros(4),
                "ambient": np.zeros(3),
                "edge": np.zeros(4),
                "outline_target": None,
            })

            if prop == "_Color":
                a["diffuse"] = tgt[:4] - base["diffuse"]
                if len(target) < 4:
                    a["diffuse"][3] = 0.
            elif prop == "_OutlineColor" and base["outlined"]:
                a["edge"][:3] = tgt[:3] - base["outline"][:3]
                if len(target) >= 4:
                    a["outline_target"] = tgt[3]
            elif prop == "_EmissionColor":
                # PMX materials have no emission channel. MMD's ambient
                # (環境色) is the closest additive colour term, so map the
                # emission delta there. RGB only: MToon's emission alpha is
                # not a visibility flag (many targets store alpha 0).
                delta = tgt[:3] - base["emission"][:3]
                if np.abs(delta).sum() < 1e-9:
                    continue
                a["ambient"] += delta
            # Other MToon properties (rim, shade) are not exposed by
            # PMX material morphs and are intentionally ignored.

        out = []
        for pmx_idx in sorted(acc):
            a = acc[pmx_idx]
            base = cache[pmx_idx]
            if base["outlined"]:
                # Explicit outline keys are absolute, not a second multiplier.
                # Resolve after collecting both properties, regardless of order.
                if a["outline_target"] is not None:
                    a["edge"][3] = a["outline_target"] - base["edge_alpha"]
                else:
                    a["edge"][3] = base["outline"][3] * a["diffuse"][3]
            if (np.abs(a["diffuse"]).sum() < 1e-9
                    and np.abs(a["ambient"]).sum() < 1e-9
                    and np.abs(a["edge"]).sum() < 1e-9):
                continue
            out.append((
                pmx_idx, 1,                      # calc mode: add
                a["diffuse"],
                np.zeros(3), 0.0, a["ambient"],
                a["edge"],
                0.0,
                np.zeros(4), np.zeros(4), np.zeros(4),
            ))
        return out

    def _base_values(self, v, mat_name: str) -> dict:
        props = v.material_props(mat_name)
        vp = props.get("vectorProperties", {}) or {}
        color = vp.get("_Color") or [1, 1, 1, 1]
        outline = np.array(vp.get("_OutlineColor") or [0, 0, 0, 1], dtype=np.float64)
        emission = vp.get("_EmissionColor")
        if emission is None:
            # GLB fallback for materials without VRM materialProperties.
            emission = [0.0, 0.0, 0.0, 1.0]
            for mat in v.materials:
                if mat.get("name") == mat_name and mat.get("emissiveFactor"):
                    ef = mat["emissiveFactor"]
                    emission = [float(ef[0]), float(ef[1]), float(ef[2]), 1.0]
                    break
        return {
            "diffuse": np.array([float(x) for x in color[:4]], dtype=np.float64),
            "emission": np.array([float(x) for x in emission[:4]], dtype=np.float64),
            "outlined": has_outline(props),
            "outline": outline,
            "edge_alpha": outline[3] * (color[3] if mat_name in self.alpha_animated else 1.),
        }
