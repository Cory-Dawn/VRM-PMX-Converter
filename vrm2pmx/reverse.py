"""Standalone PMX -> VRM 0.x conversion."""
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from .pmx import read_pmx
from .reverse_rig import Rig, key
from .vrm import VRM
from .vrm_writer import Writer

PRESETS = {
    "a": ("あ", "a", "vrc.v_aa"), "i": ("い", "i", "vrc.v_ih"),
    "u": ("う", "u", "vrc.v_ou"), "e": ("え", "e", "vrc.v_e"), "o": ("お", "o", "vrc.v_oh"),
    "blink": ("まばたき", "瞬き", "blink", "眨眼"),
    "blink_l": ("ウィンク", "ウィンク左", "blink_l", "eyeBlinkLeft"),
    "blink_r": ("ウィンク右", "blink_r", "eyeBlinkRight"),
    "joy": ("joy", "笑い", "にこり"), "angry": ("angry", "怒り"),
    "sorrow": ("sorrow", "悲しい", "困る"), "fun": ("fun", "楽しい"),
}


def unique(name, used):
    result = name
    i = 1
    while result in used:
        result = f"{name}.{i:03}"
        i += 1
    used.add(result)
    return result


def expressions(writer, model, rot, factor):
    targets, groups, names = [], [], []
    used, aliases = set(), {}
    skipped = Counter()
    for m in model.morphs:
        if m.type != 1 or not m.offsets:
            continue
        idx, delta = zip(*m.offsets)
        ids, inverse = np.unique(idx, return_inverse=True)
        if ids[0] < 0 or ids[-1] >= len(rot):
            raise ValueError(f"表情 {m.name} 顶点索引越界")
        values = np.zeros((len(ids), 3))
        np.add.at(values, inverse, delta)
        values = np.einsum("ijk,ik->ij", rot[ids], values) * factor
        acc = writer.add(values, "VEC3", bounds=True, sparse=(len(rot), ids))
        targets.append({"POSITION": acc})
        names.append(unique(m.name or f"Morph{len(targets)}", used))
    # Group morphs use VRM binds to reuse existing vertex targets.
    indices = {i: n for n, i in enumerate(i for i, m in enumerate(model.morphs)
                                         if m.type == 1 and m.offsets)}

    def expand(i, stack):
        if i in indices:
            return {indices[i]: 1.}
        if i in stack or not 0 <= i < len(model.morphs) or len(stack) > 32:
            raise ValueError("组合表情引用无效或有循环")
        m = model.morphs[i]
        if m.type != 0:
            return {}
        result = Counter()
        for j, w in m.offsets:
            for t, value in expand(j, stack | {i}).items():
                result[t] += w * value
        return result

    used.clear()
    for i, m in enumerate(model.morphs):
        binds = [dict(mesh=0, index=t, weight=100*min(1., w)) for t, w in expand(i, set()).items() if w > 0]
        if not binds:
            skipped[m.type] += 1
            continue
        name = unique(m.name or f"Morph{i}", used)
        groups.append(dict(name=name, presetName="unknown", binds=binds, materialValues=[], isBinary=False))
        for alias in (name, m.name_en):
            aliases.setdefault(key(alias), groups[-1])
    for preset, candidates in PRESETS.items():
        for alias in candidates:
            g = aliases.get(key(alias))
            if g and g["presetName"] == "unknown":
                g["presetName"] = preset
                break
    presets = {g["presetName"]: g for g in groups}
    if "blink" not in presets and {"blink_l", "blink_r"} <= presets.keys():
        groups.append(dict(name=unique("Blink", used), presetName="blink", isBinary=False,
                           binds=presets["blink_l"]["binds"] + presets["blink_r"]["binds"], materialValues=[]))
    missing = [p for p in ("a", "i", "u", "e", "o", "blink") if not any(g["presetName"] == p for g in groups)]
    if missing:
        writer.warnings.append("未匹配表情预设：" + ", ".join(missing))
    if skipped:
        writer.warnings.append(f"跳过 {sum(skipped.values())} 个空表情或非顶点表情")
    writer.ext["blendShapeMaster"] = dict(blendShapeGroups=groups)
    return targets, names


def springs(model, rig, scale):
    """Approximate PMX chains with spring roots, using collision masks and fixed body spheres."""
    dynamic, fixed, groups, colliders = {}, [], [], []
    protected = set(rig.human.values())
    for i in protected.copy():
        while rig.parents[i] >= 0:
            i = rig.parents[i]
            protected.add(i)
    for r in model.rigid_bodies:
        j = r.bone
        if not 0 <= j < len(rig.pos):
            continue
        if r.mode:
            if j not in protected:
                dynamic[j] = r
        else:
            # VRM 0 extension offsets use Unity coordinates (Z reversed from glTF).
            off = rig.rot[j] @ (r.position-rig.old[j]) * [-1, 1, -1] / scale
            radius = (min(r.size) if r.shape == 1 else r.size[0]) / scale
            if radius > 0:
                fixed.append(r)
                colliders.append(dict(node=j, colliders=[dict(offset=dict(zip("xyz", off)), radius=radius)]))
    for j, r in dynamic.items():
        p = rig.parents[j]
        while p >= 0 and p not in dynamic:
            p = rig.parents[p]
        if p >= 0:
            continue
        masks = [k for k, c in enumerate(fixed) if 0 <= c.group < 16 and 0 <= r.group < 16
                 and not (c.no_collide & (1 << r.group) or r.no_collide & (1 << c.group))]
        drag = float(np.clip(.2 + .45*r.angular_damping, .15, .75))
        groups.append(dict(comment=r.name, bones=[j], center=-1, colliderGroups=masks,
                           stiffiness=1.2 + drag, dragForce=drag, gravityDir=dict(x=0, y=-1, z=0),
                           gravityPower=0 if r.linear_damping >= .999 else .08,
                           hitRadius=float(np.clip(r.size[0]/scale, .001, .05))))
    return dict(boneGroups=groups, colliderGroups=colliders)


def build(writer, model, scale, physics, title, author):
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("缩放倍数必须是正数")
    if not model.vertices or not len(model.faces) or len(model.bones) > 65535:
        raise ValueError("模型缺少网格或骨骼数超限")
    if model.faces.min() < 0 or model.faces.max() >= len(model.vertices):
        raise ValueError("三角面顶点索引越界")
    rig = Rig(model)
    pos, normal, joints, weights, rot, fallback = rig.skin(model.vertices)
    if fallback:
        writer.warnings.append(f"{fallback} 个顶点缺少有效权重，已绑定到 hips")
    if any(v.weight_type in (3, 4) for v in model.vertices):
        writer.warnings.append("SDEF/QDEF 已近似为线性蒙皮")
    factor = np.array([-1., 1., 1.])/scale
    doc, ext = writer.doc, writer.ext
    nodes = doc["nodes"] = []
    roots = doc["scenes"][0]["nodes"]
    used = {"Body"}
    for i, bone in enumerate(model.bones):
        p = rig.parents[i]
        local = rig.pos[i] - (rig.pos[p] if p >= 0 else 0)
        node = dict(name=unique(bone.name or f"Bone{i}", used), translation=(local*factor).tolist())
        if rig.children[i]:
            node["children"] = rig.children[i]
        if p < 0:
            roots.append(i)
        nodes.append(node)
    count = len(nodes)
    skeleton = count + 1
    doc["scenes"][0]["nodes"] = [skeleton, count]
    nodes.append(dict(name="Body", mesh=0, skin=0))
    nodes.append(dict(name=unique("Armature", used), children=roots))
    ibm = np.tile(np.eye(4), (count, 1, 1))
    ibm[:, 3, :3] = -rig.pos*factor  # glTF stores matrices column-major
    doc["skins"] = [dict(skeleton=skeleton, joints=list(range(count)), inverseBindMatrices=writer.add(ibm, "MAT4", target=None))]
    attrs = dict(POSITION=writer.add(pos*factor, "VEC3", bounds=True),
                 NORMAL=writer.add(normal*[-1, 1, 1], "VEC3"),
                 TEXCOORD_0=writer.add([v.uv for v in model.vertices], "VEC2"),
                 JOINTS_0=writer.add(joints, "VEC4", 5123), WEIGHTS_0=writer.add(weights, "VEC4"))
    targets, names = expressions(writer, model, rot, factor)
    mesh = dict(name="Body", primitives=[])
    doc["meshes"] = [mesh]
    if targets:
        mesh.update(extras=dict(targetNames=names), weights=[0]*len(names))
    start, used = 0, set()
    for m in model.materials:
        if not m.surface_count:
            continue
        if m.surface_count < 0 or m.surface_count % 3:
            raise ValueError(f"材质 {m.name} 面数无效")
        end = start + m.surface_count
        faces = model.faces[start:end].reshape(-1, 3)[:, [0, 2, 1]].flatten()
        start = end
        prim = dict(attributes=attrs, indices=writer.add(faces, "SCALAR", 5125, target=34963),
                    material=len(doc["materials"]))
        if targets:
            prim.update(targets=targets, extras=dict(targetNames=names))
        mesh["primitives"].append(prim)
        writer.material(m, model.textures, unique(m.name or "Material", used))
    if start != len(model.faces):
        raise ValueError("材质面数与三角面总数不匹配")
    ext["meta"] = dict(title=title, version="1.0", author=author or "Unknown", contactInformation="",
                       reference="", texture=-1, allowedUserName="OnlyAuthor",
                       violentUssageName="Disallow", sexualUssageName="Disallow",
                       commercialUssageName="Disallow", otherPermissionUrl="", licenseName="Redistribution_Prohibited",
                       otherLicenseUrl="")
    ext["humanoid"] = dict(humanBones=[dict(bone=k, node=v, useDefaultValues=True) for k,v in rig.human.items()],
                           armStretch=.05, legStretch=.05, upperArmTwist=.5, lowerArmTwist=.5,
                           upperLegTwist=.5, lowerLegTwist=.5, feetSpacing=0, hasTranslationDoF=False)
    ext["firstPerson"] = dict(firstPersonBone=rig.human["head"], firstPersonBoneOffset=dict(x=0,y=.06,z=.06),
                              meshAnnotations=[dict(mesh=0, firstPersonFlag="Auto")], lookAtTypeName="Bone")
    for direction in ("HorizontalInner", "HorizontalOuter", "VerticalDown", "VerticalUp"):
        ext["firstPerson"]["lookAt"+direction] = dict(curve=[0,0,0,1,1,1,1,0], xRange=90, yRange=10)
    ext["secondaryAnimation"] = springs(model, rig, scale) if physics else dict(boneGroups=[], colliderGroups=[])
    if ext["secondaryAnimation"]["boneGroups"]:
        writer.warnings.append("SpringBone 为刚体链近似，不保留 Bullet 关节约束")


def convert_pmx(source, opt, author=""):
    source = Path(source).resolve()
    model = read_pmx(str(source))
    name = opt.model_name or source.stem
    folder = (Path(opt.out_dir) if opt.out_dir else source.parent) / name
    output = folder / (name+".vrm")
    if not opt.overwrite and output.exists():
        raise FileExistsError(f"目标文件已存在：{output}，请指定新的输出目录")
    warnings = []
    writer = Writer(source.parent, warnings)
    build(writer, model, opt.scale, opt.export_physics, model.name or name, author)
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, suffix=".vrm", delete=False) as f:
        temp = Path(f.name)
    try:
        writer.save(temp)
        vrm = VRM(str(temp))
        if vrm.vertex_count != len(model.vertices) or len(vrm.materials) != len(writer.doc["materials"]):
            raise ValueError("VRM 回读自检失败")
        if opt.overwrite:
            temp.replace(output)
        else:
            temp.rename(output)
    finally:
        temp.unlink(missing_ok=True)
    summary = (f"顶点 {vrm.vertex_count}  人体骨骼 {len(vrm.humanoid)}  表情 {len(vrm.blendshapes)}  "
               f"材质 {len(vrm.materials)}  贴图 {len(vrm.textures)}  弹簧组 {len(vrm.spring_groups)}")
    return str(output), summary, warnings
