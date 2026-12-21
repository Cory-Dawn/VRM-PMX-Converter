"""PMX display vectors are independent of the skeleton used to build physics."""
from types import SimpleNamespace
import unittest

import numpy as np

from vrm2pmx.skeleton import F_TAIL_INDEX, SkeletonBuilder


class BoneRebuildTests(unittest.TestCase):
    def setUp(self):
        vrm = SimpleNamespace(nodes=[], humanoid={}, meshes=[], spring_groups=[])
        self.s = SkeletonBuilder(vrm, 14.)
        self.waist = self.s._add("腰", [0, 0, 0], -1)

    def add(self, name, parent, pos, role=None, **node):
        v = self.s.vrm
        index = len(v.nodes)
        v.nodes.append(node)
        parent_node = self.s.bones[parent].source_node
        if parent_node >= 0:
            v.nodes[parent_node].setdefault("children", []).append(index)
        if role:
            v.humanoid[role] = index
        return self.s._add(name, pos, parent, kind="vrm", source_node=index)

    def export(self, rebuild=True):
        self.s._fill_tails()
        snapshot = [b.tail_offset.copy() for b in self.s.bones]
        result = self.s.to_pmx_bones(rebuild=rebuild)
        for b, src, saved in zip(result, self.s.bones, snapshot):
            self.assertEqual((b.flags, b.parent), (src.flags, src.parent))
            np.testing.assert_array_equal(src.tail_offset, saved)
            self.assertFalse(np.shares_memory(b.tail_offset, src.tail_offset))
            self.assertFalse(b.flags & F_TAIL_INDEX)
            self.assertTrue(np.isfinite(b.tail_offset).all() and np.linalg.norm(b.tail_offset) > 0)
        return result

    def test_trace_intermediate_spine_despite_earlier_branches(self):
        spine = self.add("spine", self.waist, [0, 1, 0], "spine")
        self.add("belt", spine, [1, 1.1, 0])
        mid = self.add("extra", spine, [0, 1.5, .1])
        self.add("cape", mid, [0, 1.6, 1])
        self.add("chest", mid, [0, 2, 0], "chest")
        b = self.export()
        np.testing.assert_allclose(b[spine].tail_offset, [0, .5, .1])
        np.testing.assert_allclose(b[mid].tail_offset, [0, .5, -.1])
        old = self.export(rebuild=False)
        np.testing.assert_allclose(old[spine].tail_offset, [0, 1, 0])
        np.testing.assert_allclose(old[mid].tail_offset, [0, .1, .9])

    def test_fork_uses_centroid_and_nearest_length_in_either_order(self):
        ends = [[.6, 1.8, 0], [-.6, 2.2, 0]]
        for order in (ends, ends[::-1]):
            fork = self.add("fork", self.waist, [0, 1, 0])
            self.add("coincident", fork, [0, 1, 0])
            self.add("holder", fork, [4, 1, 0], mesh=0)
            leaves = [self.add("end", fork, pos) for pos in order]
            b = self.export()
            for i in [fork, *leaves]:
                np.testing.assert_allclose(b[i].tail_offset, [0, 1, 0])

    def test_cancelled_fork_and_near_snap(self):
        root = self.add("parent", self.waist, [0, 1, 0])
        fork = self.add("sym", root, [0, 2, 0])
        self.add("a", fork, [-1, 2, 0])
        self.add("b", fork, [1, 2, 0])
        snap = self.add("snap", self.waist, [0, 4, 0])
        child = self.add("near", snap, [1e-6, 5, 0])
        self.add("far", snap, [-1e-6, 6, 0])
        b = self.export()
        np.testing.assert_allclose(b[fork].tail_offset, [0, 1, 0])
        np.testing.assert_array_equal(b[snap].tail_offset, b[child].position - b[snap].position)

    def test_face_fingers_and_toes(self):
        neck = self.add("neck", self.waist, [0, 10, 0], "neck")
        head = self.add("head", neck, [0, 10.8, .6], "head")
        eye = self.add("eye", head, [.3, 11, -.5], "leftEye")
        jaw = self.add("jaw", head, [0, 10.7, -.5], "jaw")
        hand = self.add("hand", self.waist, [3, 8, 0], "leftHand")
        self.add("ring", hand, [3.2, 8, .1], "leftRingProximal")
        mid = self.add("mid", hand, [3.4, 8, 0], "leftMiddleProximal")
        self.add("ring accessory", mid, [3.4, 8, 1])
        tip = self.add("tip", mid, [3.7, 8, 0], "leftMiddleIntermediate")
        foot = self.add("foot", self.waist, [1, 0, 0], "leftFoot")
        toe = self.add("toe", foot, [1, 0, -1], "leftToes")
        b = self.export()
        for i, expected in [(head, [0, 1, 0]), (eye, [0, 0, -.4375]), (jaw, [0, .5, 0]),
                            (hand, [.4, 0, 0]), (mid, [.3, 0, 0]), (tip, [.15, 0, 0]),
                            (toe, [0, 0, -.5])]:
            np.testing.assert_allclose(b[i].tail_offset, expected)
        self.add("explicit toe end", toe, [1, -.1, -1.2])
        np.testing.assert_allclose(self.export()[toe].tail_offset, [0, -.1, -.2])
