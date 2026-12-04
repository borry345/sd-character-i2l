"""tools/rigdata/rigcommon.py 시험 (에셋·브라우저 없이)."""
import base64
import io
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from rigcommon import SET_DIR, aliased_attachments, blend_name, composite, decode_data_url, label_map, psnr, region_center, safe_name  # noqa: E402


def rgba(color, alpha, shape=(2, 2)):
    img = np.zeros(shape + (4,), np.uint8)
    img[..., :3] = color
    img[..., 3] = alpha
    return img


class CompositeTest(unittest.TestCase):
    def test_opaque_front_wins(self):
        out = composite([rgba((255, 0, 0), 255), rgba((0, 0, 255), 255)], ["normal", "normal"])
        self.assertTrue((out == rgba((0, 0, 255), 255)).all())

    def test_half_alpha_over_opaque(self):
        out = composite([rgba((0, 0, 0), 255), rgba((255, 255, 255), 128)], ["normal", "normal"])
        self.assertEqual(int(out[0, 0, 3]), 255)
        self.assertAlmostEqual(int(out[0, 0, 0]), 128, delta=1)

    def test_two_half_alphas(self):
        out = composite([rgba((255, 0, 0), 128), rgba((0, 255, 0), 128)], ["normal", "normal"])
        a = 128 / 255
        self.assertAlmostEqual(out[0, 0, 3] / 255, a + a * (1 - a), delta=1 / 255)

    def test_pixi_number_blend_is_additive(self):
        out = composite([rgba((100, 0, 0), 255), rgba((100, 0, 0), 255)], ["normal", 1])
        self.assertEqual(int(out[0, 0, 0]), 200)
        self.assertEqual((blend_name(0), blend_name(1), blend_name("normal")), ("normal", "additive", "normal"))

    def test_additive_adds_color_not_alpha(self):
        out = composite([rgba((100, 0, 0), 255), rgba((100, 0, 0), 255)], ["normal", "additive"])
        self.assertEqual(int(out[0, 0, 0]), 200)
        self.assertEqual(int(out[0, 0, 3]), 255)


class LabelTest(unittest.TestCase):
    def test_front_opaque_takes_label(self):
        back = np.full((2, 2), 255, np.uint8)
        front = np.array([[255, 0], [0, 0]], np.uint8)
        lab = label_map([back, front])
        self.assertEqual(lab.tolist(), [[2, 1], [1, 1]])

    def test_faint_front_does_not_take_label(self):
        lab = label_map([np.full((1, 1), 255, np.uint8), np.full((1, 1), 60, np.uint8)])
        self.assertEqual(int(lab[0, 0]), 1)

    def test_background_when_total_alpha_low(self):
        lab = label_map([np.full((1, 1), 100, np.uint8)])
        self.assertEqual(int(lab[0, 0]), 0)

    def test_empty_list_is_error(self):
        with self.assertRaises(ValueError):
            label_map([])


class MiscTest(unittest.TestCase):
    def test_psnr_identical_is_inf(self):
        a = rgba((10, 20, 30), 200)
        self.assertEqual(psnr(a, a.copy()), float("inf"))

    def test_psnr_ignores_color_under_zero_alpha(self):
        self.assertEqual(psnr(rgba((255, 0, 0), 0), rgba((0, 255, 0), 0)), float("inf"))

    def test_region_center_identity_and_rotation(self):
        bone = {"x": 10.0, "y": 20.0, "m": [1, 0, 0, 1]}
        self.assertEqual(region_center(bone, {"x": 3, "y": 4}, (100, 200)), (113.0, 224.0))
        bone = {"x": 0.0, "y": 0.0, "m": [0, -1, 1, 0]}  # 90도 회전
        cx, cy = region_center(bone, {"x": 5, "y": 0}, (0, 0))
        self.assertAlmostEqual(cx, 0)
        self.assertAlmostEqual(cy, 5)

    def test_decode_data_url_roundtrip(self):
        img = rgba((1, 2, 3), 4, (3, 5))
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "PNG")
        url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        self.assertTrue((decode_data_url(url) == img).all())

    def test_safe_name(self):
        self.assertEqual(safe_name('a b:c/d'), "a_b_c_d")


class SetDirTest(unittest.TestCase):
    def test_variant_suffix(self):
        self.assertTrue(SET_DIR.search("2B14_A__dorm"))
        self.assertTrue(SET_DIR.search("AUG__normal"))
        self.assertFalse(SET_DIR.search("_check"))
        self.assertEqual(SET_DIR.sub("", "M14_costume1__dorm"), "M14_costume1")


class AliasTest(unittest.TestCase):
    SKEL = {"skins": {"default": {"mouth": {
        "m6": {"x": 1, "y": 0, "rotation": -90, "width": 13, "height": 7},
        "m7": {"path": "m6", "x": 0, "y": 0, "rotation": 90, "width": 13, "height": 7},
        "m8": {"path": "m6", "x": 1, "y": 0, "rotation": -90, "width": 13, "height": 7},
        "m1": {"x": 0, "y": 0}}}}}

    def test_same_path_different_transform(self):
        r = aliased_attachments(self.SKEL, {"mouth": "m7"})
        self.assertEqual(sorted(x["other"] for x in r), ["m6", "m8"])

    def test_same_path_same_transform_is_not_alias(self):
        r = aliased_attachments(self.SKEL, {"mouth": "m8"})
        self.assertEqual([x["other"] for x in r], ["m7"])

    def test_unique_path(self):
        self.assertEqual(aliased_attachments(self.SKEL, {"mouth": "m1"}), [])


if __name__ == "__main__":
    unittest.main()
