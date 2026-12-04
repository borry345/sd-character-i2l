"""tools/rigdata/joints.py 시험 (데이터 없이)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from joints import linked  # noqa: E402


class LinkedTest(unittest.TestCase):
    PARENT = {"root": None, "F_Chest": "root", "F_L_Arm": "F_Chest", "F_L_Forearm": "F_L_Arm",
              "F_L_Hand": "F_L_Forearm", "F_Waist": "root", "F_R_Arm_IK": "F_Waist", "F_R_Hand": "F_R_Arm_IK",
              "F_R_Arm": "F_Chest", "F_R_Forearm": "F_R_Arm", "F_Tail": "root"}

    def test_ancestor(self):
        self.assertTrue(linked("F_L_Arm", "F_L_Hand", self.PARENT))

    def test_ik_target(self):
        self.assertTrue(linked("F_R_Forearm", "F_R_Hand", self.PARENT))

    def test_unrelated(self):
        self.assertFalse(linked("F_L_Forearm", "F_Tail", self.PARENT))
        self.assertFalse(linked("F_L_Hand", "F_L_Arm", self.PARENT))


if __name__ == "__main__":
    unittest.main()
