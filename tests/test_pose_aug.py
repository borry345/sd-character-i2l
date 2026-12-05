import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from pose_aug import seg_angle, uncovered, wrap  # noqa: E402


class AngleTest(unittest.TestCase):
    def test_seg_angle_image_coords(self):
        xy = {"a": (0, 0), "down": (0, 10), "right": (10, 0), "left_down": (-10, 10)}
        self.assertAlmostEqual(seg_angle(xy, "a", "down"), 0.0)       # 똑바로 아래
        self.assertAlmostEqual(seg_angle(xy, "a", "right"), 90.0)     # 그림 오른쪽
        self.assertAlmostEqual(seg_angle(xy, "a", "left_down"), -45.0)

    def test_wrap(self):
        self.assertAlmostEqual(wrap(190), -170)
        self.assertAlmostEqual(wrap(-190), 170)


class UncoveredTest(unittest.TestCase):
    def test_counts_only_solid_pixels(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            rgba = np.zeros((4, 4, 4), np.uint8)
            rgba[0, :, 3] = 255   # 진한 픽셀 4개
            rgba[1, :, 3] = 50    # 흐린 가장자리 4개 (검사에서 빼요)
            lab = np.zeros((4, 4), np.uint16)
            lab[0, :3] = 1        # 진한 픽셀 중 1개만 라벨 없음
            Image.fromarray(rgba).save(p / "full.png")
            Image.fromarray(lab).save(p / "labels.png")
            self.assertAlmostEqual(uncovered(p), 0.25)


if __name__ == "__main__":
    unittest.main()
