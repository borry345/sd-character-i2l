"""tools/rigdata/eval_gt.py 시험 (합성 마스크로, 레이어 파일 없이)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from eval_gt import contact_point, fit, iou, sim_matrix, warp  # noqa: E402


def blob(h=200, w=200):
    m = np.zeros((h, w), bool)
    m[60:140, 80:100] = True   # 세로 막대 (팔)
    m[130:150, 80:130] = True  # 아래 가로 (손)
    return m


class ContactPointTest(unittest.TestCase):
    def test_touching_rectangles(self):
        a = np.zeros((50, 50), bool)
        b = np.zeros((50, 50), bool)
        a[10:20, 10:30] = True
        b[20:30, 10:30] = True
        x, y = contact_point(a, b)
        self.assertAlmostEqual(x, 19.5, delta=0.6)
        self.assertTrue(19 <= y <= 22)


class FitTest(unittest.TestCase):
    def test_recovers_known_similarity(self):
        src = blob()
        ys, xs = np.nonzero(src)
        c = np.array([xs.mean(), ys.mean()])
        M_true = sim_matrix(np.array([np.log(1.1), 7.0, 12.0, -6.0]), c)
        dst = warp(src, M_true)
        M, score = fit(src, dst)
        self.assertGreater(score, 0.9)
        p = np.array([90.0, 100.0, 1.0])
        self.assertLess(np.linalg.norm(M @ p - M_true @ p), 2.5)

    def test_iou_identical(self):
        self.assertEqual(iou(blob(), blob()), 1.0)


if __name__ == "__main__":
    unittest.main()
