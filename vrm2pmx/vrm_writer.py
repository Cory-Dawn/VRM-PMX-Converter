"""Binary glTF writer for VRM 0.x. All buffers and textures are embedded."""
import io
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image


class Writer:
    def __init__(self, folder, warnings):
        self.folder = Path(folder).resolve()
        self.warnings = warnings
        self.cache = {}
        self.data = bytearray()
        self.ext = dict(exporterVersion="VRM2PMX reverse", specVersion="0.0", materialProperties=[])
        self.doc = dict(asset={"version": "2.0"}, extensionsUsed=["VRM"], extensions={"VRM": self.ext},
                        accessors=[], bufferViews=[], materials=[], scene=0, scenes=[{"nodes": []}])

    def view(self, data, target=None):
        views = self.doc["bufferViews"]
        v = dict(buffer=0, byteOffset=len(self.data), byteLength=len(data))
        if target:
            v["target"] = target
        views.append(v)
        self.data.extend(data)
        self.data.extend(b"\0" * (-len(self.data) % 4))
        return len(views)-1

    def add(self, values, kind, component=5126, bounds=False, sparse=None, target=34962):
        data = np.asarray(values, {5126: "<f4", 5125: "<u4", 5123: "<u2"}[component])
        if not np.isfinite(data).all():
            raise ValueError("模型含有非有限数值")
        acc = dict(componentType=component, type=kind, count=len(data))
        if bounds:
            lo, hi = data.min(axis=0), data.max(axis=0)
            if sparse is not None and len(data) < sparse[0]:
                lo, hi = np.minimum(lo, 0), np.maximum(hi, 0)
            acc.update(min=lo.tolist(), max=hi.tolist())
        if sparse is not None:
            count, indices = sparse
            iv = self.view(np.asarray(indices, "<u4").tobytes())
            acc.update(count=count, sparse=dict(count=len(indices),
                       indices=dict(bufferView=iv, componentType=5125),
                       values=dict(bufferView=self.view(data.tobytes()))))
        else:
            acc["bufferView"] = self.view(data.tobytes(), target)
        self.doc["accessors"].append(acc)
        return len(self.doc["accessors"])-1

    def save(self, path):
        self.doc["buffers"] = [dict(byteLength=len(self.data))]
        js = json.dumps(self.doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        js += b" " * (-len(js) % 4)
        with open(path, "wb") as f:
            f.write(struct.pack("<4sIII4s", b"glTF", 2, 28+len(js)+len(self.data), len(js), b"JSON"))
            f.write(js)
            f.write(struct.pack("<I4s", len(self.data), b"BIN\0"))
            f.write(self.data)

    def texture(self, name):
        if name in self.cache:
            return self.cache[name]
        result = None, False
        try:
            relative = Path(name.replace("\\", "/"))
            if relative.anchor or ":" in name:
                raise ValueError("需要模型目录内的相对路径")
            path = (self.folder / relative).resolve()
            if not path.is_relative_to(self.folder):
                raise ValueError("贴图超出模型目录")
            with Image.open(path) as im:
                im.load()
                alpha = ("A" in im.getbands() or "transparency" in im.info) and (
                    im.convert("RGBA").getchannel("A").getextrema()[0] < 255)
                if im.format in ("PNG", "JPEG") and im.mode in ("RGB", "RGBA"):
                    raw = path.read_bytes()
                    mime = Image.MIME[im.format]
                else:
                    buf = io.BytesIO()
                    im.convert("RGBA").save(buf, "PNG")
                    raw, mime = buf.getvalue(), "image/png"
            images = self.doc.setdefault("images", [])
            textures = self.doc.setdefault("textures", [])
            result = len(textures), alpha
            textures.append(dict(source=len(images)))
            images.append(dict(name=path.stem, bufferView=self.view(raw), mimeType=mime))
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            self.warnings.append(f"跳过贴图 {name}（{exc}）")
        self.cache[name] = result
        return result

    def material(self, m, textures, name):
        color = np.clip(m.diffuse, 0, 1).tolist()
        pbr = dict(baseColorFactor=color, metallicFactor=0, roughnessFactor=1)
        tex, alpha = self.texture(textures[m.texture]) if 0 <= m.texture < len(textures) else (None, False)
        maps = {}
        if tex is not None:
            pbr["baseColorTexture"] = dict(index=tex)
            maps.update(_MainTex=tex, _ShadeTexture=tex)
        if m.sphere_mode == 2 and 0 <= m.sphere_texture < len(textures):
            sphere, _ = self.texture(textures[m.sphere_texture])
            if sphere is not None:
                maps["_SphereAdd"] = sphere
        mode = 2 if color[3] < .999 else int(alpha)
        double = bool(m.flags & 1)
        outline = bool(m.flags & 16 and m.edge_size > 0)
        self.doc["materials"].append(dict(name=name, doubleSided=double, pbrMetallicRoughness=pbr,
                                           alphaMode=["OPAQUE", "MASK", "BLEND"][mode]))
        floats = dict(_BlendMode=mode, _CullMode=0 if double else 2, _Cutoff=.5, _MToonVersion=38,
                      _SrcBlend=5 if mode == 2 else 1, _DstBlend=10 if mode == 2 else 0,
                      _ZWrite=int(mode != 2), _OutlineCullMode=1, _OutlineWidthMode=int(outline),
                      _OutlineWidth=.1*m.edge_size if outline else 0, _OutlineScaledMaxDistance=1,
                      _ShadeShift=0, _ShadeToony=.8, _IndirectLightIntensity=.1, _ReceiveShadowRate=1,
                      _ShadingGradeRate=1, _LightColorAttenuation=0, _RimFresnelPower=1)
        vectors = dict(_Color=color, _ShadeColor=[c*.8 for c in color[:3]]+[1],
                       _MainTex=[0, 0, 1, 1], _ShadeTexture=[0, 0, 1, 1],
                       _OutlineColor=list(m.edge_color), _EmissionColor=[0, 0, 0, 1])
        keywords = {}
        if outline:
            keywords.update(MTOON_OUTLINE_WIDTH_WORLD=True, MTOON_OUTLINE_COLOR_FIXED=True)
        if mode:
            keywords["_ALPHATEST_ON" if mode == 1 else "_ALPHABLEND_ON"] = True
        self.ext["materialProperties"].append(dict(
            name=name, shader="VRM/MToon", renderQueue=[2000, 2450, 3000][mode],
            floatProperties=floats, vectorProperties=vectors, textureProperties=maps,
            keywordMap=keywords, tagMap=dict(RenderType=["Opaque", "TransparentCutout", "Transparent"][mode])))
