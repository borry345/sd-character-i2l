"""tools/rigdata/slot_map.py 시험 (에셋 없이)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from slot_map import compile_rules, fix_chain_order, map_slot, resolve_sides, split_hand_chains  # noqa: E402

RULES = compile_rules(json.loads((Path(__file__).resolve().parent.parent / "tools" / "rigdata" / "slot_rules.json")
                                 .read_text(encoding="utf-8"))["rules"])


class MapSlotTest(unittest.TestCase):
    def m(self, name, hands=frozenset()):
        return map_slot(name, RULES, set(hands))

    def test_gfl_side_is_flipped_to_image_side(self):
        self.assertEqual(self.m("Larm1"), "arm_upper_r")
        self.assertEqual(self.m("armR2"), "arm_lower_l")
        self.assertEqual(self.m("Z_dabi"), "arm_upper_r")
        self.assertEqual(self.m("LegUP_Left"), "leg_upper_r")

    def test_arm3_is_hand_only_without_hand_slot(self):
        self.assertEqual(self.m("armR3"), "hand_l")
        self.assertEqual(self.m("armR3", {"l"}), "arm_lower_l")

    def test_trailing_s_retry(self):
        self.assertEqual(self.m("armL3s"), "hand_r")
        self.assertEqual(self.m("hiarFRs3"), "front_hair")

    def test_misc(self):
        self.assertEqual(self.m("shadow2"), "ignore")
        self.assertEqual(self.m("bodyD"), "torso")
        self.assertEqual(self.m("plaitL2"), "tail_hair")
        self.assertEqual(self.m("hair_Bianzi"), "tail_hair")
        self.assertEqual(self.m("body"), "torso")
        self.assertEqual(self.m("head"), "back_hair")
        self.assertEqual(self.m("lex3"), "side_hair")
        self.assertIsNone(self.m("Group"))

    def test_name_variants(self):
        self.assertEqual(self.m("leg-r1"), "leg_upper_l")
        self.assertEqual(self.m("bLegL2"), "leg_lower_r")
        self.assertEqual(self.m("aHairFR"), "front_hair")
        self.assertEqual(self.m("handR1"), "hand_l")
        self.assertEqual(self.m("qunzi"), "torso")
        self.assertEqual(self.m("mawei2"), "tail_hair")
        self.assertEqual(self.m("legF1"), "leg_upper_l")
        self.assertIsNone(self.m("hair1"))
        self.assertIsNone(self.m("left"))

    def test_leg_without_number_is_unmatched(self):
        self.assertIsNone(self.m("legLS"))


class ResolveSidesTest(unittest.TestCase):
    def test_swap_whole_group_when_reversed(self):
        labels = {"a": "arm_upper_l", "b": "hand_l", "c": "arm_upper_r", "d": "eye_l", "e": "eye_r"}
        pos = {"a": (100, 10), "b": (110, 10), "c": (50, 10), "d": (10, 5), "e": (40, 5)}
        out, swapped = resolve_sides(labels, pos)
        self.assertEqual(swapped, ["arm"])
        self.assertEqual(out["a"], "arm_upper_r")
        self.assertEqual(out["b"], "hand_r")
        self.assertEqual(out["c"], "arm_upper_l")
        self.assertEqual(out["d"], "eye_l")

    def test_one_side_only_is_left_alone(self):
        out, swapped = resolve_sides({"a": "leg_upper_l"}, {"a": (999, 3)})
        self.assertEqual((out["a"], swapped), ("leg_upper_l", []))


class SplitHandChainsTest(unittest.TestCase):
    def test_depth_orders_upper_lower_hand(self):
        labels = {"h1": "hand_l", "h2": "hand_l", "h3": "hand_l", "x": "torso"}
        out, done = split_hand_chains(labels, {"h1": 5, "h2": 4, "h3": 3, "x": 1})
        self.assertEqual((out["h1"], out["h2"], out["h3"]), ("hand_l", "arm_lower_l", "arm_upper_l"))
        self.assertEqual(done, ["hand_l"])

    def test_not_applied_when_arm_slots_exist(self):
        labels = {"a": "arm_upper_r", "h1": "hand_r", "h2": "hand_r", "h3": "hand_r"}
        out, done = split_hand_chains(labels, {"a": 3, "h1": 5, "h2": 4, "h3": 6})
        self.assertEqual((out, done), (labels, []))


class FixChainOrderTest(unittest.TestCase):
    def test_reversed_numbering_is_swapped(self):
        labels = {"Lleg1": "leg_upper_r", "Lleg2": "leg_lower_r", "Rleg1": "leg_upper_l", "Rleg2": "leg_lower_l"}
        out, done = fix_chain_order(labels, {"Lleg1": 4, "Lleg2": 3, "Rleg1": 3, "Rleg2": 4})
        self.assertEqual((out["Lleg1"], out["Lleg2"]), ("leg_lower_r", "leg_upper_r"))
        self.assertEqual(out["Rleg1"], "leg_upper_l")
        self.assertEqual(done, ["leg_r"])

    def test_same_depth_is_left_alone(self):
        labels = {"a": "arm_upper_l", "b": "arm_lower_l"}
        self.assertEqual(fix_chain_order(labels, {"a": 3, "b": 3}), (labels, []))


if __name__ == "__main__":
    unittest.main()
