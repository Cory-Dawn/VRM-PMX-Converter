"""Run with python -m unittest dev.test_reverse. No external models needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from vrm2pmx.convert import ConvertOptions
from vrm2pmx.pmx import (PMXBone, PMXMaterial, PMXModel, PMXMorph, PMXVertex,
                          read_pmx, write_pmx)
from vrm2pmx.reverse import convert_pmx
from vrm2pmx.vrm import VRM


def fixture():
    m = PMXModel(name="fixture", idx_vertex=1)
    for name in ("下半身", "上半身", "上半身２", "首", "頭"):
        m.bones.append(PMXBone(name=name, position=np.array([0, 8+len(m.bones), 0])))
    for sign, side in ((1, "左"), (-1, "右")):
        for name, x, y in (("腕", 2, 10), ("ひじ", 4, 8), ("手首", 6, 6),
                           ("足", 1, 7), ("ひざ", 1, 4), ("足首", 1, 1)):
            m.bones.append(PMXBone(name=side+name, position=np.array([sign*x, y, 0])))
    m.vertices = [PMXVertex(np.array([i/32, 7, 0]), np.array([0, 0, -1]), np.zeros(2),
                            bones=[5, 6], weights=[.5], weight_type=1) for i in range(201)]
    m.faces = np.array([0, 1, 200])
    m.materials = [PMXMaterial(name="skin", surface_count=3, texture=0)]
    m.textures = ["missing.png"]
    m.morphs = [PMXMorph(name="あ", offsets=[(200, [1, 0, 0])]),
                PMXMorph(name="group", type=0, offsets=[(0, .5)])]
    return m


class ReverseTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"fixture.pmx"
        self.opt = ConvertOptions(export_physics=False, overwrite=False)
        self.model = fixture()

    def test_roundtrip(self):
        write_pmx(self.model, self.path)
        path, _, warnings = convert_pmx(self.path, self.opt, "tester")
        self.assertTrue(any("missing.png" in w for w in warnings))
        v = VRM(path)
        self.assertEqual(v.ext["meta"]["author"], "tester")
        self.assertEqual(v.meshes[0].primitives[0].indices.tolist(), [0, 200, 1])
        self.assertEqual(v.blendshapes[0]["presetName"], "a")
        self.assertEqual(v.blendshapes[1]["binds"][0]["weight"], 50.)
        self.assertFalse(v.spring_groups)
        target = v.gltf["meshes"][0]["primitives"][0]["targets"][0]["POSITION"]
        self.assertAlmostEqual(np.linalg.norm(v.glb.accessor(target)[200]), 1/14)
        self.assertTrue(np.allclose(v.meshes[0].weights.sum(axis=1), 1))
        for side in ("left", "right"):
            arm = [v.world[v.humanoid[side+part], :3, 3] for part in ("UpperArm", "LowerArm", "Hand")]
            self.assertTrue(np.allclose(np.diff(arm, axis=0)[:, 1:], 0))
        with self.assertRaises(FileExistsError):
            convert_pmx(self.path, self.opt)

    def test_unsigned_short(self):
        self.model.idx_vertex = 2
        self.model.faces[2] = 50000
        write_pmx(self.model, self.path)
        self.assertEqual(read_pmx(self.path).faces[2], 50000)
        with self.assertRaisesRegex(ValueError, "越界"):
            convert_pmx(self.path, self.opt)

    def test_missing_hand(self):
        self.model.bones[7].name = "unmapped"
        write_pmx(self.model, self.path)
        with self.assertRaisesRegex(ValueError, "leftHand"):
            convert_pmx(self.path, self.opt)
        self.assertFalse(list(self.path.parent.rglob("*.vrm")))

    def test_circular_group(self):
        self.model.morphs[1].offsets = [(1, 1)]
        write_pmx(self.model, self.path)
        with self.assertRaisesRegex(ValueError, "循环"):
            convert_pmx(self.path, self.opt)
