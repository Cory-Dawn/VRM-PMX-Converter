"""End-to-end PMX checks for clothing switches and detached accessory anchors."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from dev.test_reverse import fixture
from vrm2pmx.convert import Converter, ConvertOptions
from vrm2pmx.pmx import PMXBone, read_pmx
from vrm2pmx.reverse import Writer, build
from vrm2pmx.skeleton import F_TAIL_INDEX
from vrm2pmx.validate import validate


def outfit_fixture(folder, body=0, edge=0, target=1, outline=.8, mixed=False, reverse=False):
    m = fixture()
    # Give the side branch an earlier node index than the next torso bone.
    m.bones.insert(0, PMXBone(name="Anchor", parent=2, position=np.array([0., 9.4, 0.])))
    child = len(m.bones)
    m.bones.append(PMXBone(name="Ribbon", parent=0, position=np.array([4., 9., -2.])))
    m.bones.append(PMXBone(name="RibbonTip", parent=child, position=np.array([4., 8., -2.])))
    for vertex in m.vertices:
        vertex.bones = [6, 7]
    mat = m.materials[0]
    mat.flags |= 16
    mat.edge_size = 1
    mat.edge_color = (.2, .3, .4, edge)
    mat.diffuse = (1, 1, 1, body)
    w = Writer(folder, [])
    build(w, m, 14, False, "Switch", "test")
    w.ext["secondaryAnimation"]["boneGroups"] = [dict(bones=[child])]
    values = [dict(materialName="skin", propertyName="_Color", targetValue=[1, 1, 1, target]),
              dict(materialName="skin", propertyName="_OutlineColor", targetValue=[.4, .5, .6, outline])]
    binds = [dict(mesh=0, index=0, weight=50)] if mixed else []
    w.ext["blendShapeMaster"]["blendShapeGroups"] = [
        dict(name="Outfit", binds=binds, materialValues=values[::-1] if reverse else values)]
    return w


class OutfitTailTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def convert(self, writer, physics=False):
        source = self.folder / "Switch.vrm"
        writer.save(source)
        rep = Converter(ConvertOptions(export_physics=physics, auto_morphs=False)).convert(str(source))
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(validate(rep.out_pmx), [])
        return read_pmx(rep.out_pmx)

    def test_show_hide_and_partial_alpha_in_either_order(self):
        for body, edge, target, outline in [(0, 0, 1, .8), (1, .75, 0, 0), (0, 1, 1, .65), (1, 1, .4, .3)]:
            for reverse in (False, True):
                with self.subTest(body=body, edge=edge, target=target, reverse=reverse):
                    pm = self.convert(outfit_fixture(self.folder, body, edge, target, outline, reverse=reverse))
                    base = pm.materials[0]
                    self.assertTrue(base.flags & 16)
                    self.assertGreater(base.edge_size, 0)
                    switch, = pm.morphs
                    self.assertEqual(switch.type, 8)
                    off, = switch.offsets
                    self.assertEqual(off[:2], (0, 1))
                    for t in (0, .5, 1, 0):
                        self.assertAlmostEqual(base.diffuse[3]+t*off[2][3], body*(1-t)+target*t, places=6)
                        self.assertAlmostEqual(base.edge_color[3]+t*off[6][3],
                                               body*edge*(1-t)+outline*t, places=6)
                    np.testing.assert_allclose(np.array(base.edge_color[:3])+off[6][:3], [.4, .5, .6])

    def test_outline_only(self):
        w = outfit_fixture(self.folder, body=1, edge=0)
        w.ext["blendShapeMaster"]["blendShapeGroups"][0]["materialValues"].pop(0)
        pm = self.convert(w)
        off, = pm.morphs[0].offsets
        self.assertEqual(off[2][3], 0)
        self.assertAlmostEqual(off[6][3], .8)

    def test_mixed_slider(self):
        pm = self.convert(outfit_fixture(self.folder, mixed=True))
        group = next(m for m in pm.morphs if m.name == "Outfit")
        self.assertEqual(group.type, 0)
        parts = {pm.morphs[i].type: pm.morphs[i] for i, weight in group.offsets if weight == 1}
        self.assertTrue(parts[1].offsets)
        self.assertAlmostEqual(parts[8].offsets[0][6][3], .8)
        visible = [pm.morphs[i].name for frame in pm.display_frames for kind, i in frame["items"] if kind == 1]
        self.assertEqual(visible, ["Outfit"])

    def test_weighted_hub_and_weighted_strand(self):
        w = outfit_fixture(self.folder)
        nodes = w.doc["nodes"]
        child = nodes[0]["children"][0]
        # Give the hub and the strand real skin influence.
        prim = w.doc["meshes"][0]["primitives"][0]
        joints = np.tile([0, child, 0, 0], (201, 1))
        prim["attributes"]["JOINTS_0"] = w.add(joints, "VEC4", 5123)
        nodes[0]["children"].append(len(nodes))
        w.ext["secondaryAnimation"]["boneGroups"][0]["bones"].append(len(nodes))
        nodes.append(dict(name="Ribbon2", translation=[1., 0., 0.]))
        pm = self.convert(w)
        b = {bone.name: bone for bone in pm.bones}
        self.assertLess(np.linalg.norm(b["Anchor"].tail_offset), .1)
        np.testing.assert_allclose(b["Ribbon"].position + b["Ribbon"].tail_offset,
                                   b["RibbonTip"].position, atol=1e-5)

    def test_anchor_does_not_shorten_spine_or_connect_to_ribbon(self):
        for physics in (False, True):
            w = outfit_fixture(self.folder)
            pm = self.convert(w, physics=physics)
            b = {bone.name: bone for bone in pm.bones}
            for start, end in [("上半身", "上半身2"), ("上半身2", "首"), ("Ribbon", "RibbonTip")]:
                np.testing.assert_allclose(b[start].position+b[start].tail_offset, b[end].position, atol=1e-5)
            self.assertEqual(pm.bones[b["Anchor"].parent].name, "上半身")
            self.assertEqual(pm.bones[b["Ribbon"].parent].name, "Anchor")
            self.assertFalse(b["Anchor"].flags & F_TAIL_INDEX)
            self.assertTrue(0 < np.linalg.norm(b["Anchor"].tail_offset) < .1)
            self.assertTrue(b["左足IK親"].flags & F_TAIL_INDEX)
            self.assertEqual(pm.bones[b["左足IK親"].tail_bone].name, "左足ＩＫ")
            self.assertEqual(bool(pm.rigid_bodies), physics)
