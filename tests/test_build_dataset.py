"""tools/rigdata/build_dataset.py 시험: 캐릭터 묶기 (같은 캐릭터의 옷·스킨이 학습·검증에 섞이지 않게)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from build_dataset import character, empty_pose, split_of  # noqa: E402


class CharacterTest(unittest.TestCase):
    def test_gfl(self):
        self.assertEqual(character("M14 costume1"), "M14")
        self.assertEqual(character("2B14 A"), "2B14")

    def test_arknights_skins_share_character(self):
        self.assertEqual(character("build_char_002_amiya"), "char_002_amiya")
        self.assertEqual(character("build_char_002_amiya_epoque#4"), "char_002_amiya")
        self.assertEqual(character("char_134_ifrit_kfc#1"), "char_134_ifrit")
        self.assertEqual(split_of("build_char_002_amiya"), split_of("build_char_002_amiya_epoque#4"))


class EmptyPoseTest(unittest.TestCase):
    def test_empty_and_filled(self):
        import tempfile
        import numpy as np
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            lab = np.zeros((8, 8), np.uint16)
            Image.fromarray(lab).save(p / "labels.png")
            self.assertTrue(empty_pose(p))  # 캐릭터가 사라진 프레임
            lab[3, 4] = 5
            Image.fromarray(lab).save(p / "labels.png")
            self.assertFalse(empty_pose(p))


if __name__ == "__main__":
    unittest.main()
