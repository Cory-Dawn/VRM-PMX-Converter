"""PMX rest skeleton -> normalized VRM 0 humanoid (in PMX space)."""
import re
import unicodedata
import numpy as np
from .skeleton import HUMANOID_MAP, FINGER_MAP, FINGER_SEG


def key(s):
    return re.sub(r"[\s._\-]", "", unicodedata.normalize("NFKC", s).lower())


def identify(bones):
    names = {}
    for field in ("name", "name_en"):
        for i, b in enumerate(bones):
            names.setdefault(key(getattr(b, field)), i)
    human = {}

    def match(role, *aliases):
        for alias in (*aliases, role):
            i = names.get(key(alias))
            if i is not None and i not in human.values():
                human[role] = i
                break

    for role, (jp, _) in HUMANOID_MAP.items():
        if not role.startswith(("left", "right")):
            match(role, jp, {"head": "头", "neck": "脖子", "hips": "pelvis",
                             "spine": "upper body"}.get(role, role))
    for side, prefix, suffix in (("left", "左", "L"), ("right", "右", "R")):
        for role, (jp, _) in HUMANOID_MAP.items():
            if not role.startswith(side):
                continue
            part = role[len(side):]
            alias = {"ひじ": "肘", "ひざ": "膝", "つま先": "足先", "目": "眼"}.get(jp, jp)
            en = {"UpperArm": "arm", "LowerArm": "elbow", "Hand": "wrist",
                  "UpperLeg": "leg", "LowerLeg": "knee", "Foot": "ankle"}.get(part, part)
            match(role, prefix+jp, prefix+alias, part+suffix, en+suffix, side+en)
        for finger, jp in FINGER_MAP.items():
            for segment in ("Proximal", "Intermediate", "Distal"):
                role = finger+segment
                n = str(FINGER_SEG[role])
                match(side+role, prefix+jp+n, prefix+jp.replace("人指", "人差指")+n, role+suffix)
    required = set(HUMANOID_MAP) - {"upperChest", "chest", "neck", "leftEye", "rightEye",
                                    "leftShoulder", "rightShoulder", "leftToes", "rightToes"}
    missing = sorted(required - human.keys())
    if missing:
        raise ValueError("无法识别必需的人体骨骼，请检查骨名：" + ", ".join(missing))
    return human


def align(v, sign):
    length = np.linalg.norm(v)
    if length < 1e-7 or sign*v[0] < -0.01:
        raise ValueError("手臂骨骼方向异常，请检查左右骨骼及绑定姿态")
    a = v / length
    b = np.array([sign, 0., 0.])
    x, y, z = np.cross(a, b)
    k = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    return np.eye(3) + k + k @ k / (1 + a @ b)


class Rig:
    def __init__(self, model):
        bones = model.bones
        h = self.human = identify(bones)
        old = self.old = np.array([b.position for b in bones])
        parents = self.parents = [b.parent if 0 <= b.parent < len(bones) else -1 for b in bones]
        parents[h["hips"]] = -1

        def chain(*roles):
            ids = [h[r] for r in roles if r in h]
            for parent, child in zip(ids, ids[1:]):
                parents[child] = parent

        torso = ("hips", "spine", "chest", "upperChest")
        chain(*torso, "neck", "head")
        self.remap = {}
        transforms = {}
        for side, prefix, sign in (("left", "左", 1), ("right", "右", -1)):
            chain("head", side+"Eye")
            chain(*torso, *(side+p for p in ("Shoulder", "UpperArm", "LowerArm", "Hand")))
            chain("hips", *(side+p for p in ("UpperLeg", "LowerLeg", "Foot", "Toes")))
            for f in FINGER_MAP:
                chain(side+"Hand", *(side+f+p for p in ("Proximal", "Intermediate", "Distal")))
            for i, bone in enumerate(bones):
                for name, part in (("足D", "UpperLeg"), ("ひざD", "LowerLeg"),
                                   ("足首D", "Foot"), ("足先EX", "Toes")):
                    if key(bone.name) == key(prefix+name) and i not in h.values():
                        self.remap[i] = h.get(side+part, h[side+"Foot"])
                        parents[i] = self.remap[i]
            u, l, w = [h[side+p] for p in ("UpperArm", "LowerArm", "Hand")]
            ru = align(old[l]-old[u], sign)
            rl = align(old[w]-old[l], sign)
            transforms[u] = (ru, old[u] - ru @ old[u])
            transforms[l] = (rl, old[u] + ru @ (old[l]-old[u]) - rl @ old[l])

        children = self.children = [[] for _ in bones]
        queue = []
        for i, p in enumerate(parents):
            if p < 0:
                queue.append(i)
            else:
                children[p].append(i)
        self.rot = np.empty((len(bones), 3, 3))
        self.shift = np.empty_like(old, dtype=float)
        for i in queue:
            p = parents[i]
            if i in transforms:
                self.rot[i], self.shift[i] = transforms[i]
            elif p >= 0:
                self.rot[i], self.shift[i] = self.rot[p], self.shift[p]
            else:
                self.rot[i], self.shift[i] = np.eye(3), 0
            queue.extend(children[i])
        if len(queue) != len(bones):
            raise ValueError("骨骼父子关系存在循环")
        self.pos = np.einsum("ijk,ik->ij", self.rot, old) + self.shift

    def skin(self, vertices):
        count = len(vertices)
        joints = np.zeros((count, 4), np.uint16)
        weights = np.zeros((count, 4), np.float32)
        fallback = 0
        for i, v in enumerate(vertices):
            ws = v.weights
            if v.weight_type in (1, 3):
                ws = [ws[0], 1-ws[0]]
            merged = {}
            for j, w in zip(v.bones, ws):
                if 0 <= j < len(self.pos) and w > 0:
                    j = self.remap.get(j, j)
                    merged[j] = merged.get(j, 0.) + w
            if not merged:
                fallback += 1
                merged[self.human["hips"]] = 1.
            for k, (j, w) in enumerate(merged.items()):
                joints[i, k], weights[i, k] = j, w
        weights /= weights.sum(axis=1, keepdims=True)
        rot = np.einsum("ik,ikab->iab", weights, self.rot[joints])
        delta = np.einsum("ik,ika->ia", weights, self.shift[joints])
        pos = np.einsum("ijk,ik->ij", rot, [v.position for v in vertices]) + delta
        normal = np.einsum("ijk,ik->ij", rot, [v.normal for v in vertices])
        length = np.linalg.norm(normal, axis=1)
        normal[length < 1e-8] = (0, 1, 0)
        normal /= np.linalg.norm(normal, axis=1)[:, None]
        return pos, normal, joints, weights, rot, fallback
