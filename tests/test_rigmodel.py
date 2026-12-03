"""tools/rigdata/rigmodel.py 시험 (GPU·데이터 없이)."""
import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from rigmodel import SIZE, affine, crop_box, decode_heatmaps, flip_tables, heatmaps  # noqa: E402


def apply(M, x, y):
    return M @ np.array([x, y, 1.0])


class AffineTest(unittest.TestCase):
    def test_box_center_goes_to_input_center(self):
        M = affine(100, 50, 200)
        np.testing.assert_allclose(apply(M, 100, 50), [SIZE / 2, SIZE / 2])
        np.testing.assert_allclose(apply(M, 200, 50), [SIZE, SIZE / 2])

    def test_flip_mirrors_x(self):
        M = affine(100, 50, 200, flip=True)
        np.testing.assert_allclose(apply(M, 200, 50), [0, SIZE / 2])

    def test_rotation_keeps_center(self):
        M = affine(10, 20, 40, rot=30)
        np.testing.assert_allclose(apply(M, 10, 20), [SIZE / 2, SIZE / 2])


class CropBoxTest(unittest.TestCase):
    def test_square_around_alpha(self):
        a = np.zeros((100, 100), np.uint8)
        a[10:30, 40:80] = 255
        cx, cy, side = crop_box(a, margin=0)
        self.assertEqual((cx, cy, side), (60, 20, 40))


class FlipTablesTest(unittest.TestCase):
    def test_swaps_l_r(self):
        cls, jt = flip_tables(["background", "eye_l", "eye_r", "face"], ["head", "elbow_l", "elbow_r"])
        self.assertEqual(cls, [0, 2, 1, 3])
        self.assertEqual(jt, [0, 2, 1])


class HeatmapTest(unittest.TestCase):
    def test_roundtrip(self):
        pts = np.array([[101.3, 57.8], [300.0, 200.0]])
        hm = heatmaps(pts, np.array([True, True]))
        out = decode_heatmaps(torch.from_numpy(hm))
        np.testing.assert_allclose(out[:, :2], pts, atol=1.5)
        self.assertGreater(out[0, 2], 0.5)

    def test_invalid_joint_is_zero(self):
        hm = heatmaps(np.array([[10.0, 10.0]]), np.array([False]))
        self.assertEqual(float(hm.max()), 0.0)


if __name__ == "__main__":
    unittest.main()
