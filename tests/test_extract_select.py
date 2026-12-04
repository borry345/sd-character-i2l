"""tools/rigdata/gfl_extract.py 의 세트·프레임 고르기 시험 (브라우저 없이)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "rigdata"))
from gfl_extract import pick_frames_even, pick_variant  # noqa: E402


def make_assets(root: Path, sets: dict) -> None:
    """sets: {이름: {"normal": [애니메이션...] 또는 None, "dorm": [...] 또는 None, "dorm_files": bool}}"""
    for name, cfg in sets.items():
        for v in ("normal", "dorm"):
            if cfg.get(v) is not None:
                d = root / "data" / "rendered" / name / v
                d.mkdir(parents=True)
                (d / "meta.json").write_text(json.dumps({"animations": [{"name": a} for a in cfg[v]]}))
        raw = root / "data" / "raw" / name
        raw.mkdir(parents=True)
        for f in ("a.skel", "a.atlas", "a.png", "d.skel"):
            (raw / f).write_text("x")


def entry(name, dorm_skel=True):
    n = {k: {"path": f"raw/{name}/a.{e}"} for k, e in (("skel", "skel"), ("atlas", "atlas"), ("png", "png"))}
    d = {"skel": {"path": f"raw/{name}/d.skel"}} if dorm_skel else {}
    return {"dir": name, "normal": n, "dorm": d}


class PickVariantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_assets(self.root, {
            "AUG": {"normal": ["attack", "die", "wait"], "dorm": ["wait", "sit", "lying", "pick", "move"]},
            "2B14_A": {"normal": ["lying", "move", "pick", "sit", "wait"]},
            "Fairy": {"normal": ["move", "wait"]},
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_dorm_folder_uses_dorm_skel_and_normal_atlas(self):
        files, rv = pick_variant(self.root, entry("AUG"), "dorm")
        self.assertEqual(rv, "dorm")
        self.assertTrue(files["skel"].endswith("d.skel"))
        self.assertTrue(files["atlas"].endswith("a.atlas"))

    def test_crew_set_in_normal_folder_counts_as_dorm(self):
        files, rv = pick_variant(self.root, entry("2B14_A", dorm_skel=False), "dorm")
        self.assertEqual(rv, "normal")
        self.assertTrue(files["skel"].endswith("a.skel"))

    def test_non_character_is_not_dorm(self):
        self.assertIsNone(pick_variant(self.root, entry("Fairy", dorm_skel=False), "dorm"))

    def test_normal_unchanged(self):
        self.assertEqual(pick_variant(self.root, entry("AUG"), "normal")[1], "normal")


class PickFramesEvenTest(unittest.TestCase):
    def test_even_spacing_includes_zero(self):
        out = pick_frames_even([{"name": "wait", "duration": 40 / 30}], ["wait"], 8, 30)
        self.assertEqual([i for _, i in out], [0, 5, 10, 15, 20, 25, 30, 35])

    def test_short_animation_has_no_duplicates(self):
        out = pick_frames_even([{"name": "wait", "duration": 3 / 30}], ["wait"], 8, 30)
        self.assertEqual([i for _, i in out], [0, 1, 2])

    def test_missing_animation_is_skipped(self):
        anims = [{"name": "wait", "duration": 1.0}, {"name": "sit", "duration": 1.0}]
        out = pick_frames_even(anims, ["wait", "lying", "sit"], 2, 30)
        self.assertEqual(out, [("wait", 0), ("wait", 15), ("sit", 0), ("sit", 15)])


if __name__ == "__main__":
    unittest.main()
