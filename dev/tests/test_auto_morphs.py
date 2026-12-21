"""End-to-end VRM 0.x morph tests with synthetic, embedded vertex targets."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from dev.test_reverse import fixture
from vrm2pmx.convert import Converter, ConvertOptions
from vrm2pmx.pmx import read_pmx
from vrm2pmx.reverse import Writer, build


class AutoMorphsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.w = Writer(self.folder, [])
        build(self.w, fixture(), 14, False, "Example", "Test")
        self.mesh = self.w.doc["meshes"][0]
        self.prim = self.mesh["primitives"][0]
        self.groups = self.w.ext["blendShapeMaster"]["blendShapeGroups"]
        self.groups.clear()

    def convert(self, **kwargs):
        path = self.folder / "test.vrm"
        self.w.save(path)
        rep = Converter(ConvertOptions(export_physics=False, **kwargs)).convert(str(path))
        self.assertTrue(rep.ok, rep.errors)
        return read_pmx(rep.out_pmx).morphs

    def test_no_registration_and_opt_out(self):
        self.assertEqual(self.convert(auto_morphs=False), [])
        auto = self.convert()
        self.assertEqual([m.name for m in auto], ["あ"])
        self.groups.append(dict(name="clip", binds=[dict(mesh=0, index=0, weight=100)]))
        registered = self.convert()
        self.assertEqual([m.name for m in registered], ["clip", "あ"])
        self.assertEqual(auto[0].offsets[0][0], 200)
        np.testing.assert_array_equal(auto[0].offsets[0][1], registered[0].offsets[0][1])

    def test_combined_weights_empty_duplicate_and_collision(self):
        first = self.prim["targets"][0]
        def target(value):
            data = np.zeros((201, 3))
            data[1, 1] = value
            return dict(POSITION=self.w.add(data, "VEC3"))
        self.prim["targets"] = [first, target(.5), first, first, target(.25), target(0), {}]
        del self.mesh["extras"]
        self.prim["extras"]["targetNames"] = ["a", "b", "eyeBlinkLeft", "eyeBlinkLeft",
                                               "eyeBlinkLeft", "empty", "normalOnly"]
        self.groups.append(dict(name="combined", binds=[dict(mesh=0, index=0, weight=40),
                                                       dict(mesh=0, index=1, weight=25)]))
        old = self.convert(auto_morphs=False)
        new = self.convert()
        self.assertEqual([m.name for m in new], ["combined", "a", "b", "eyeBlinkLeft", "eyeBlinkLeft.001", "empty"])
        self.assertEqual(len(new[0].offsets), 2)
        for (i, a), (j, b) in zip(old[0].offsets, new[0].offsets):
            self.assertEqual(i, j)
            np.testing.assert_array_equal(a, b)

    def test_mesh_identity_and_unnamed_target(self):
        second = deepcopy(self.mesh)
        del second["extras"]
        del second["primitives"][0]["extras"]
        self.w.doc["meshes"].append(second)
        self.groups.append(dict(name="original", binds=[dict(mesh=0, index=0)]))
        result = self.convert()
        self.assertEqual([m.name for m in result], ["original", "あ", "Morph_1_0"])
        self.assertEqual(result[-1].offsets[0][0], 401)

    def test_shared_and_split_primitive_buffers(self):
        self.mesh["primitives"].append(deepcopy(self.prim))
        separate = deepcopy(self.prim)
        acc = separate["attributes"]["POSITION"]
        self.w.doc["accessors"].append(deepcopy(self.w.doc["accessors"][acc]))
        separate["attributes"]["POSITION"] = len(self.w.doc["accessors"]) - 1
        self.mesh["primitives"].append(separate)
        result = self.convert()
        self.assertEqual([i for i, _ in result[0].offsets], [200, 401])

    def test_partial_weight_keeps_full_shape_and_original_clip(self):
        self.groups.append(dict(name="あ", binds=[dict(mesh=0, index=0, weight=25)]))
        out = self.convert()
        self.assertEqual([m.name for m in out], ["あ", "あ.001"])
        np.testing.assert_allclose(out[0].offsets[0][1] * 4, out[1].offsets[0][1])
        self.groups[0]["binds"][0]["weight"] = 100
        self.assertEqual([m.name for m in self.convert()], ["あ"])

    def test_shared_base_distinct_target_buffers(self):
        other = deepcopy(self.prim)
        data = np.zeros((201, 3))
        data[1, 1] = .5
        other["targets"] = [dict(POSITION=self.w.add(data, "VEC3"))]
        self.mesh["primitives"].append(other)
        out = self.convert()
        self.assertEqual([i for i, _ in out[0].offsets], [200, 202])

    def test_zero_placeholder_first_does_not_hide_moving_shape(self):
        second = deepcopy(self.mesh)
        self.w.doc["meshes"].append(second)
        self.prim["targets"] = [dict(POSITION=self.w.add(np.zeros((201, 3)), "VEC3"))]
        result = self.convert()
        self.assertEqual([m.name for m in result], ["あ"])
        self.assertEqual(result[0].offsets[0][0], 401)
        report = next(self.folder.rglob("*.形态键核对.txt")).read_text("utf-8-sig")
        self.assertIn("源位移为零，按名称保留一次", report)
        self.assertIn("原始形态键", report)

    def test_screenshot_names_in_combined_and_renamed_clips(self):
        names = "あ い う え お 笑顔口大 困り口 ぺろっ ∧ 口角上げ 口角下げ 真面目 にこり 困る 怒り 上 下 まばたき ウィンク２ ウィンク２右 笑い ウィンク ウィンク右 はぅ なごみ びっくり じと目 にやり目 瞳小 キラキラ目 ハイライト大 瞳孔隠し 怒目 星目 照れ はぁと 高光隠し 涙 猫眼 汗".split()
        self.mesh["extras"]["targetNames"] = names
        self.prim["targets"] = []
        for i in range(len(names)):
            data = np.zeros((201, 3))
            data[i, 1] = .1
            self.prim["targets"].append(dict(POSITION=self.w.add(data, "VEC3")))
        self.mesh["weights"] = [0] * len(names)
        self.groups.extend([dict(name="Happy", binds=[dict(mesh=0, index=i, weight=50)
                                                      for i in range(1, len(names), 2)]),
                            dict(name="A", binds=[dict(mesh=0, index=0, weight=100)])])
        self.assertEqual([m.name for m in self.convert(auto_morphs=False)], ["Happy", "A"])
        result = self.convert()
        self.assertEqual([m.name for m in result], ["Happy", "A", *names])
        self.assertEqual([m.offsets[0][0] for m in result[2:]], list(range(len(names))))
